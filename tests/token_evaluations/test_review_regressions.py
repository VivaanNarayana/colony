"""Offline controls for reviewer instructions, recorded tool activity, and runtime diagnostics."""
import json
import os
import socket
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_runtime import team_fixture

from scripts.token_evaluation import quality, rubrics, runtime
from scripts.token_evaluation.output import OUTPUT_CONTRACT
from scripts.token_evaluation.publication_diagnostics import (
    observation,
    observer_path,
    trace_hash,
    trace_path,
)
from scripts.token_evaluation.report import activity


@pytest.mark.parametrize("code,terminal", [(0, True), (7, False)])
def test_observer_terminal_summary_requires_normal_child_exit(tmp_path, code, terminal):
    path = trace_path(tmp_path, "fixture")
    path.parent.mkdir(parents=True, exist_ok=True)
    child = "import sys; data=sys.stdin.buffer.read(); sys.stdout.buffer.write(data); sys.exit(" + str(code) + ")"
    data = b'{"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n'
    result = subprocess.run([sys.executable, str(observer_path()), "--output", str(path), "--",
                             sys.executable, "-c", child], input=data, capture_output=True, timeout=10)
    assert result.returncode == code and result.stdout == data
    value = observation(tmp_path, "fixture", trace_hash(path))
    assert value["summary_present"] is terminal
    assert value["model_visible_catalog"] == "unobserved"


@pytest.mark.parametrize("mode", ["cold", "child_exited", "timeout"])
def test_readiness_reports_only_observed_stages(tmp_path, monkeypatch, mode):
    team = team_fixture(tmp_path)
    process = Mock()
    process.poll.return_value = 2 if mode == "child_exited" else None
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda *args, **kwargs: process)
    monkeypatch.setattr(runtime, "_stop", lambda child: None)
    monkeypatch.setattr(runtime, "trail_count", lambda _: 0)
    clock = iter(range(0, 1800, 15))
    monkeypatch.setattr(runtime.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(runtime.time, "sleep", lambda _: None)
    probes = [OSError("private fixture detail"), nullcontext(Mock(status=200))]
    def health(*args, **kwargs):
        value = probes.pop(0) if mode == "cold" else OSError("private fixture detail")
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(runtime.urllib.request, "urlopen", health)
    expected = (nullcontext() if mode == "cold" else
                pytest.raises(TimeoutError if mode == "timeout" else RuntimeError))
    with expected, runtime.server(team, {"target": {"python": "fixture"}}, {}):
        assert mode == "cold"
    path = next((tmp_path / "logs").glob("*.readiness.jsonl"))
    stages = list(map(json.loads, path.read_bytes().splitlines()))
    assert stages[0]["stage"] == "launch" and stages[-1]["stage"] == "stopped"
    assert "private fixture detail" not in str(stages)
    assert [s["elapsed_ms"] for s in stages] == sorted(s["elapsed_ms"] for s in stages)
    assert [s["stage"] for s in stages][2:-1] == {
        "cold": ["healthy", "empty_store_verified"], "timeout": ["health_timeout"],
        "child_exited": ["child_exited"],
    }[mode]


@pytest.mark.parametrize("fault", ["open", "write", "close"])
@pytest.mark.parametrize("healthy", [True, False])
def test_readiness_file_failure_preserves_server_outcome(tmp_path, monkeypatch, fault, healthy):
    team = team_fixture(tmp_path)
    real_open = Path.open
    stages = Mock()
    getattr(stages, fault).side_effect = PermissionError("diagnostic unavailable")

    def open_file(path, *args, **kwargs):
        if path.suffix == ".jsonl":
            if fault == "open":
                raise PermissionError("diagnostic unavailable")
            return stages
        return real_open(path, *args, **kwargs)

    process = Mock()
    process.poll.return_value = None if healthy else 7
    launch, stop = Mock(return_value=process), Mock()
    monkeypatch.setattr(Path, "open", open_file)
    monkeypatch.setattr(runtime.subprocess, "Popen", launch)
    monkeypatch.setattr(runtime, "_stop", stop)
    monkeypatch.setattr(runtime, "trail_count", lambda team: 0)
    monkeypatch.setattr(runtime.urllib.request, "urlopen", lambda *a, **kw: nullcontext(Mock(status=200)))
    outcome = nullcontext() if healthy else pytest.raises(RuntimeError, match="exited before readiness")
    with outcome, runtime.server(team, {"target": {"python": "fixture"}}, {}) as ready:
        assert healthy and ready is team
    launch.assert_called_once()
    stop.assert_called_once_with(process)
    if fault != "open":
        stages.close.assert_called_once()


def test_required_server_log_failure_still_prevents_launch(tmp_path, monkeypatch):
    team = team_fixture(tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir()
    path = logs / (Path(team["workspace"]).parent.name + "-server.log")
    path.write_bytes(b"retained output")
    launch = Mock()
    monkeypatch.setattr(runtime.subprocess, "Popen", launch)
    with pytest.raises(FileExistsError), runtime.server(team, {"target": {"python": "fixture"}}, {}):
        pytest.fail("A required server log must open before launch")
    launch.assert_not_called()
    assert path.read_bytes() == b"retained output"


@pytest.mark.parametrize("failure", ["port", "model"])
def test_readiness_preserves_local_child_failure(tmp_path, monkeypatch, failure):
    team = team_fixture(tmp_path)
    launch = subprocess.Popen
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        code = ("import socket,sys;s=socket.socket();s.bind(('127.0.0.1',int(sys.argv[1])))"
                if failure == "port" else "from pathlib import Path;import sys;Path(sys.argv[1]).read_bytes()")
        arg = str(port) if failure == "port" else str(tmp_path / "private-missing-model")
        def fixture_process(command, **options):
            return launch([sys.executable, "-I", "-c", code, arg], **options)
        monkeypatch.setattr(runtime.subprocess, "Popen", fixture_process)
        with pytest.raises(RuntimeError, match="before readiness"), runtime.server(team, {"target": {"python": sys.executable}}, os.environ):
            pytest.fail("Child failed before reaching health readiness")
    logs = tmp_path / "logs"
    private = next(logs.glob("*-server.log")).read_bytes()
    assert (b"OSError" if failure == "port" else b"FileNotFoundError") in private
    stages = list(map(json.loads, next(logs.glob("*.readiness.jsonl")).read_bytes().splitlines()))
    assert stages[-2]["stage"] == "child_exited" and stages[-2]["exit_code"] != 0
    assert "private-missing-model" not in str(stages)


def test_recorded_activity_separates_attempts_and_rendered_evidence(tmp_path):
    path = tmp_path / "events.jsonl"
    values = [{"hit": False}, {"hit": True, "status": "validated", "match_kind": "evidence",
               "sources": [{"ref": "f", "content_hash": "a" * 64}],
               "evidence": [{"ref": "f", "line": 1, "text": "fact"}]}, {"stored": True}]
    events = []
    for index, value in enumerate(values):
        item = {"id": str(index), "type": "mcp_tool_call", "server": "colony",
                "tool": "publish" if index == 2 else "research", "arguments": {}}
        events.append({"type": "item.started", "item": item})
        events.append({"type": "item.completed", "item": {**item, "status": "completed",
                       "result": {"content": [{"type": "text", "text": json.dumps(value)}]}}})
    path.write_text("\n".join(map(json.dumps, events)))
    counts = activity(path, "task")
    assert [counts[k] for k in ("lookup_attempts", "hits", "misses", "single_copy_evidence_hits",
                                "publication_attempts", "stored")] == [2, 1, 1, 1, 1, 1]


@pytest.mark.parametrize("case,expected", [
    ("single", 1), ("distinct_locations", 1), ("generated_content", 0), ("duplicate_span", 0),
    ("two_blocks", 0), ("structuredContent", 0), ("structured_content", 0), ("isError", 0),
    ("is_error", 0), ("source_conflict", 0), ("span_hash", 0), ("invalid_whole", 0),
    ("overlap_conflict", 0), ("unapproved_adapter", 0),
])
def test_single_copy_coverage_requires_one_valid_wire_representation(tmp_path, case, expected):
    source = {"ref": "settings.py", "content_hash": "a" * 64}
    span = {"ref": source["ref"], "line": 1, "text": "fact"}
    value = {"hit": True, "status": "validated", "match_kind": "evidence", "sources": [source], "evidence": [span]}
    if case == "generated_content":
        value["content"] = "settings.py:1\nfact"
    elif case in {"distinct_locations", "duplicate_span", "overlap_conflict"}:
        value["evidence"].append({**span, "line": 2 if case == "distinct_locations" else 1,
                                  "text": "other" if case == "overlap_conflict" else "fact"})
    elif case == "source_conflict":
        value["sources"].append({**source, "content_hash": "b" * 64})
    elif case == "span_hash":
        span["sha256"] = "b" * 64
    elif case == "invalid_whole":
        span.update(line=7, text="", complete_file=True)
    block = {"type": "text", "text": json.dumps(value)}
    result = {"content": [block, block] if case == "two_blocks" else [block]}
    if case in {"structuredContent", "structured_content"}:
        result[case] = value
    if case in {"isError", "is_error"}:
        result[case] = True
    path = tmp_path / "events.jsonl"
    item = {"type": "mcp_tool_call", "server": "colony", "tool": "research", "id": "1",
            "status": "completed", "arguments": {}, "result": result}
    path.write_text(json.dumps({"type": "item.completed", "item": item}))
    adapter = "ordinary" if case == "unapproved_adapter" else "task"
    assert activity(path, adapter)["single_copy_evidence_hits"] == expected


@pytest.mark.parametrize("first,second,expected", [
    ({"path": "f", "start_line": 1, "text": "abc"}, None, False),
    ({"ref": "f", "start_line": 1, "text": "abc"}, None, False),
    ({"ref": "f", "line": True, "start_line": 1, "text": "abc"}, None, False),
    ({"ref": "f", "line": 1, "text": "abc", "end_line": True}, None, False),
    ({"ref": "f", "line": 1, "text": "abc", "end_line": 2}, None, False),
    ({"line": 1, "text": "first\n", "end_line": 2}, {"line": 2, "text": "other"}, False),
    ({"line": 1, "text": "first\n", "end_line": 2}, {"line": 1, "text": "first\nother", "complete_file": True}, False),
    ({"line": 1, "text": "first\n", "end_line": 2}, {"line": 1, "text": "first\n\nthird", "complete_file": True}, True),
    ({"line": 1, "text": "first\n", "end_line": 1}, {"line": 2, "text": "other"}, True),
    ({"line": 2, "text": "", "end_line": 2}, {"line": 2, "text": "other"}, True),
    ({"line": 1, "text": "first\r\n"}, {"line": 2, "text": "other"}, True),
    ({"line": 1, "text": "", "complete_file": True}, None, True),
])
def test_coverage_validates_delivered_coordinates(first, second, expected):
    from scripts.token_evaluation.task_evidence import single_copy_evidence

    evidence = [first if "path" in first else {"ref": "f", **first}]
    if second is not None:
        evidence.append({"ref": "f", **second})
    value = {"hit": True, "status": "validated", "match_kind": "evidence", "evidence": evidence,
             "sources": [{"ref": "f", "content_hash": "a" * 64}]}
    assert single_copy_evidence(value) is expected


def test_missing_key_and_missing_deliverable_have_separate_rules():
    assert "format check separately enforces required top-level keys" in quality.INSTRUCTIONS
    assert "Credit supplied facts and citations wherever they appear" in rubrics.COMPLETION
    output = {"contract": OUTPUT_CONTRACT, "format": "json", "answer_policy": "last_agent_message"}
    for answer, completion, valid in (
        ('{"facts":[{"value":7,"sources":["config:1"]}]}', "passed", False),
        ('{"facts":[],"sources":[]}', "failed", True),
    ):
        judgments = {d: {"verdict": completion if d == "complete" else "passed"} for d in rubrics.DIMENSIONS}
        assessed = quality.assess(answer, output, [{"judgments": judgments}, {"judgments": judgments}])
        assert assessed["structural_format_compliant"] is valid
        assert assessed["quality_obligations"]["complete"] == completion
        assert assessed["quality_obligations"]["grounded"] == "passed"
        assert not assessed["answer_quality_successful"]
