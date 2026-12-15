"""Contract 47 parity experiments. No model sessions or credentials."""
import asyncio
import copy
import hashlib
import json
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest

from colony.onboarding import initialize
from scripts.token_evaluation import cli, native, protocol, report, runner, runtime
from scripts.token_evaluation.task_adapter import create_server
from tests.token_evaluations.test_agent_quality import judgments, set_verdict
from tests.token_evaluations.test_protocol import manifest
from tests.token_evaluations.test_report import put, rewrite_events


def configuration(tmp_path):
    spec = manifest(tmp_path)
    spec["track"] = "natural"
    spec["target"].update(adapter="task", python=sys.executable)
    spec["main_target"] = dict(spec["target"], revision="b" * 40)
    spec["host_discovery"] = {
        "contract": "colony.native-host-discovery/2",
        "client_sha256": spec["client"]["sha256"], "client_version": spec["client"]["version"],
        "observer": "native_client", "client_features": {"mcp_tool_list_changed": True},
        "events": [
            dict(connection="fixture", type="tools/list", tools=["read", "research"]),
            dict(connection="fixture", type="notifications/tools/list_changed"),
            dict(connection="fixture", type="tools/list", tools=["read", "research", "publish"]),
        ],
    }
    for task in spec["workloads"][0]["tasks"]:
        task["expected_use"] = "optional"
    spec["limits"]["max_attempts"] = 28
    return spec


def test_schedule_and_matching(tmp_path):
    spec = configuration(tmp_path)
    second = copy.deepcopy(spec["workloads"][0])
    second["id"] = "second"
    spec["workloads"].append(second)
    spec["limits"]["max_attempts"] = 56
    protocol.validate_manifest(spec)
    ids = protocol.planned_attempt_ids(spec)
    assert len(set(ids.values())) == 56
    for arm in protocol.FOUR_ARMS:
        assert sum(key[2] == arm for key in ids) == 14
    for i in range(14):
        rotations = [protocol.arm_order(dict(spec, arm_order_offset=k), i // 7, i % 7) for k in range(4)]
        assert all(set(position) == set(protocol.FOUR_ARMS) for position in zip(*rotations, strict=True))
    for invalid in (dict(spec, memory_disabled=True),
                    dict(spec, limits=dict(spec["limits"], max_attempts=42)),
                    dict(spec, main_target=dict(spec["main_target"], startup_file_list=True))):
        with pytest.raises(ValueError):
            protocol.validate_manifest(invalid)


def test_memory_disabled_real_adapter(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "value.py").write_bytes(b"VALUE = 42\n")
    team = initialize(tmp_path / "team", repo, namespace="bench", server="http://127.0.0.1:1")

    async def exercise():
        for role in ("a", "b"):
            server = create_server(Path(team["homes"][role]), repo, "Explain value.py",
                                   ["value.py"], 2, read_only=role == "b", memory_disabled=True)
            try:
                result = await server.call_tool("read", {"batch": [{"path": "value.py"}]})
                page = json.loads(result[0].text)["results"][0]
                assert page["content"] == "VALUE = 42"
                assert json.loads(result[-1].text)["research_budget"]["remaining"] == 1
                if role == "a":
                    response = await server.call_tool("publish", {
                        "content": "VALUE is 42", "applicability": "fixture",
                        "evidence_refs": [page["evidence_ref"]]})
                    assert json.loads(response[0].text) == {"stored": False, "reason": "storage_disabled"}
                result = await server.call_tool("research", {})
                assert json.loads(result[0].text)["hit"] is False
                assert server.workflow.client.memory_availability("bench") == "empty"
            finally:
                server.evidence.close()
    asyncio.run(exercise())


def call(name, payload, arguments=None):
    server, tool = name.split(".")
    return {"type": "item.completed", "item": {
        "id": tool, "type": "mcp_tool_call", "server": server, "tool": tool,
        "arguments": arguments or {}, "status": "completed",
        "result": {"content": [{"type": "text", "text": json.dumps(payload)}]},
    }}


@pytest.fixture
def campaign(tmp_path, monkeypatch, request):
    return make_campaign(tmp_path, monkeypatch, ordered=getattr(request, "param", False))


def make_campaign(tmp_path, monkeypatch, *, ordered=False, offset=0):
    # Drive the actual writer and replay machinery with deterministic synthetic workers.
    spec = configuration(tmp_path)
    spec["arm_order_offset"] = offset
    if ordered:
        spec["output"]["ordered_results"] = True
    raw = b"VALUE = 42\n"
    sha = hashlib.sha256(raw).hexdigest()
    source = tmp_path / "source/v1/value.py"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(raw)
    workload = spec["workloads"][0]
    oracle = {"facts": {"value": 42}, "unsupported_claims_fail": True, "stale_snapshot_fails": True,
              "evidence_policy": {"kind": "support"}, "citations": [{"path": "value.py", "start": 1, "end": 1}]}
    if ordered:
        oracle["facts"]["outputs_in_question_order"] = [42]
    workload.update(source_root=str(tmp_path / "source"), snapshots=[dict(id="v1", files={"value.py": sha})],
                    tasks=[dict(id=phase, phase=phase, scenario=scenario, question="What is VALUE?",
                                snapshot="v1", expected_use="optional", oracle=oracle,
                                rubric=workload["tasks"][0]["rubric"])
                           for phase, scenario in [("learn", "cold_learning"), ("reuse", "direct_read")]])
    spec["limits"].update(max_attempts=8, gross_token_stop=5000, disk_bytes=10_000_000)
    root = tmp_path / f"run-{offset}"
    manifest_file = tmp_path / f"manifest-{offset}.json"
    put(manifest_file, spec)
    runner.prepare(manifest_file, root)
    put(root / "preflight.json", dict(ok=True, native_ready=True, protocol_sha256=protocol.digest(spec)))
    put(tmp_path / "auth/auth.json", {})
    servers = []

    def provision(base, selected, workload, repo):
        parent = base / "private" / workload["id"]
        parent.mkdir(parents=True)
        return initialize(parent / "team", repo, namespace="bench", server="http://127.0.0.1:1")

    def server(team, selected, env):
        assert not selected.get("memory_disabled")
        servers.append(team["workspace"])
        return nullcontext()

    class Worker:
        def __init__(self, args, **options):
            self.stdout = options["stdout"]
            self.returncode = None
            self.arm = json.loads((root / "control" / (options["cwd"].name + "-invocation.json")).read_text())["arm"]
            assert ("--memory-disabled" in str(args)) == (self.arm == "memory_disabled")

        def communicate(self, prompt, timeout):
            if self.arm == "no_colony":
                assert b"Colony" not in prompt
                tool = "repository.fixture_read"
                page = dict(path="value.py", start=1, end=1, sha256=sha, content="VALUE = 42")
            else:
                tool = "colony.read"
                page = dict(path="value.py", start_line=1, end_line=1, complete_file=True, content="VALUE = 42")
            events = [{"type": "turn.started"}, call(tool, page, {"path": "value.py"}),
                      {"type": "item.completed", "item": {"type": "agent_message",
                       "text": '{"facts":["42"],"sources":["value.py:1-1"]}'}},
                      {"type": "turn.completed", "usage": {
                          "input_tokens": 80 if self.arm == "colony" else 100,
                          "cached_input_tokens": 20, "output_tokens": 10}}]
            if ordered:
                assert prompt.count(b"RESULTS=") == 1
                assert b"[42]" not in prompt
                value = 41 if self.arm == ordered else 42
                events[-2]["item"]["text"] = json.dumps(
                    {"facts": [f"RESULTS=[{value}]"], "sources": ["value.py:1-1"]})
            self.stdout.write(("\n".join(map(json.dumps, events)) + "\n").encode())
            self.returncode = 0

    monkeypatch.setattr(runner, "_verify", lambda *args: None)
    monkeypatch.setattr(runtime, "provision", provision)
    monkeypatch.setattr(runtime, "server", server)
    monkeypatch.setattr(runtime, "mcp_preflight", lambda *args: {"ok": True})
    monkeypatch.setattr(runtime, "trail_count", lambda *args: 0)
    monkeypatch.setattr(native.subprocess, "Popen", Worker)
    auth = dict(protocol_sha256=protocol.digest(spec), limits=spec["limits"], owner_intent="Synthetic test",
                revision=spec["target"]["revision"], main_revision=spec["main_target"]["revision"],
                model=spec["client"]["model"])
    collection = native.execute_live(root, auth, tmp_path / "auth")
    assert collection["status"] == "complete", collection["error"]
    assert len(set(servers)) == 2
    return root, {arm: protocol.attempt_id(workload["id"], "learn", arm) for arm in protocol.FOUR_ARMS}


def score(root, name, disagreement=None):
    packet = root / name
    report.mask(root, packet)
    public = json.loads((packet / "answers.json").read_text())
    assert len(public) == 8
    assert all(row["observed_current_evidence"] == public[0]["observed_current_evidence"] for row in public)
    assert all(row["tool_receipts"][-1]["tool"] == "source.read" for row in public)
    advice = judgments(public)
    for review in advice["reviews"]:
        review["session_id"] += "-" + root.name
    if disagreement:
        private = json.loads((packet / "private-map.json").read_text())
        label = next(r["case"] for r in private if r["id"] == disagreement)
        case = next(r for r in advice["reviews"][0]["cases"] if r["case"] == label)
        set_verdict(case, "grounded", "failed")
    put(packet / "reviews.json", advice)
    cli.bind_quality(packet, packet / "reviews.json", packet / "quality.json")
    return report.report(root, packet / "quality.json", packet / "report.json")


def test_four_arm_acceptance_is_independent_of_misses(campaign):
    root, ids = campaign
    for arm in ("neither", "main", "colony"):
        for side in ("main", "colony"):
            def change(events, selected=side == arm):
                events[:] = [event for event in events if event.get("item", {}).get("tool") != "research"]
                if selected:
                    events.insert(1, call("colony.research", {"hit": False, "reason": "no_relevant_trail"}))
            rewrite_events(root, ids[side], change)
        result = score(root, arm)
        assert len(result["comparisons"]) == 6
        assert result["primary_comparison"]["efficiency_pass"]
        assert result["primary_comparison"]["identical_runtime_control"]
        assert not result["primary_comparison"]["acceptance_pass"]
        assert result["memory_comparison"]["efficiency_pass"]
        assert not result["memory_comparison"]["acceptance_pass"]
        assert result["memory_comparison"]["paired_quality"]["both_passed"] == 2
        assert result["memory_comparison"]["gross_token_difference"] == -40
        assert result["memory_comparison"]["uncached_token_difference"] == -40
        assert not result["memory_comparison"]["memory_reuse_with_savings"]
        assert not result["useful_reuse"]
        for side, data in result["arms"].items():
            assert data["quality_passes"] == data["attempts"] == 2
            assert data["memory_attempted"] == (side == arm)
            assert data["verified_reuse_count"] == 0


def test_each_arm_disagreement_blocks_exactly_its_comparisons(campaign):
    root, ids = campaign
    for arm, identity in ids.items():
        result = score(root, arm, disagreement=identity)
        for pair in result["comparisons"].values():
            assert pair["quality_qualified"] == (arm not in (pair["baseline"], pair["candidate"]))


def test_control_rejects_memory_contamination(campaign):
    root, ids = campaign
    rewrite_events(root, ids["memory_disabled"],
                   lambda events: events.insert(1, call("colony.research", {"hit": True})))
    with pytest.raises(ValueError, match="Memory-disabled"):
        report.mask(root, root / "contaminated")


def test_public_extension_is_verified_but_cannot_be_a_holdout(tmp_path, monkeypatch):
    import importlib

    fixtures = Path(__file__).parent / "fixtures"
    spec = configuration(tmp_path)
    spec["workloads"] = json.loads((fixtures / "generalization-catalog.json").read_bytes())["workloads"]
    for workload in spec["workloads"]:
        workload["source_root"] = str(fixtures / workload["source_root"])
    spec["limits"]["max_attempts"] = 16
    put(tmp_path / "spec.json", spec)
    runner.prepare(tmp_path / "spec.json", tmp_path / "run")
    with pytest.raises(ValueError, match="overlaps"):
        protocol.validate_manifest(dict(spec, holdout_catalog_sha256="7" * 64))

    # Execute only these two trusted public fixtures, never a user's holdout.
    partition, dedup = spec["workloads"]
    for name in ("routing", "buckets", "merge", "keys"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.syspath_prepend(str(fixtures / "partition/v1"))
    monkeypatch.syspath_prepend(str(fixtures / "dedup/v1"))
    destination = importlib.import_module("routing").destination
    merge = importlib.import_module("merge").merge
    for task in partition["tasks"]:
        for key, node in task["oracle"]["facts"].items():
            if key != "bytes":
                assert destination("" if key == "empty" else key) == node
    cases = [(1, [" A ", "B", "a"]), (4, ["Straße", "Bee", "STRASSE", " Bee "])]
    for task, (start, names) in zip(dedup["tasks"], cases, strict=True):
        records = [dict(id=i, name=name) for i, name in enumerate(names, start)]
        assert merge(records) == task["oracle"]["facts"]["ids"]


def test_private_holdout_requires_distinct_questions_ids_and_file_bytes(tmp_path):
    spec = configuration(tmp_path)
    spec["holdout_catalog_sha256"] = "f" * 64
    w = spec["workloads"][0]
    known = copy.deepcopy(w)
    w["id"] = "heldout"
    for task in w["tasks"]:
        task["question"] = "Unique " + task["id"]
        if "memory_from" in task:
            task["memory_query"] = "Unique " + task["memory_from"]
    for snapshot in w["snapshots"]:
        snapshot["files"] = dict.fromkeys(snapshot["files"], "f" * 64)
    protocol.validate_manifest(spec)
    for key in ("id", "tasks", "snapshots"):
        with pytest.raises(ValueError, match="overlaps"):
            protocol.validate_holdout(dict(spec, workloads=[{**w, key: known[key]}]))


@pytest.mark.parametrize("tool,payload", [
    ("colony.research", {"hit": True}),
    ("colony.publish", {"stored": True}),
    ("colony.publish", {"stored": False, "queued": True}),
])
def test_disabled_control_rejects_writes_and_lookups(tool, payload):
    with pytest.raises(ValueError, match="Memory-disabled"):
        report.verify_disabled_memory([call(tool, payload)], None, None)
    with pytest.raises(ValueError, match="Memory-disabled"):
        report.verify_disabled_memory([], {"kind": "lookup", "outcome": "delivered", "suffix": "x"}, None)
    with pytest.raises(ValueError, match="Memory-disabled"):
        report.verify_disabled_memory([], None, {"receipt": {"stored": True}})


def test_frozen_catalog_dispatches_56_sessions_in_rotating_order(tmp_path):
    spec = configuration(tmp_path)
    catalog = Path(__file__).parent / "fixtures/task-adapter-catalog.json"
    spec["workloads"] = json.loads(catalog.read_bytes())["workloads"]
    from scripts.token_evaluation.rubrics import split_workload_rubrics

    split_workload_rubrics(spec["workloads"])
    for workload in spec["workloads"]:
        workload["source_root"] = str(catalog.parent / workload["source_root"])
        for task in workload["tasks"]:
            task["expected_use"] = "optional"
    spec["limits"]["max_attempts"] = 56
    put(tmp_path / "manifest.json", spec)
    root = tmp_path / "run"
    frozen = json.loads(runner.prepare(tmp_path / "manifest.json", root).read_bytes())
    assert frozen["arms"]["memory_disabled"]["store"] is None
    seen = []

    def launch(context):
        seen.append((context["workload"], context["task"], context["arm"]))
        return {"gross_tokens": 1}

    result = runner.execute(root, launch_fixture=launch)
    expected = [(w["id"], task["id"], arm)
                for wi, w in enumerate(spec["workloads"])
                for ti, task in enumerate(w["tasks"])
                for arm in protocol.arm_order(spec, wi, ti)]
    assert result["attempts"] == len(set(seen)) == 56
    assert seen == expected


def test_replay_refuses_removal_of_memory_disable_switch(campaign):
    root, ids = campaign
    path = root / "control" / (ids["memory_disabled"] + "-invocation.json")
    invocation = json.loads(path.read_bytes())
    args = invocation["args"]
    index = next(i for i, value in enumerate(args) if value.startswith("mcp_servers.colony.args="))
    key, value = args[index].split("=", 1)
    child = json.loads(value)
    child.remove("--memory-disabled")
    args[index] = key + "=" + json.dumps(child)
    put(path, invocation)
    with pytest.raises(ValueError, match="arguments differ"):
        score(root, "tampered")


@pytest.mark.parametrize("campaign", protocol.FOUR_ARMS, indirect=True)
def test_ordered_results_override_unanimous_false_pass(campaign, request):
    result = score(campaign[0], "ordered")
    assert not result["correctness_complete"]
    changed = request.node.callspec.params["campaign"]
    for row in result["attempts"]:
        wrong = row["arm"] == changed
        assert row["review_agreement"]["correct"] == "both_passed"
        assert row["ordered_result"] == ("mismatch" if wrong else "matched")
        assert row["answer_quality_successful"] is not wrong
    for pair in result["comparisons"].values():
        assert pair["quality_qualified"] == (changed not in (pair["candidate"], pair["baseline"]))
        counts = pair["paired_quality"]
        assert counts["baseline_only_passed"] == 2 * (pair["candidate"] == changed)
        assert counts["candidate_only_passed"] == 2 * (pair["baseline"] == changed)
