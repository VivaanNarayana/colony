import asyncio
import copy
import json
import os
import sys
import time
from contextlib import asynccontextmanager, contextmanager, nullcontext
from functools import wraps
from importlib.machinery import EXTENSION_SUFFIXES
from itertools import permutations
from pathlib import Path
from unittest.mock import Mock

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_client_server_memory_streams
from pydantic_core import to_json
from test_compact_delivery import publish
from test_compact_delivery import transport as transport
from test_git_context import git as fixture_git
from test_integration import running_team as running_team
from test_workflow import identity as identity

from colony import git_context
from colony.client import Client
from colony.compact import SAVED_ANSWER_PROVENANCE
from colony.models import ContextBudget, Trail
from colony.task_mcp import TaskMCP, _render_unbudgeted_lookup
from colony.validation import snapshot
from colony.workflow import Workflow
from scripts.token_evaluation.task_evidence import lookup_value


def task_lookup(identity, monkeypatch, raw):
    client, repo, _ = identity
    original = copy.deepcopy(raw)
    ask = Mock(return_value=raw)
    monkeypatch.setattr(client, "ask", ask)
    server = TaskMCP(Workflow(client, "team", repo), "Explain the configuration")
    blocks = asyncio.run(server.call_tool("research", {}))
    ask.assert_called_once_with("Explain the configuration", "team")
    assert len(blocks) == 1 and blocks[0].type == "text"
    assert "publish" not in {tool.name for tool in asyncio.run(server.list_tools())}
    assert raw == original
    return json.loads(blocks[0].text)


def test_recall_hint_uses_deduplicated_bound_evidence():
    sources = [{"ref": ref, "content_hash": "a" * 64} for ref in ("partial", "blank", "empty", "blank")]
    spans = [
        {"ref": "partial", "line": 4, "text": "four\nfive"},
        {"ref": "partial", "line": 12, "text": "tw"},
        {"ref": "blank", "line": 8, "text": " \t"},
        {"ref": "empty", "line": 1, "text": "", "complete_file": True},
    ]
    raw = {"hit": True, "status": "validated", "match_kind": "answer", "content": "Saved rule.",
           "provenance": SAVED_ANSWER_PROVENANCE, "sources": sources, "evidence": [spans[0], *spans]}
    original = copy.deepcopy(raw)
    result = _render_unbudgeted_lookup(raw, recall_first=True)
    assert raw == original and result["sources"] == sources
    assert "suggested_read" not in result and "sources_without_excerpts" not in result
    assert result["evidence"] == [{**span, "end_line": end}
                                  for span, end in zip(spans, [5, 12, 8, 1], strict=True)]


@pytest.mark.parametrize("source,targets,expected", [
    ("from policy import select as pick\ndef caller():\n    return pick()", ["policy.py"], "policy.py"),
    ("from policy import pick\ndef caller(pick):\n    return pick()", ["policy.py"], None),
    ("from policy import pick\ndef caller():\n    pick = impl\n    return pick()", ["policy.py"], None),
    ("from policy import pick\ndef caller():\n    return pick(", ["policy.py"], None),
    ("from .policy import pick\ndef caller():\n    return pick()", ["policy.py"], None),
    ("from policy import pick\ndef caller():\n    return pick()", ["../policy.py"], None),
    ("from policy import pick\ndef caller():\n    return pick()", ["policy.py", "policy/__init__.py"], None),
    ("from policy import pick\nfrom other import load\ndef caller():\n    v = load()\n    return pick(v)",
     ["policy.py", "other.py"], None),
    ("from policy import pick\ndef caller():\n    return impl()", ["policy.py"], None),
])
def test_recall_suggests_one_validated_called_dependency(tmp_path, source, targets, expected):
    assert_recall_suggestion(tmp_path, source, targets, expected)


def assert_recall_suggestion(root, source, targets, expected):
    for target in targets:
        if "/" not in target:
            (root / target).touch()
    (root / "entry.py").write_bytes(source.encode("utf-8"))
    refs = ["entry.py", *targets]
    raw = {"hit": True, "status": "validated", "match_kind": "answer", "content": "Saved rule.",
           "provenance": SAVED_ANSWER_PROVENANCE, "checks": [{"ref": r, "result": "validated"} for r in refs],
           "sources": [snapshot(root, "entry.py").model_dump(),
                       *({"ref": r, "content_hash": "a" * 64} for r in targets)],
           "evidence": [{"ref": refs[0], "line": 1, "text": source}]}
    result = _render_unbudgeted_lookup(raw, recall_first=True, root=root)
    if expected:
        assert result["suggested_read"] == {"path": expected}
        for check in raw["checks"]:
            check["result"] = "unverified"
            assert "suggested_read" not in _render_unbudgeted_lookup(raw, recall_first=True, root=root)
            check["result"] = "validated"
    else:
        assert "suggested_read" not in result


@pytest.mark.parametrize("expected_bytes", [128, 129])
def test_recall_hint_respects_serialized_byte_limit(tmp_path, expected_bytes):
    # One ASCII character changes the wire size by one byte. The module name
    # is a valid multibyte Python identifier on both sides of the limit.
    module = "é" * 47 + "a" * (expected_bytes - 127)
    target = module + ".py"
    source = f"from {module} import pick\ndef caller():\n    return pick()"
    assert len(to_json({"suggested_read": {"path": target}})) == expected_bytes
    assert_recall_suggestion(tmp_path, source, [target], target if expected_bytes == 128 else None)


@pytest.mark.parametrize("checks", [None, "validated", [{"ref": "policy.py", "result": "unverified"}]])
def test_unsupported_recall_checks_preserve_the_saved_answer(checks):
    source = "from policy import pick\ndef caller():\n    return pick()"
    result = {"hit": True, "status": "validated", "match_kind": "answer", "content": "Saved rule.",
              "provenance": SAVED_ANSWER_PROVENANCE, "checks": checks,
              "sources": [{"ref": r, "content_hash": "a" * 64} for r in ["entry.py", "policy.py"]],
              "evidence": [{"ref": "entry.py", "line": 1, "text": source}],
              "suggested_read": {"path": "unverified.py"}}
    for recall_first in (True, False):
        wire = _render_unbudgeted_lookup(result, recall_first=recall_first)
        assert wire["content"] == result["content"] and wire["evidence"][0]["text"] == source
        assert "suggested_read" not in wire


@pytest.mark.parametrize("case", [
    "complete", "older-server", "denied-path", "stale", "raw-size", "wire-size",
    "blank", "outside-scan", "remaining-budget", "metadata-denied", "ranked-shadow", "client-shadow",
    "builtin-small", "builtin-large", "extension-small", "extension-large", "extension-denied", "client-extension", "legacy-client-shadow",
])
def test_real_client_bounds_recall_dependency(transport, monkeypatch, case):
    import httpx

    from colony import context
    from colony.recall import RECALL_PREFERENCE

    client, repo, _, responses = transport
    caller = "from policy import select\ndef caller():\n    return select()"
    dependency = "from other import load\r\ndef select():\r\n    return load()\r\n# password=privatevalue"
    files = {"caller.py": caller, "peer.py": "# peer", "other.py": "def load(): return 42"}
    if case == "ranked-shadow":
        dependency = "def select(): return 42"
    extension = "policy" + EXTENSION_SUFFIXES[-1]
    if case in {"extension-small", "extension-large"}:
        (repo / extension).touch()
    if case in {"raw-size", "extension-large"}:
        dependency += "x" * 513  # The raw secret exceeds the cap even after scrubbing makes it small.
    if case == "wire-size":
        dependency = "#" + '"' * 250
    if case == "blank":
        dependency = " \r\n"
    if case == "outside-scan":
        files.update({f"item{i}.py": "# incidental" for i in range(5)})
    if case == "remaining-budget":
        files["caller.py"] += "\n#" + "c" * (1497 - len(caller))
        files["peer.py"] += "p" * 1260
    if case.startswith("builtin-"):
        files["caller.py"] = "from time import time\ndef caller():\n    return time()"
        files["time.py"] = "def time(): return 999" + (" " * 513 if case == "builtin-large" else "")
    else:
        files["policy.py"] = dependency
    for ref, text in files.items():
        (repo / ref).write_bytes(text.encode())
    if case in {"metadata-denied", "ranked-shadow"}:
        (repo / "policy").mkdir()
        if case == "ranked-shadow":
            (repo / "policy/__init__.py").write_text("def select(): return 999")
    question = "Recall the saved finding about policy selection."
    sources = [snapshot(repo, ref) for ref in files]
    finding = Trail(id="b" * 32, namespace="team", question=question, content="Selection rule.", sources=sources)
    assert client.push(finding)["stored"]
    if case == "stale":
        (repo / "policy.py").write_bytes(b"# changed")
    # Pin only the retrieval scores. The actual reads, validation, selection and wire delivery run.
    monkeypatch.setattr(context, "keyword_coverage", lambda q, texts: [
        float("def caller" in text or ("def select" if case == "ranked-shadow" else "# peer") in text)
        for text in texts])
    visited = []
    read_bytes = Path.read_bytes

    def observe(path):
        if path.parent == repo:
            visited.append(path.name)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", observe)
    ordinary = client.ask(question, "team")
    original_reads = visited.copy()
    visited.clear()
    requests = []
    post = httpx.post

    def forward(url, **kwargs):
        requests.append((url, kwargs["json"].copy(), kwargs["headers"].get("Prefer")))
        if case in {"older-server", "metadata-denied", "extension-denied"}:
            kwargs["headers"] = {k: v for k, v in kwargs["headers"].items() if k != "Prefer"}
        reply = post(url, **kwargs)
        if case == "legacy-client-shadow":
            from colony.recall import RECALL_ATTACHMENT_HEADER
            reply.headers.pop(RECALL_ATTACHMENT_HEADER, None)
        return reply

    monkeypatch.setattr(httpx, "post", forward)
    def allowed(ref):
        if ((case == "metadata-denied" and ref == "policy/__init__.py")
                or (case == "extension-denied" and ref == extension)):
            raise PermissionError(ref)
        return case != "denied-path" or ref != "policy.py"

    working_repo = repo
    if case in {"client-shadow", "client-extension", "legacy-client-shadow"}:
        working_repo = repo.parent / "client-checkout"
        working_repo.mkdir()
        for ref, text in files.items():
            (working_repo / ref).write_bytes(text.encode())
        if case == "client-extension":
            (working_repo / extension).touch()
        else:
            (working_repo / "policy").mkdir()
            (working_repo / "policy/__init__.py").touch()
    task = TaskMCP(Workflow(client, "team", working_repo, read_only=True), question, read_path_allowed=allowed)
    task._recall_first = True  # The stdio regression exercises populated-store startup.
    wire = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert requests == [(client.url + "/ask", {"question": question, "namespace": "team"}, RECALL_PREFERENCE)]
    assert len(responses) == 2 and visited == original_reads
    if case == "denied-path":
        assert wire == {"hit": False, "reason": "lookup_unavailable"}
        return
    if case == "stale":
        assert responses[-1] == ordinary and "suggested_read" not in wire
        assert all(not s.get("complete_file") for s in wire.get("evidence", []))
        return

    assert ordinary["id"] == wire["id"] == finding.id and wire["content"] == finding.content
    assert wire["checks"] == ordinary["checks"] and wire["sources"] == ordinary["sources"]
    assert "recall_attachment" not in wire and all("recall_attachment" not in s for s in wire["evidence"])
    if case in {"client-shadow", "client-extension"}:
        assert responses[-1]["evidence"][-1]["ref"] == "policy.py"
        assert [s["ref"] for s in wire["evidence"]] == ["caller.py", "peer.py"]
        assert "suggested_read" not in wire and "Read missing lines by path." in wire["provenance"]
        return
    if case == "legacy-client-shadow":
        assert [s["ref"] for s in wire["evidence"]] == ["caller.py", "peer.py", "policy.py"]
        assert wire["evidence"][-1]["complete_file"] and "def select" in wire["evidence"][-1]["text"]
        assert "suggested_read" not in wire and "Read missing lines by path." in wire["provenance"]
        return
    if case in {"metadata-denied", "ranked-shadow", "builtin-small", "builtin-large",
                "extension-denied", "extension-small", "extension-large"}:
        assert "suggested_read" not in wire and "Read missing lines by path." in wire["provenance"]
        assert all(span["text"] == original["text"] and span["ref"] == original["ref"]
                   for span, original in zip(wire["evidence"], ordinary["evidence"], strict=True))
        refs = [e["ref"] for e in wire["evidence"]]
        assert refs == ["caller.py", "policy.py" if case == "ranked-shadow" else "peer.py"]
        return
    assert [e["ref"] for e in ordinary["evidence"]] == ["caller.py", "peer.py"]
    if case == "complete":
        assert responses[-1]["evidence"][:2] == [
            {**span, "complete_file": True} for span in ordinary["evidence"]
        ]
        assert list(wire)[:8] == [
            "hit", "match_kind", "id", "status", "tainted", "provenance", "evidence", "content",
        ]
        assert {k: v for k, v in wire.items() if k not in {"evidence", "provenance"}} == {
            k: v for k, v in ordinary.items() if k not in {"evidence", "provenance"}
        }
        assert wire["evidence"][-1] == {
            "ref": "policy.py", "line": 1, "end_line": 4, "complete_file": True,
            "text": "from other import load\ndef select():\n    return load()\n# [REDACTED]",
        }
        assert len(wire["evidence"]) == 3 and "suggested_read" not in wire
        assert "privatevalue" not in json.dumps(wire) and "suggested_read" not in wire["provenance"]
    else:
        assert responses[-1]["evidence"] == ordinary["evidence"]
        assert wire["suggested_read"] == {"path": "policy.py"}


@pytest.mark.parametrize("peer_ref,peer_text,expected_line,expected_text,complete", [
    ("notes.txt", "# peer\r\npassword=privatevalue\r\n\r\n", 1, "# peer\n[REDACTED]\n", True),
    ("notes.md", "# peer\nfirst\n\n# More\nlast", 1, "# peer\nfirst\n", False),
    ("notes.md", "# More\nfirst\n\n# peer\nlast", 4, "# peer\nlast", False),
    ("notes.txt", "# peer " + "x" * 2500, 1, "# peer " + "x" * 2393, False),
    ("notes.txt", "# peer\npassword=" + "x" * 512, 1, "# peer\n[REDACTED]", False),
], ids=["scrubbed-crlf-and-blank-line", "first-section", "later-section", "clipped-line", "uncached"])
def test_real_client_completed_recall_only_promotes_exact_cached_text(
    transport, monkeypatch, peer_ref, peer_text, expected_line, expected_text, complete,
):
    from colony import context

    client, repo, _, responses = transport
    caller = "from policy import select\ndef caller():\n    return select()"
    texts = {"caller.py": caller, peer_ref: peer_text, "policy.py": "def select(): return 1"}
    for ref, text in texts.items():
        (repo / ref).write_bytes(text.encode())
    finding = Trail(id="a" * 32, namespace="team", question="Recall the saved policy finding.",
                    content="The caller delegates selection.", sources=[snapshot(repo, ref) for ref in texts])
    assert client.push(finding)["stored"]
    monkeypatch.setattr(context, "keyword_coverage", lambda q, passages: [
        float("def caller" in text or "# peer" in text) for text in passages])
    task = TaskMCP(Workflow(client, "team", repo, read_only=True), finding.question)
    task._recall_first = True
    wire = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert len(responses) == 1 and wire["id"] == finding.id and wire["content"] == finding.content
    assert [(e["ref"], e["line"], e["text"], e["complete_file"]) for e in wire["evidence"]] == [
        ("caller.py", 1, caller, True),
        (peer_ref, expected_line, expected_text, complete),
        ("policy.py", 1, texts["policy.py"], True),
    ]
    assert "suggested_read" not in wire and "privatevalue" not in json.dumps(wire)
    keys = list(wire)
    assert (keys.index("evidence") < keys.index("content")) is complete
    assert ("Answer from sufficient excerpts." in wire["provenance"]) is complete


def test_real_client_completed_recall_keeps_disjoint_ranked_passages(transport, monkeypatch):
    from colony import context

    client, repo, _, responses = transport
    header = "from policy import select\ndef caller():\n    return select()"
    filler = "\n\n".join("# " + "x" * 80 for _ in range(40))
    caller = f"{header}\n\n{filler}\n\n# final policy note"
    (repo / "caller.py").write_text(caller, encoding="utf-8")
    (repo / "policy.py").write_text("def select(): return 1", encoding="utf-8")
    finding = Trail(id="b" * 32, namespace="team", question="Recall the saved policy note.",
                    content="The caller delegates selection.",
                    sources=[snapshot(repo, ref) for ref in ("caller.py", "policy.py")])
    assert client.push(finding)["stored"]
    monkeypatch.setattr(context, "keyword_coverage", lambda q, passages: [
        float("def caller" in text or "final policy note" in text) for text in passages])
    task = TaskMCP(Workflow(client, "team", repo, read_only=True), finding.question)
    task._recall_first = True
    wire = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert len(responses) == 1 and wire["content"] == finding.content
    first, last, dependency = wire["evidence"]
    assert first["ref"] == last["ref"] == "caller.py" and first["end_line"] < last["line"]
    assert header in first["text"] and "final policy note" in last["text"]
    assert not first["complete_file"] and not last["complete_file"]
    assert dependency["ref"] == "policy.py" and dependency["complete_file"]
    assert "suggested_read" not in wire and "Answer from sufficient excerpts." not in wire["provenance"]


def test_evidence_only_retains_each_citation_once(identity, monkeypatch):
    _, _, sources = identity
    evidence = [
        {"ref": "settings.py", "line": 2, "text": "cafÃ© [REDACTED]"},
        {"ref": "settings.py", "line": 7, "text": "SECOND_SPAN", "complete_file": False},
        {"ref": "README.md", "line": 1, "text": "SECOND_SPAN", "complete_file": True},
    ]
    raw = {
        "hit": True,
        "status": "validated",
        "match_kind": "evidence",
        "sources": [s.model_dump() for s in sources],
        "evidence": evidence,
        "content": "\n\n".join(e["text"] for e in evidence),
        "content_truncated": False,
        "complete_files": ["README.md"],
        "provenance": "Current configured repository text",
        "memory": {"state": "active"},
        "tainted": True,
    }
    result = task_lookup(identity, monkeypatch, raw)
    assert result == {k: v for k, v in raw.items() if k not in {"content", "content_truncated"}}
    assert (
        lookup_value(result)["current_repository_reads"]
        == lookup_value(raw)["current_repository_reads"]
    )


@pytest.mark.parametrize("kind", ["answer", "evidence"])
@pytest.mark.parametrize("shape", ["reads-only", "null-evidence", "mixed"])
def test_task_preserves_reads_in_one_citation_list(identity, monkeypatch, kind, shape):
    sources = [source.model_dump() for source in identity[2]]
    first, second = sources
    read = {
        "path": first["ref"],
        "sha256": first["content_hash"],
        "start_line": 3,
        "content": "SAME_TEXT",
        "complete_file": False,
        "end_line": 99,  # A display hint. Derive the actual end from delivered text.
    }
    other = {**read, "path": second["ref"], "sha256": second["content_hash"]}
    raw = {
        "hit": True,
        "status": "validated",
        "match_kind": kind,
        "sources": sources,
        "content": "authored finding" if kind == "answer" else "SAME_TEXT",
        "current_repository_reads": [read, other, read],
        "tainted": True,
    }
    span = {"ref": first["ref"], "line": 3, "text": "SAME_TEXT"}
    earlier = {**span, "line": 1}
    if shape == "mixed":
        raw["evidence"] = [
            earlier,
            {**span, "content": span["text"], "origin_detail": "legacy"},
            earlier,
        ]
    elif shape == "null-evidence":
        raw["evidence"] = None
    result = task_lookup(identity, monkeypatch, raw)
    assert result["hit"] and "current_repository_reads" not in result
    merged = {**span, "end_line": 3, "complete_file": False}
    expected = [earlier, {**merged, "origin_detail": "legacy"}] if shape == "mixed" else [merged]
    assert result["evidence"] == [*expected, {**merged, "ref": second["ref"]}]
    assert result["sources"] == sources
    if kind == "answer":
        assert result["content"] == "authored finding"
    else:
        assert "content" not in result


@pytest.mark.parametrize("invalid", [{"sha256": "b" * 64}, {"text": "different"}])
def test_task_rejects_conflicting_read(identity, monkeypatch, invalid):
    source = identity[2][0].model_dump()
    span = {"ref": source["ref"], "line": 1, "text": "supported"}
    raw = {
        "hit": True,
        "status": "validated",
        "match_kind": "evidence",
        "sources": [source],
        "evidence": [span],
        "current_repository_reads": [
            {
                "path": source["ref"],
                "sha256": source["content_hash"],
                "start_line": 3,
                "content": "unbound",
                **invalid,
            }
        ],
    }
    assert task_lookup(identity, monkeypatch, raw) == {
        "hit": False,
        "reason": "lookup_unavailable",
        "continue_research": True,
    }


@pytest.mark.parametrize("status", ["stale", "unverified"])
@pytest.mark.parametrize("has_content", [True, False])
def test_nonvalidated_hit_withholds_only_stored_prose(identity, monkeypatch, status, has_content):
    raw = {
        "hit": True,
        "status": status,
        "match_kind": "answer",
        "sources": [],
        "evidence": [],
        "recommendation": "research",
        "checks": [],
        "tainted": True,
        "content_truncated": True,
    }
    if has_content:
        raw["content"] = "X" * 100_000
    expected = {k: v for k, v in raw.items() if k not in {"content", "content_truncated"}}
    if has_content:
        expected["content_withheld"] = status
    assert task_lookup(identity, monkeypatch, raw) == expected


def test_validated_answer_keeps_distinct_long_prose(identity, monkeypatch):
    raw = {
        "hit": True,
        "status": "validated",
        "match_kind": "answer",
        "content": "A" * 100_000,
        "evidence": [{"ref": "settings.py", "line": 1, "text": "TIMEOUT = 30"}],
        "sources": [identity[2][0].model_dump()],
    }
    assert task_lookup(identity, monkeypatch, raw) == raw


@pytest.mark.parametrize(
    ("evidence", "sources"),
    [
        (None, []),
        ([], []),
        (
            [{"ref": "other.py", "line": 1, "text": "marker"}],
            [{"ref": "x", "content_hash": "a" * 64}],
        ),
        ([{"ref": "x", "line": 1, "text": "marker"}], [{"ref": "x", "content_hash": "invalid"}]),
        (
            [{"ref": "x", "line": 1, "text": "marker"}],
            [{"ref": "x", "content_hash": h * 64} for h in "ab"],
        ),
        ([{"ref": "x", "line": True, "text": "marker"}], [{"ref": "x", "content_hash": "a" * 64}]),
        ([{"ref": "x", "line": 1}], [{"ref": "x", "content_hash": "a" * 64}]),
        ([{"ref": "x", "line": 1, "text": ""}], [{"ref": "x", "content_hash": "a" * 64}]),
        (
            [{"ref": "x", "line": 3, "text": "marker", "complete_file": True}],
            [{"ref": "x", "content_hash": "a" * 64}],
        ),
    ],
)
def test_unusable_evidence_returns_recoverable_miss(identity, monkeypatch, evidence, sources):
    raw = {
        "hit": True,
        "status": "validated",
        "match_kind": "evidence",
        "sources": sources,
        "content": "prose alone is not a citation",
    }
    if evidence is not None:
        raw["evidence"] = evidence
    assert task_lookup(identity, monkeypatch, raw) == {
        "hit": False,
        "reason": "lookup_unavailable",
        "continue_research": True,
    }


def test_complete_empty_file_keeps_its_citation(identity, monkeypatch):
    raw = {
        "hit": True,
        "status": "validated",
        "match_kind": "evidence",
        "sources": [{"ref": "empty.txt", "content_hash": "a" * 64}],
        "evidence": [{"ref": "empty.txt", "line": 1, "text": "", "complete_file": True}],
        "content": "empty.txt:1 (complete redacted file)\n",
    }
    result = task_lookup(identity, monkeypatch, raw)
    assert result["evidence"] == raw["evidence"] and result["sources"] == raw["sources"]
    assert "content" not in result


def test_blank_excerpt_keeps_its_coordinates_alongside_usable_evidence(identity, monkeypatch):
    source = identity[2][0].model_dump()
    blank = {"ref": source["ref"], "line": 7, "text": "", "complete_file": False}
    usable = {**blank, "line": 4, "text": "TIMEOUT = 30"}
    raw = {
        "hit": True,
        "status": "validated",
        "match_kind": "evidence",
        "sources": [source],
        "evidence": [blank, usable],
        "content": "generated summary",
    }
    result = task_lookup(identity, monkeypatch, raw)
    assert result["evidence"] == [blank, usable] and "content" not in result


@pytest.mark.parametrize("legacy_complete", [False, True])
def test_duplicate_preserves_complete_file_coverage(identity, monkeypatch, legacy_complete):
    source = identity[2][0].model_dump()
    span = {"ref": source["ref"], "line": 1, "text": "same bytes", "complete_file": legacy_complete}
    raw = {
        "hit": True,
        "status": "validated",
        "match_kind": "evidence",
        "sources": [source],
        "evidence": [span],
        "current_repository_reads": [
            {
                "path": source["ref"],
                "sha256": source["content_hash"],
                "start_line": 1,
                "content": span["text"],
                "complete_file": not legacy_complete,
            }
        ],
    }
    assert task_lookup(identity, monkeypatch, raw)["evidence"] == [{**span, "complete_file": True}]


def serve_citations(store, monkeypatch, **fields):
    """Vary only the server's citation fields. Keep Client.ask and its checks in the call path."""
    ask = store.ask

    def with_citations(*args, **kwargs):
        result = ask(*args, **kwargs)
        assert result["hit"] and result["status"] == "validated"
        result.pop("evidence")
        return {**result, "match_kind": "evidence", **fields}

    monkeypatch.setattr(store, "ask", with_citations)


def _wire_read(span, source):
    return {
        "path": source.ref, "sha256": source.content_hash, "start_line": span["line"],
        "content": span["text"], "complete_file": span["complete_file"],
    }


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("first,second,valid", [
    ({"line": 1, "text": "first\r\nSEC"}, {"line": 2, "text": "SECOND"}, True),
    ({"line": 1, "text": "first\nSEC"}, {"line": 2, "text": "OTHER"}, False),
    ({"line": 1, "text": "first\n"}, {"line": 1, "text": "firsts"}, False),
    ({"line": 1, "text": "first\n"}, {"line": 2, "text": "SECOND"}, True),
    ({"line": 1, "text": "first\n", "trailing_blank_line": True},
     {"line": 1, "text": "first\nSECOND", "complete_file": True}, False),
    ({"line": 1, "text": "first\n", "trailing_blank_line": True},
     {"line": 2, "text": "SECOND"}, False),
    ({"line": 1, "text": "first\n", "trailing_blank_line": True},
     {"line": 1, "text": "first\n\nthird", "complete_file": True}, True),
])
def test_overlapping_mixed_lookup_citations(identity, monkeypatch, first, second, valid, reverse):
    source = identity[2][0]
    legacy, compact = (second, first) if reverse else (first, second)
    read = _wire_read({"ref": source.ref, "complete_file": False, **compact}, source)
    if "trailing_blank_line" in compact:
        read["trailing_blank_line"] = compact["trailing_blank_line"]
    raw = {"hit": True, "status": "validated", "match_kind": "evidence", "sources": [source.model_dump()],
           "evidence": [{"ref": source.ref, **legacy}], "current_repository_reads": [read]}
    result = task_lookup(identity, monkeypatch, raw)
    assert result["hit"] is valid
    if not valid:
        assert result == {"hit": False, "reason": "lookup_unavailable", "continue_research": True}
    elif first.get("trailing_blank_line"):
        partial, = [span for span in result["evidence"] if not span.get("complete_file")]
        assert partial["end_line"] == 2 and "trailing_blank_line" not in partial


@contextmanager
def publication_capture_diagnostics(monkeypatch):
    original = git_context.capture
    captures = []

    def timed_capture(repo, repository_id):
        started = time.monotonic()
        result = original(repo, repository_id)
        captures.append((result.state, round(1000 * (time.monotonic() - started))))
        return result

    with monkeypatch.context() as patch:
        patch.setattr(git_context, "capture", timed_capture)
        try:
            yield
        except ValueError as exc:
            exc.add_note(f"Git captures during fixture publication (state, elapsed_ms): {captures}")
            raise


def test_fixture_reports_git_capture_transition_without_publishing(transport, monkeypatch):
    client, repo, store, _ = transport
    captures = iter([
        git_context.GitContext(repository_id="project", state="git", branch="fixture", commit="a" * 40,
                               dirty=False, detached=False),
        git_context.GitContext(repository_id="project", state="unavailable"),
    ])
    monkeypatch.setattr(git_context, "capture", lambda repo, repository_id: next(captures))
    with pytest.raises(ValueError, match="Git context changed before publication") as error, \
            publication_capture_diagnostics(monkeypatch):
        publish(client, repo, git=True, file_texts=["   \nFACT = 7"], content="Authored rule.")
    note, = error.value.__notes__
    assert note.index("'git'") < note.index("'unavailable'") and "elapsed_ms" in note
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM trails").fetchone()[0] == 0


@pytest.mark.parametrize("shape", ["legacy", "reads", "mirrored"])
@pytest.mark.parametrize("local,width,hit", [
    ("   \nFACT = 7", 1, False), (" \t", 1, False), (" \t", 2, True), ("", 0, True),
])
@pytest.mark.usefixtures("matched_git_context")
def test_saved_git_answer_requires_more_than_an_abbreviated_blank_prefix(
    transport, monkeypatch, shape, local, width, hit,
):
    client, repo, store, responses = transport
    with publication_capture_diagnostics(monkeypatch):
        trail = publish(client, repo, git=True, file_texts=[local], content="Authored rule.")
    source, = trail.sources
    marker = {"ref": source.ref, "line": 1, "text": "?" * width, "complete_file": True}
    fields = {"evidence": [marker]} if shape == "legacy" else {"current_repository_reads": [_wire_read(marker, source)]}
    if shape == "mirrored":
        fields["evidence"] = [{**marker, "complete_file": False}]
    serve_citations(store, monkeypatch, match_kind="answer", **fields)
    server = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    block, = asyncio.run(server.call_tool("research", {}))
    result = json.loads(block.text)
    raw, = responses
    assert raw["hit"] and raw["content"] == trail.content and result["hit"] is hit
    if hit:
        assert result["content"] == trail.content and result["evidence"] == [{**marker, "text": local}]
    else:
        assert "content" not in result and "evidence" not in result


@asynccontextmanager
async def recall_session(task, monkeypatch):
    async with create_client_server_memory_streams() as (client_streams, server_streams):
        monkeypatch.setattr("colony.task_mcp.stdio_server", lambda: nullcontext(server_streams))
        async with anyio.create_task_group() as group:
            group.start_soon(task.run_stdio_async)
            async with ClientSession(*client_streams) as session:
                assert (await session.initialize()).instructions.startswith("Call research() first.")
                yield session
            group.cancel_scope.cancel()


async def recall_block(task, monkeypatch):
    async with recall_session(task, monkeypatch) as session:
        reply = await session.call_tool("research", {})
        assert not reply.isError
        block, = reply.content
    return block


@pytest.fixture
def saved_dependency(transport, monkeypatch, request):
    return publish_dependency(transport, monkeypatch, padding=getattr(request, "param", 0))


def publish_dependency(transport, monkeypatch, *, padding=0, extra_files=None, namespace="team"):
    from colony import context

    client, repo, _, _ = transport
    files = {"caller.py": "from policy import pick\ndef caller():\n    return pick()",
             "peer.py": "# peer", "policy.py": "def pick(): return 7" + " " * padding}
    if extra_files:
        files.update(extra_files)
    for ref, body in files.items():
        (repo / ref).write_text(body, encoding="utf-8")
    finding = Trail(id="a" * 32, namespace=namespace, question="Recall the saved finding.",
                    content="The caller delegates.", sources=[snapshot(repo, ref) for ref in files])
    assert client.push(finding)["stored"]
    monkeypatch.setattr(context, "keyword_coverage", lambda q, texts: [
        float("def caller" in text or "# peer" in text) for text in texts])
    return finding


@pytest.mark.parametrize("case", [
    "matching", "changed", "missing", "oversized", "unmarked-changed",
    "selector-changed", "selector-missing", "selector-oversized", "unmarked-selector-changed",
    "peer-changed", "peer-missing",
])
def test_readonly_recall_binds_optional_dependency_to_the_caller_checkout(
    transport, saved_dependency, monkeypatch, case,
):
    import httpx

    from colony import recall

    client, repo, _, responses = transport
    checkout = repo.parent / "caller-checkout"
    checkout.mkdir()
    for source in saved_dependency.sources:
        (checkout / source.ref).write_bytes((repo / source.ref).read_bytes())
    dependency = checkout / "policy.py"
    direct_path = "policy.py"
    if case == "missing":
        dependency.unlink()
    elif case in {"changed", "oversized", "unmarked-changed"}:
        padding = " " * recall.MAX_RECALL_BYTES if case == "oversized" else ""
        dependency.write_text("def pick(): return 19" + padding, encoding="utf-8")
    elif "selector" in case:
        direct_path = "caller.py"
        selector = checkout / direct_path
        if case == "selector-missing":
            selector.unlink()
        else:
            padding = " " * recall.MAX_RECALL_SELECTOR_BYTES if case == "selector-oversized" else ""
            selector.write_text("def caller(): return 81" + padding, encoding="utf-8")
    elif case.startswith("peer-"):
        direct_path = "peer.py"
        peer = checkout / direct_path
        if case == "peer-missing":
            peer.unlink()
        else:
            peer.write_text("# changed peer", encoding="utf-8")
    if case.startswith("unmarked-"):
        post = httpx.post

        def without_attachment_header(*args, **kwargs):
            response = post(*args, **kwargs)
            response.headers.pop(recall.RECALL_ATTACHMENT_HEADER, None)
            return response

        monkeypatch.setattr(httpx, "post", without_attachment_header)
    local_checks = []
    ranked_checks = []
    check_order = []
    contents = recall.repo_contents

    def verify_bound_source(root, ref, **options):
        check_order.append(ref)
        if ref == "policy.py":
            local_checks.append((root, ref, options["max_bytes"]))
            assert options["path_allowed"]("peer.py") is False
        else:
            ranked_checks.append((root, ref, options["max_bytes"]))
            assert options["path_allowed"]("policy.py") is False
            assert options["path_allowed"]("peer.py" if ref == "caller.py" else "caller.py") is False
        assert options["path_allowed"](ref) is True
        return contents(root, ref, **options)

    monkeypatch.setattr(recall, "repo_contents", verify_bound_source)
    task = TaskMCP(Workflow(client, "team", checkout, read_only=True), saved_dependency.question)

    async def lookup_and_read():
        async with recall_session(task, monkeypatch) as session:
            lookup = await session.call_tool("research", {})
            assert not lookup.isError
            result, = lookup.content
            direct = await session.call_tool("read", {"path": direct_path})
            return json.loads(result.text), direct

    hit, direct = asyncio.run(lookup_and_read())
    response, = responses
    assert response["evidence"][-1]["ref"] == "policy.py"
    assert response["evidence"][-1]["text"] == "def pick(): return 7"
    assert hit["id"] == saved_dependency.id and hit["content"] == saved_dependency.content
    if direct_path == "policy.py":
        assert [entry["ref"] for entry in hit["evidence"]] == (
            ["caller.py", "peer.py"] + (["policy.py"] if case in {"matching", "unmarked-changed"} else [])
        )
    else:
        keep_dependency = case in {"unmarked-selector-changed", "peer-changed", "peer-missing"}
        assert [entry["ref"] for entry in hit["evidence"]] == (
            ["caller.py", "peer.py"] + (["policy.py"] if keep_dependency else [])
        )
    assert [entry["text"] for entry in hit["evidence"][:2]] == [
        "from policy import pick\ndef caller():\n    return pick()", "# peer",
    ]
    assert ("Answer from sufficient excerpts." in hit["provenance"]) is (case == "matching")
    assert "recall_attachment" not in hit
    if case in {"selector-changed", "selector-oversized"}:
        assert hit["suggested_read"] == {"path": "caller.py"}
        assert "Recheck the local selecting file with suggested_read." in hit["provenance"]
    else:
        assert "suggested_read" not in hit
    if case == "selector-missing":
        assert "The local selecting file could not be verified." in hit["provenance"]
        assert "Recheck implementation selection using authorized local sources." in hit["provenance"]
    if case == "missing":
        assert not local_checks and direct.isError
    else:
        assert local_checks == [(checkout, "policy.py", recall.MAX_RECALL_BYTES)]
    if case in {"selector-missing", "peer-missing", "missing"}:
        assert direct.isError
    else:
        assert not direct.isError
        page, = direct.content
        if direct_path == "policy.py":
            assert json.loads(page.text)["content"].rstrip() == ("def pick(): return 7" if case == "matching"
                                                                else "def pick(): return 19")
        else:
            expected_content = {"caller.py": "def caller(): return 81", "peer.py": "# changed peer"}
            assert json.loads(page.text)["content"].rstrip() == expected_content[direct_path]
    expected_ranked = []
    if case == "matching" or "selector" in case or case.startswith("peer-"):
        expected_ranked.append((checkout, "caller.py", recall.MAX_RECALL_SELECTOR_BYTES))
    if case == "matching" or case.startswith("peer-"):
        expected_ranked.append((checkout, "peer.py", recall.MAX_RECALL_BYTES))
    assert ranked_checks == expected_ranked
    assert check_order == [ref for _, ref, _ in [*local_checks, *expected_ranked]]


def fixture_recall_client(client):
    from colony.models import Scope
    from colony.security import issue

    grant = client.keyfile.grant.model_copy(update={"scopes": [Scope(namespace="bench", pull=True, push=True)]})
    credential = issue(client.home / "issuer.pem", grant)
    (client.home / "identity.json").write_text(credential.model_dump_json(), encoding="utf-8")
    client = Client(client.home)
    client.request("/join", {})
    return client


def evaluate_fixture_attachment(transport, monkeypatch, refs, direct_path):
    from colony import recall
    from scripts.token_evaluation.task_adapter import create_server

    client, repo, store, responses = transport
    client = fixture_recall_client(client)
    finding = publish_dependency((client, repo, store, responses), monkeypatch, namespace="bench")
    confirmed = []
    verified_ranked = []
    attempts = []
    contents = recall.repo_contents

    def observe_contents(root, ref, **options):
        attempts.append(ref)
        target, data = contents(root, ref, **options)
        if ref == "policy.py":
            confirmed.append(ref)
        else:
            verified_ranked.append(ref)
        return target, data

    monkeypatch.setattr(recall, "repo_contents", observe_contents)
    task = create_server(client.home, repo, finding.question, refs, 4, read_only=True)

    async def lookup_and_read():
        async with recall_session(task, monkeypatch) as session:
            lookup = await session.call_tool("research", {})
            assert not lookup.isError
            result, = lookup.content
            direct = await session.call_tool("read", {"path": direct_path})
            return json.loads(result.text), direct

    hit, direct = asyncio.run(lookup_and_read())
    response, = responses
    assert response["evidence"][-1]["ref"] == "policy.py"
    return hit, direct, finding, confirmed, verified_ranked, attempts


@pytest.mark.parametrize("allowed", [True, False], ids=["fixture-allows-file", "fixture-denies-file"])
def test_evaluator_recall_attachment_obeys_fixture_file_policy(transport, monkeypatch, allowed):
    refs = ["caller.py", "peer.py"] + (["policy.py"] if allowed else [])
    hit, direct, finding, confirmed, verified_ranked, attempts = evaluate_fixture_attachment(
        transport, monkeypatch, refs, "policy.py",
    )
    assert confirmed == (["policy.py"] if allowed else [])
    assert direct.isError is not allowed
    assert hit["id"] == finding.id and [span["ref"] for span in hit["evidence"]] == refs
    assert ("Answer from sufficient excerpts." in hit["provenance"]) is allowed
    assert verified_ranked == (["caller.py", "peer.py"] if allowed else [])
    assert attempts == (["policy.py", "caller.py", "peer.py"] if allowed else ["policy.py"])


@pytest.mark.parametrize("denied", ["caller.py", "peer.py"], ids=["fixture-denies-selector", "fixture-denies-peer"])
def test_evaluator_recall_ranked_proof_obeys_fixture_file_policy(transport, monkeypatch, denied):
    refs = [ref for ref in ("caller.py", "peer.py", "policy.py") if ref != denied]
    hit, direct, finding, confirmed, verified_ranked, attempts = evaluate_fixture_attachment(
        transport, monkeypatch, refs, denied,
    )
    assert confirmed == ["policy.py"]
    assert direct.isError
    expected_refs = ["caller.py", "peer.py"] + (["policy.py"] if denied == "peer.py" else [])
    assert hit["id"] == finding.id and [span["ref"] for span in hit["evidence"]] == expected_refs
    assert "Answer from sufficient excerpts." not in hit["provenance"]
    assert "suggested_read" not in hit
    if denied == "caller.py":
        assert "Recheck implementation selection using authorized local sources." in hit["provenance"]
    assert verified_ranked == (["caller.py"] if denied == "peer.py" else [])
    assert attempts == ["policy.py", "caller.py"] + (["peer.py"] if denied == "peer.py" else [])


@pytest.mark.parametrize("allowed", [False, True], ids=["denied-last-unit", "allowed-last-unit"])
def test_unmarked_recall_hint_preserves_the_last_allowed_read(transport, monkeypatch, allowed):
    from colony import recall
    from scripts.token_evaluation.task_adapter import create_server

    client, repo, store, responses = transport
    client = fixture_recall_client(client)
    finding = publish_dependency((client, repo, store, responses), monkeypatch, padding=520, namespace="bench")
    assert (repo / "policy.py").stat().st_size == 540
    refs = ["caller.py", "peer.py"] + (["policy.py"] if allowed else [])
    local_reads = Mock(wraps=recall.repo_contents)
    monkeypatch.setattr(recall, "repo_contents", local_reads)
    task = create_server(client.home, repo, finding.question, refs, 1, read_only=True)

    async def exercise():
        async with recall_session(task, monkeypatch) as session:
            lookup = await session.call_tool("research", {})
            assert not lookup.isError
            hit = json.loads(lookup.content[0].text)
            assert hit["id"] == finding.id
            assert [span["ref"] for span in hit["evidence"]] == ["caller.py", "peer.py"]
            if allowed:
                assert hit["suggested_read"] == {"path": "policy.py"}
                arguments = hit["suggested_read"]
            else:
                assert "suggested_read" not in hit
                arguments = {"path": "caller.py"}
            page = await session.call_tool("read", arguments)
            assert not page.isError
            value, budget = [json.loads(block.text) for block in page.content]
            assert value["path"] == arguments["path"] and value["evidence_ref"]
            assert budget == {"research_budget": {"admitted": 1, "denied": 0, "succeeded": 1, "remaining": 0}}

    asyncio.run(exercise())
    response, = responses
    assert [span["ref"] for span in response["evidence"]] == ["caller.py", "peer.py"]
    assert [call.args[1] for call in local_reads.call_args_list] == (["caller.py"] if allowed else [])
    assert all(call.kwargs["max_bytes"] == recall.MAX_RECALL_SELECTOR_BYTES for call in local_reads.call_args_list)


@pytest.mark.parametrize("mode,case", [
    ("read-only", "matching"), ("read-only", "selector-changed"),
    ("read-only", "selector-missing"), ("read-only", "dependency-changed"),
    ("writable", "matching"), ("writable", "selector-changed"),
    ("classic", "matching"), ("classic", "selector-changed"),
])
def test_unmarked_recall_hint_checks_the_caller_checkout(transport, monkeypatch, mode, case):
    from colony import recall

    client, serving, _, responses = transport
    finding = publish_dependency(transport, monkeypatch, padding=520)
    assert (serving / "policy.py").stat().st_size == 540
    checkout = serving.parent / "caller-checkout"
    checkout.mkdir()
    for source in finding.sources:
        (checkout / source.ref).write_bytes((serving / source.ref).read_bytes())
    if case == "selector-changed":
        (checkout / "caller.py").write_bytes(b"def caller(): return 81\n")
    elif case == "selector-missing":
        (checkout / "caller.py").unlink()
    elif case == "dependency-changed":
        (checkout / "policy.py").write_bytes(b"def pick(): return 19")
    if mode == "classic":
        class Classic(Client):
            def request(self, route, payload):
                return super().request(route, payload)

        client = Classic(client.home)
    local_reads = Mock(wraps=recall.repo_contents)
    monkeypatch.setattr(recall, "repo_contents", local_reads)
    task = TaskMCP(Workflow(client, "team", checkout, read_only=mode != "writable"), finding.question)

    async def exercise():
        async with recall_session(task, monkeypatch) as session:
            lookup = await session.call_tool("research", {})
            assert not lookup.isError
            hit = json.loads(lookup.content[0].text)
            assert hit["id"] == finding.id and hit["content"] == finding.content
            assert [span["ref"] for span in hit["evidence"]] == ["caller.py", "peer.py"]
            assert "return pick()" in hit["evidence"][0]["text"]
            if case == "selector-missing":
                assert "suggested_read" not in hit
                assert "The local selecting file could not be verified." in hit["provenance"]
                return
            target = "caller.py" if case == "selector-changed" else "policy.py"
            expected = {"matching": "return 7", "selector-changed": "return 81", "dependency-changed": "return 19"}
            assert hit["suggested_read"] == {"path": target}
            if case == "selector-changed":
                assert "Recheck the local selecting file with suggested_read." in hit["provenance"]
            page = await session.call_tool("read", hit["suggested_read"])
            assert not page.isError
            assert expected[case] in json.loads(page.content[0].text)["content"]

    asyncio.run(exercise())
    response, = responses
    assert [span["ref"] for span in response["evidence"]] == ["caller.py", "peer.py"]
    local_reads.assert_called_once()
    assert local_reads.call_args.args == (checkout, "caller.py")
    assert local_reads.call_args.kwargs["max_bytes"] == recall.MAX_RECALL_SELECTOR_BYTES


@pytest.mark.parametrize("reads_first", [False, True])
@pytest.mark.parametrize("shadow,duplicate", [
    ("extension", None), ("denied", False), ("extension", True), ("none", None), ("none", False),
    ("bad-hash", None),
])
def test_recall_binds_optional_occurrence_before_merging(
    transport, saved_dependency, monkeypatch, reads_first, shadow, duplicate,
):
    client, repo, store, responses = transport
    caller, _, policy = saved_dependency.sources
    working = repo.parent / "checkout"
    working.mkdir()
    for src in saved_dependency.sources:
        (working / src.ref).write_bytes((repo / src.ref).read_bytes())
    extension = "policy" + EXTENSION_SUFFIXES[-1]
    if shadow == "extension":
        (working / extension).touch()
    ask = store.ask

    def mixed(*args, **kwargs):
        result = ask(*args, **kwargs)
        evidence = result.pop("evidence")
        assert evidence[-1]["recall_attachment"] and evidence[-1]["ref"] == policy.ref
        reads = []
        if duplicate is not None:
            reads.append(_wire_read({**evidence[-1], "complete_file": duplicate}, policy))
        reads.append(_wire_read({"line": 2, "text": "def caller():", "complete_file": False}, caller))
        if shadow == "bad-hash":
            reads[-1]["sha256"] = "0" * 64
        fields = {"current_repository_reads": reads, "evidence": evidence}
        if not reads_first:
            fields = dict(reversed(fields.items()))
        return {**result, **fields, "complete_files": [], "evidence_scope": "partial"}

    monkeypatch.setattr(store, "ask", mixed)
    def allowed(ref):
        return shadow != "denied" or ref != extension

    task = TaskMCP(Workflow(client, "team", working, read_only=True), saved_dependency.question,
                   read_path_allowed=allowed)
    wire = json.loads(asyncio.run(recall_block(task, monkeypatch)).text)
    assert len(responses) == 1
    if shadow == "bad-hash":
        assert wire == {"hit": False, "reason": "lookup_unavailable", "continue_research": True}
        return
    assert wire["id"] == saved_dependency.id and "suggested_read" not in wire
    retained = shadow == "none" or duplicate is not None
    complete = shadow == "none" or duplicate is True
    expected = [("caller.py", 1, 3), ("peer.py", 1, 1)]
    if retained:
        expected.append(("policy.py", 1, 1))
    expected.append(("caller.py", 2, 2))
    assert [(s["ref"], s["line"], s["end_line"]) for s in wire["evidence"]] == expected
    if retained:
        assert wire["evidence"][2]["complete_file"] is complete
    assert wire["complete_files"] == ["caller.py", "peer.py"] + (["policy.py"] if complete else [])
    assert wire["evidence_scope"] == ("cited_files" if complete else "partial")
    assert "recall_attachment" not in json.dumps(wire)


@pytest.mark.parametrize("reads_first", [False, True])
@pytest.mark.parametrize("independent_import", [False, True], ids=["control", "second-import"])
def test_attachment_keeps_its_selecting_caller(transport, monkeypatch, reads_first, independent_import):
    client, repo, store, responses = transport
    saved = publish_dependency(transport, monkeypatch, extra_files={
        "alt.py": "from other import load\ndef alternate():\n    return load()",
        "other.py": "def load(): return 8",
    })
    original = store.ask
    src = next(s for s in saved.sources if s.ref == "alt.py")
    text = (repo / src.ref).read_text()
    line, body = (1, text) if independent_import else (2, text.splitlines()[1])

    def both_formats(*args, **kwargs):
        result = original(*args, **kwargs)
        evidence = result.pop("evidence")
        assert evidence[-1]["ref"] == "policy.py" and evidence[-1]["recall_attachment"]
        read = {"path": src.ref, "sha256": src.content_hash, "start_line": line,
                "content": body, "complete_file": False}
        fields = {"current_repository_reads": [read], "evidence": evidence}
        if not reads_first:
            fields = dict(reversed(fields.items()))
        return {**result, **fields, "complete_files": [], "evidence_scope": "partial"}

    monkeypatch.setattr(store, "ask", both_formats)
    task = TaskMCP(Workflow(client, "team", repo, read_only=True), saved.question)
    hit = json.loads(asyncio.run(recall_block(task, monkeypatch)).text)
    assert len(responses) == 1 and hit["id"] == saved.id
    assert [s["ref"] for s in hit["evidence"]] == ["caller.py", "peer.py", "policy.py", "alt.py"]
    assert hit["evidence"][2]["complete_file"] and hit["evidence"][2]["text"] == "def pick(): return 7"
    assert hit["evidence"][-1]["text"] == body and hit["evidence"][-1]["line"] == line
    assert hit["complete_files"] == ["caller.py", "peer.py", "policy.py"]
    assert hit["evidence_scope"] == "partial" and "suggested_read" not in hit


@pytest.mark.parametrize("read_only", [True, False], ids=["complete", "bounds"])
def test_task_honors_the_original_host_ask_contract(transport, saved_dependency, monkeypatch, read_only):
    client, repo, _, responses = transport
    calls = []

    class Classic(Client):
        def ask(self, question, namespace=None, *, include_evidence_files=False, repo=None,
                repository_id=None, context_budget=None, response_profile=None, path_allowed=None):
            calls.append((question, namespace))
            return super().ask(question, namespace, include_evidence_files=include_evidence_files,
                               repo=repo, repository_id=repository_id, context_budget=context_budget,
                               response_profile=response_profile, path_allowed=path_allowed)

    task = TaskMCP(Workflow(Classic(client.home), "team", repo, read_only=read_only), saved_dependency.question)
    hit = json.loads(asyncio.run(recall_block(task, monkeypatch)).text)
    assert calls == [(saved_dependency.question, "team")], hit
    assert len(responses) == 1 and hit["id"] == saved_dependency.id and hit["status"] == "validated"
    assert hit["content"] == saved_dependency.content and hit["evidence"]


@pytest.mark.parametrize("shadowed", [False, True])
def test_decorated_ask_checks_marked_attachment_with_host_provenance(transport, saved_dependency, monkeypatch, shadowed):
    client, repo, _, responses = transport
    working = repo.parent / "host-checkout"
    working.mkdir()
    for source in saved_dependency.sources:
        (working / source.ref).write_bytes((repo / source.ref).read_bytes())
    if shadowed:
        (working / "policy").mkdir()
        (working / "policy/__init__.py").touch()
    calls = []
    provenance = SAVED_ANSWER_PROVENANCE + " Checked by host."

    class Classic(Client):
        def ask(self, question, namespace):
            return super().ask(question, namespace)

    class Annotated(Classic):
        @wraps(Classic.ask)
        def ask(self, question, namespace, *, complete_recall=False):
            calls.append(complete_recall)
            result = Client.ask(self, question, namespace, complete_recall=complete_recall)
            return {**result, "provenance": provenance}

    task = TaskMCP(Workflow(Annotated(client.home), "team", working, read_only=True), saved_dependency.question)
    hit = json.loads(asyncio.run(recall_block(task, monkeypatch)).text)
    assert calls == [True] and len(responses) == 1
    assert responses[0]["evidence"][-1]["ref"] == "policy.py"
    assert hit["id"] == saved_dependency.id and hit["provenance"] == provenance
    assert [s["ref"] for s in hit["evidence"]] == ["caller.py", "peer.py"] + ([] if shadowed else ["policy.py"])
    assert "suggested_read" not in hit and "recall_attachment" not in hit


@pytest.mark.parametrize("handles_scope", [True, False], ids=["accepts-policy", "cannot-enforce-policy"])
def test_ask_fallback_keeps_required_source_policy(transport, saved_dependency, monkeypatch, handles_scope):
    client, repo, _, responses = transport
    calls = []
    def allowed(ref):
        return ref != "policy.py"

    class Scoped(Client):
        def ask(self, question, namespace=None, *, repo, path_allowed):
            calls.append((repo, path_allowed))
            return super().ask(question, namespace, repo=repo, path_allowed=path_allowed)

    class Narrow(Client):
        def ask(self, question, namespace=None):
            calls.append((None, None))
            return super().ask(question, namespace)

    host = (Scoped if handles_scope else Narrow)(client.home)
    task = TaskMCP(Workflow(host, "team", repo, read_only=True), saved_dependency.question,
                   read_path_allowed=allowed)
    hit = json.loads(asyncio.run(recall_block(task, monkeypatch)).text)
    assert not hit["hit"] and "content" not in hit and "evidence" not in hit
    assert calls == ([(repo, allowed)] if handles_scope else [])
    assert len(responses) == int(handles_scope)


def test_preference_aware_ask_is_never_retried_after_dispatch(transport, saved_dependency, monkeypatch):
    client, repo, _, responses = transport
    flags = []

    class Raising(Client):
        def ask(self, question, namespace=None, *, complete_recall=False):
            flags.append(complete_recall)
            super().ask(question, namespace, complete_recall=complete_recall)
            raise TypeError("host failed after the HTTP request")

    task = TaskMCP(Workflow(Raising(client.home), "team", repo, read_only=True), saved_dependency.question)
    hit = json.loads(asyncio.run(recall_block(task, monkeypatch)).text)
    assert not hit["hit"] and "content" not in hit
    assert flags == [True] and len(responses) == 1


@pytest.mark.parametrize("read_only,saved_dependency", [(True, 0), (True, 513), (False, 0)],
                         indirect=["saved_dependency"])
def test_only_explicit_transport_forwards_recall_preference(transport, saved_dependency, monkeypatch, read_only):
    import httpx

    from colony.recall import RECALL_BOUNDS_PREFERENCE, RECALL_PREFERENCE

    client, repo, _, _ = transport
    calls = []
    post = httpx.post
    def record(url, **kwargs):
        if url.endswith("/ask"):
            calls.append((kwargs["json"].copy(), kwargs["headers"].get("Prefer")))
        return post(url, **kwargs)
    monkeypatch.setattr(httpx, "post", record)

    class LoggingClient(Client):
        def request(self, route, payload):
            return super().request(route, payload.copy())

    class PreferenceClient(Client):
        def request(self, route, payload, *, prefer=None):
            if route == "/ask":
                assert prefer == expected
            return super().request(route, payload, prefer=prefer)

    expected = RECALL_PREFERENCE if read_only else RECALL_BOUNDS_PREFERENCE
    def recall(host):
        task = TaskMCP(Workflow(host, "team", repo, read_only=read_only), saved_dependency.question)
        return asyncio.run(recall_block(task, monkeypatch)).text

    native = recall(client)
    assert json.loads(native)["id"] == saved_dependency.id
    if read_only and (repo / "policy.py").stat().st_size <= 512:
        assert json.loads(native)["evidence"][-1]["ref"] == "policy.py"
        assert "suggested_read" not in json.loads(native)
    elif read_only:
        assert json.loads(native)["suggested_read"] == {"path": "policy.py"}
    ordinary = json.loads(recall(LoggingClient(client.home)))
    assert ordinary["id"] == saved_dependency.id and ordinary["content"] == saved_dependency.content
    if read_only:
        assert ordinary["suggested_read"] == {"path": "policy.py"}
        assert [s["ref"] for s in ordinary["evidence"]] == ["caller.py", "peer.py"]
    assert recall(PreferenceClient(client.home)) == native
    payload = {"question": saved_dependency.question, "namespace": "team"}
    assert calls == [(payload, expected), (payload, None), (payload, expected)]


def test_two_argument_hook_owns_response_and_failure(transport, saved_dependency, monkeypatch):
    client, repo, _, responses = transport
    ordinary = client.ask(saved_dependency.question, "team")
    calls = []
    def host(route, payload):
        calls.append(route)
        return ordinary

    monkeypatch.setattr(client, "request", host)
    task = TaskMCP(Workflow(client, "team", repo, read_only=True), saved_dependency.question)
    wire = json.loads(asyncio.run(recall_block(task, monkeypatch)).text)
    assert wire["id"] == saved_dependency.id and calls == ["/ask"] and len(responses) == 1

    def broken(route, payload):
        calls.append(route)
        raise TypeError("failure inside the host transport")

    monkeypatch.setattr(client, "request", broken)
    with pytest.raises(TypeError, match="inside the host"):
        client.ask(saved_dependency.question, "team", complete_recall=True)
    assert calls == ["/ask", "/ask"] and len(responses) == 1


@pytest.mark.parametrize("kind", ["legacy", "variadic", "decorated", "decorated-variadic", "explicit"])
def test_forwarded_preference_is_local_to_its_request(transport, saved_dependency, monkeypatch, kind):
    import httpx

    from colony.recall import RECALL_PREFERENCE

    client, _, _, _ = transport
    post = httpx.post
    preferences = []
    def record(url, **kwargs):
        preferences.append(kwargs["headers"].get("Prefer"))
        return post(url, **kwargs)
    monkeypatch.setattr(httpx, "post", record)
    nested = Client(client.home)
    saved_payload = []

    def dispatch(host, route, payload, prefer=None):
        if saved_payload:
            return Client.request(host, route, payload)
        saved_payload.append(payload)
        nested.request(route, payload)
        Client.request(host, route, dict(payload))
        host.ask(payload["question"], payload["namespace"])
        Client.request(host, route, payload.copy(), prefer=prefer)
        Client.request(host, route, dict(payload))
        raise TypeError("after forwarding")

    class Legacy(Client):
        def request(self, route, payload):
            return dispatch(self, route, payload)

    class Variadic(Legacy):
        def request(self, *args, **kwargs):
            return super().request(*args, **kwargs)

    class Decorated(Legacy):
        @wraps(Client.request)
        def request(self, route, payload):
            return super().request(route, payload)

    class DecoratedVariadic(Legacy):
        @wraps(Client.request)
        def request(self, *args, **kwargs):
            return super().request(*args, **kwargs)

    class Explicit(Client):
        request = dispatch

    hosts = {"legacy": Legacy, "variadic": Variadic, "decorated": Decorated,
             "decorated-variadic": DecoratedVariadic, "explicit": Explicit}
    host = hosts[kind](client.home)
    with pytest.raises(TypeError, match="after forwarding"):
        host.ask(saved_dependency.question, "team", complete_recall=True)
    payload, = saved_payload
    Client.request(host, "/ask", payload)
    assert preferences == [None, None, None, RECALL_PREFERENCE if kind == "explicit" else None, None, None]


@pytest.mark.parametrize("read_only", [True, False], ids=["read-only", "writable"])
@pytest.mark.parametrize("first_length,second,expected_end,legacy", [
    (2399, "LIMIT = 7", 1, False), (2398, "LIMIT = 7", 2, False), (2399, "", 2, False),
    (2399, "LIMIT = 7", 1, True),
], ids=["ends-at-newline", "enters-next-line", "verified-empty-next-line", "legacy-server"])
def test_real_recall_citation_ends_at_displayed_source(
    transport, monkeypatch, first_length, second, expected_end, legacy, read_only,
):
    import httpx

    client, repo, _, responses = transport
    question = "Recall the saved finding about limits."
    first = "#" * first_length
    (repo / "settings.py").write_bytes(f"{first}\n{second}\n".encode())
    trail = Trail(id="b" * 32, namespace="team", question=question, content="The saved rule.",
                  sources=[snapshot(repo, "settings.py")])
    assert client.push(trail)["stored"]
    if legacy:
        post = httpx.post

        def ignore_preference(url, **kwargs):
            kwargs["headers"] = {k: v for k, v in kwargs["headers"].items() if k != "Prefer"}
            return post(url, **kwargs)

        monkeypatch.setattr(httpx, "post", ignore_preference)
    task = TaskMCP(Workflow(client, "team", repo, read_only=read_only), question)

    block = asyncio.run(recall_block(task, monkeypatch))
    result = json.loads(block.text)
    assert result["id"] == trail.id and len(responses) == 1
    span, = result["evidence"]
    assert span["line"] == 1 and span["end_line"] == expected_end
    assert span["text"] == (first + "\n" + second)[:2400]
    assert "trailing_blank_line" not in span and block.text.count(first) == 1


@pytest.fixture
def matched_git_context(transport, monkeypatch):
    """Supply matching Git metadata while the renderer verifies real local file contents."""
    _, fixture_repo, _, _ = transport
    context = git_context.GitContext(repository_id="project", state="git", branch="fixture",
                                     commit="a" * 40, dirty=False, detached=False)

    def capture(repo, repository_id):
        assert repo == fixture_repo and repository_id == context.repository_id
        return context

    monkeypatch.setattr(git_context, "capture", capture)
    monkeypatch.setattr("colony.store.capture_git_context", capture)
    monkeypatch.setattr("colony.git_client.capture", capture)


@pytest.mark.usefixtures("matched_git_context")
@pytest.mark.parametrize("first,second,width,end", [
    ("x" * 2399, "NEXT", 2400, 2),
    ("x" * 2398, "NEXT", 2400, 3),
    ("x" * 2399, "", 2400, 3),
    ("first", "second", 12, 3),
], ids=["clipped-separator", "clipped-next-line", "verified-blank", "multiline"])
@pytest.mark.parametrize("legacy_ask", [False, True], ids=["native", "legacy-host"])
def test_matched_git_recall_bounds_use_one_local_slice(transport, monkeypatch, first, second, width, end, legacy_ask):
    client, repo, store, responses = transport
    local = "header\n" + first + "\n" + second + "\n"
    trail = publish(client, repo, git=True, file_texts=[local], content="The saved rule.")
    source, = trail.sources
    question = "Recall the saved finding about configured values."
    hint = {"ref": source.ref, "line": 2, "text": "?" * width, "end_line": 999,
            "trailing_blank_line": True}
    page = repo / source.ref
    reads = []
    read_bytes = Path.read_bytes

    def observe(path):
        if path == page:
            reads.append(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", observe)
    class GitHost(Client):
        def ask(self, question, namespace, *, repo, repository_id):
            return super().ask(question, namespace, repo=repo, repository_id=repository_id)

    task = TaskMCP(Workflow(GitHost(client.home) if legacy_ask else client, "team", repo,
                            repository_id="project", read_only=True), question)
    with monkeypatch.context() as responses_patch:
        serve_citations(store, responses_patch, match_kind="answer", evidence=[hint])
        ordinary = client.ask(question, "team", repo=repo, repository_id="project")
        assert "end_line" not in ordinary["evidence"][0] and reads
        original_reads = reads.copy()
        reads.clear()
        block = asyncio.run(recall_block(task, responses_patch))
    result = json.loads(block.text)
    assert len(responses) == 2 and reads == original_reads
    assert result["id"] == trail.id and result["content"] == trail.content
    assert result["sources"][0]["content_hash"] == source.content_hash
    assert result["provenance"] == ordinary["provenance"] and result["git"]["compatibility"] == "matched"
    expected = (first + "\n" + second)[:width]
    span = {"ref": source.ref, "line": 2, "text": expected, "complete_file": False}
    if not legacy_ask:
        span["end_line"] = end
    assert result["evidence"] == [span]
    assert "current_repository_reads" not in result and block.text.count('"end_line"') == int(not legacy_ask)
    if end == 2:
        page.write_text("changed", encoding="utf-8")
        stale = client.ask(question, "team", repo=repo, repository_id="project", recall_bounds=True)
        assert "content" not in stale and "evidence" not in stale


def test_populated_adaptive_recall_keeps_its_budget_receipt(transport, saved_dependency, monkeypatch):
    from colony.context_budget import count_response

    client, repo, _, responses = transport
    budget = ContextBudget(max_tokens=4096, encoding="utf8_bytes")
    task = TaskMCP(Workflow(client, "team", repo, read_only=True), saved_dependency.question, context_budget=budget)
    block = asyncio.run(recall_block(task, monkeypatch))
    hit = json.loads(block.text)
    assert len(responses) == 1 and hit["id"] == saved_dependency.id
    assert hit["context_budget"]["used"] == count_response(hit, budget) <= budget.max_tokens


def test_writable_recall_preserves_stale_fallback(transport, monkeypatch):
    client, repo, _, responses = transport
    question = "Recall the saved finding about limits."
    path = repo / "settings.py"
    path.write_bytes(b"LIMIT = 7")
    trail = Trail(id="c" * 32, namespace="team", question=question, content="The saved rule.",
                  sources=[snapshot(repo, path.name)])
    assert client.push(trail)["stored"]
    path.write_bytes(b"LIMIT = 3")
    task = TaskMCP(Workflow(client, "team", repo), question)
    block = asyncio.run(recall_block(task, monkeypatch))
    result = json.loads(block.text)
    raw, = responses
    assert raw["status"] == result["content_withheld"] == "stale"
    assert result["id"] == trail.id and "content" not in result


@pytest.mark.parametrize(("provenance", "text"), [
    ("Caller-supplied provenance with additional restrictions.", "TIMEOUT = 30"),
    (SAVED_ANSWER_PROVENANCE, None),
    (SAVED_ANSWER_PROVENANCE, " \t"),
], ids=["custom-provenance", "no-excerpts", "blank-partial-excerpt"])
def test_task_recall_preserves_other_answer_provenance(transport, monkeypatch, provenance, text):
    client, repo, store, responses = transport
    trail = publish(client, repo, file_texts=["TIMEOUT = 30\n"])
    spans = [] if text is None else [{"ref": trail.sources[0].ref, "line": 1, "text": text}]
    serve_citations(store, monkeypatch, match_kind="answer", content=trail.content, evidence=spans,
                    provenance=provenance, recommendation="Check deployment scope", memory_warning="Disputed")
    renderer = Mock(wraps=_render_unbudgeted_lookup)
    monkeypatch.setattr("colony.task_mcp._render_unbudgeted_lookup", renderer)
    task = TaskMCP(Workflow(client, "team", repo), "Recall the saved finding about the configured values.")

    block = asyncio.run(recall_block(task, monkeypatch))
    raw, = responses
    renderer.assert_called_once()
    assert renderer.call_args.kwargs["recall_first"] is True
    assert raw["hit"] and raw["provenance"] == provenance
    assert json.loads(block.text) == raw


@pytest.mark.parametrize("fields,valid", [
    ({}, True),
    ({"evidence": None, "current_repository_reads": None}, True),
    ({"evidence": [], "current_repository_reads": []}, True),
    ({"evidence": {}, "current_repository_reads": []}, False),
    ({"evidence": [], "current_repository_reads": {}}, False),
    ({"evidence": False}, False),
    ({"current_repository_reads": ""}, False),
], ids=["omitted", "null", "empty-lists", "evidence-object", "reads-object", "boolean", "string"])
def test_task_answer_validates_empty_citation_fields(transport, monkeypatch, fields, valid):
    client, repo, store, responses = transport
    trail = publish(client, repo, file_texts=["TIMEOUT = 30"], content="Stored finding")
    serve_citations(store, monkeypatch, match_kind="answer", content=trail.content, **fields)
    task = TaskMCP(Workflow(client, "team", repo), trail.question)
    block, = asyncio.run(task.call_tool("research", {}))
    raw, = responses
    assert all(raw[key] == value for key, value in fields.items())
    expected = raw.copy()
    expected.pop("current_repository_reads", None)
    if not valid:
        expected = {"hit": False, "reason": "lookup_unavailable", "continue_research": True}
    assert json.loads(block.text) == expected


@pytest.mark.parametrize("git", [False, True], ids=["remote", "git"])
@pytest.mark.parametrize("with_fact", [False, True], ids=["only-whitespace", "with-fact"])
def test_task_rejects_only_whitespace_partial_evidence(transport, monkeypatch, git, with_fact):
    client, repo, store, responses = transport
    fact, whitespace = "RETRIES = 5", " \t\u2003"
    trail = publish(client, repo, git=git, file_texts=[fact + "\n" + whitespace + "\n"])
    source = trail.sources[0]
    blank = {"ref": source.ref, "line": 2, "text": whitespace, "complete_file": False}
    explicit = {**blank, "line": 1, "text": fact}
    spans = [blank, explicit] if with_fact else [blank]
    serve_citations(store, monkeypatch, evidence=[blank],
                    current_repository_reads=[_wire_read(s, source) for s in spans])
    workflow = Workflow(client, "team", repo, repository_id="project" if git else None)
    blocks = asyncio.run(TaskMCP(workflow, trail.question).call_tool("research", {}))
    assert len(responses) == len(blocks) == 1
    result = json.loads(blocks[0].text)
    if with_fact:
        assert result["hit"] and result["evidence"] == spans
        assert blocks[0].text.count(fact) == 1
        assert "current_repository_reads" not in result and "content" not in result
    else:
        assert result == {"hit": False, "reason": "lookup_unavailable", "continue_research": True}


@pytest.mark.parametrize("text", ["", " \t"], ids=["empty-file", "whitespace-file"])
def test_task_accepts_complete_blank_file(transport, monkeypatch, text):
    client, repo, store, responses = transport
    trail = publish(client, repo, file_texts=[text, "RETRIES = 5"])
    source = trail.sources[0]
    complete = {"ref": source.ref, "line": 1, "text": text, "complete_file": True}
    serve_citations(store, monkeypatch, current_repository_reads=[_wire_read(complete, source)])
    task = TaskMCP(Workflow(client, "team", repo), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    result = json.loads(blocks[0].text)
    assert len(responses) == len(blocks) == 1 and result["hit"] and result["evidence"] == [complete]
    assert "current_repository_reads" not in result and "content" not in result


@pytest.mark.parametrize("marker_in_reads", [False, True], ids=["legacy-marker", "alternate-marker"])
@pytest.mark.parametrize(("local", "width", "complete"), [
    (" \t", 2, True),
    ("", 0, True),
    (" \t\n\u2003\n", 4, True),
    (" \t", 1, False),
    (" \t\nFACT", 2, False),
    (" " * 2400 + "X", 2400, False),
], ids=["whole-blank", "empty-file", "normalized-lines", "short-blank", "hidden-fact", "width-limit"])
@pytest.mark.usefixtures("matched_git_context")
def test_focused_git_blank_marker_coverage(transport, monkeypatch, marker_in_reads, local, width, complete):
    client, repo, store, responses = transport
    trail = publish(client, repo, git=True, file_texts=[local, "PEER = 12"])
    source = trail.sources[0]
    # The remote hint supplies only a width. One format also marks it as a whole file.
    marker = {"ref": source.ref, "line": 1, "text": "?" * width, "complete_file": True}
    partial = {**marker, "complete_file": False}
    legacy, alternate = (partial, marker) if marker_in_reads else (marker, partial)
    serve_citations(store, monkeypatch, evidence=[legacy], current_repository_reads=[_wire_read(alternate, source)],
                    evidence_scope="cited_files")
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    assert len(blocks) == len(responses) == 1
    result = json.loads(blocks[0].text)
    if complete:
        assert result["hit"] and result["git"]["compatibility"] == "matched"
        assert result["evidence"] == [{**marker, "text": "\n".join(local.splitlines())}]
        assert result["complete_files"] == [source.ref] and result["evidence_scope"] == "partial"
        assert "content" not in result and "current_repository_reads" not in result
    else:
        assert result == {"hit": False, "reason": "lookup_unavailable", "continue_research": True}


@pytest.mark.usefixtures("matched_git_context")
def test_focused_git_complete_blank_leaves_room_for_facts(transport, monkeypatch):
    client, repo, store, responses = transport
    texts = [" \t", "   ", "RETRIES = 5"]
    trail = publish(client, repo, git=True, file_texts=texts)
    markers = [{"ref": source.ref, "line": 1, "text": text, "complete_file": True}
               for source, text in zip(trail.sources, texts, strict=True)]
    serve_citations(store, monkeypatch, evidence=markers)
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    assert len(blocks) == len(responses) == 1 and blocks[0].text.count(texts[2]) == 1
    result = json.loads(blocks[0].text)
    assert result["evidence"] == [markers[0], {**markers[2], "complete_file": False}]
    assert result["complete_files"] == [trail.sources[0].ref]
    assert "content" not in result and "current_repository_reads" not in result


@pytest.mark.parametrize("data", [b" ", b"\xff"], ids=["abbreviated-to-zero", "undecodable"])
@pytest.mark.usefixtures("matched_git_context")
def test_focused_git_empty_marker_requires_a_verified_empty_file(transport, monkeypatch, data):
    client, repo, store, responses = transport
    (repo / "source.bin").write_bytes(data)
    source = snapshot(repo, "source.bin")
    trail = publish(client, repo, git=True, file_texts=["PEER = 12"])
    marker = {"ref": source.ref, "line": 1, "text": "", "complete_file": True}
    serve_citations(store, monkeypatch, sources=[source.model_dump()],
                    current_repository_reads=[_wire_read(marker, source)])
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    result = json.loads(blocks[0].text)
    assert len(blocks) == len(responses) == 1
    assert not result["hit"] and result["reason"] == "git_local_evidence_not_verified"
    assert "evidence" not in result and "content" not in result


@pytest.mark.parametrize("legacy_complete", [False, True], ids=["complete-in-reads", "complete-in-evidence"])
@pytest.mark.parametrize(
    ("metadata", "cite_peer", "kind"),
    [
        ({"complete_files": [], "evidence_scope": "partial"}, False, "evidence"),
        ({"complete_files": [], "evidence_scope": "cited_files"}, True, "evidence"),
        ({"evidence_scope": "partial"}, False, "answer"),
        ({"complete_files": []}, False, "evidence"),
        ({}, False, "evidence"),
    ],
    ids=["full", "omitted-peer", "scope-only", "list-only", "no-coverage-fields"],
)
def test_remote_task_reconciles_merged_coverage(
    transport, monkeypatch, legacy_complete, metadata, cite_peer, kind
):
    client, repo, store, responses = transport
    fact = "CACHE_WORKERS = 17"
    trail = publish(client, repo, file_texts=[fact, "PEER = 2"] if cite_peer else [fact])
    source = trail.sources[0]
    span = {"ref": source.ref, "line": 1, "text": fact, "complete_file": legacy_complete}
    read = _wire_read({**span, "complete_file": not legacy_complete}, source)
    serve_citations(
        store, monkeypatch, match_kind=kind, evidence=[span], current_repository_reads=[read],
        content="Authored finding." if kind == "answer" else fact, **metadata,
    )
    task = TaskMCP(Workflow(client, "team", repo), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    assert len(responses) == len(blocks) == 1 and blocks[0].text.count(fact) == 1
    result = json.loads(blocks[0].text)
    assert result["evidence"] == [{**span, "complete_file": True}]
    assert "current_repository_reads" not in result
    assert result.get("content") == ("Authored finding." if kind == "answer" else None)
    assert ("complete_files" in result) == ("complete_files" in metadata)
    assert ("evidence_scope" in result) == ("evidence_scope" in metadata)
    if "complete_files" in metadata:
        assert result["complete_files"] == [source.ref]
    if "evidence_scope" in metadata:
        assert result["evidence_scope"] == ("partial" if cite_peer else "cited_files")


@pytest.mark.usefixtures("matched_git_context")
@pytest.mark.parametrize("shape", ["mixed", "reads-only", "wrong-hash"])
def test_git_client_rebuilds_alternate_citations(transport, monkeypatch, shape):
    client, repo, store, responses = transport
    trail = publish(client, repo, count=2, git=True)
    local = [
        {
            "ref": s.ref,
            "line": 2,
            "text": (repo / s.ref).read_text(encoding="utf-8").splitlines()[1],
            "complete_file": False,
        }
        for s in trail.sources
    ]
    reads = [
        {
            "path": s.ref,
            "sha256": s.content_hash,
            "start_line": 2,
            "content": "?" * len(span["text"]),
        }
        for s, span in zip(trail.sources, local, strict=True)
    ]
    # Duplicate hints must not crowd the second file out of the verifier's eight-hint window.
    if shape == "reads-only":
        repeats = [{**reads[0], "content": c * len(local[0]["text"])} for c in "abcdefgh"]
        fields = {"current_repository_reads": [*repeats, reads[1]]}
    else:
        fields = {
            "evidence": [{**local[0], "text": reads[0]["content"]}] * 8,
            "current_repository_reads": reads,
        }
    if shape == "wrong-hash":
        reads[1]["sha256"] = "0" * 64
    serve_citations(store, monkeypatch, **fields)
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    result = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert len(responses) == 1
    if shape == "wrong-hash":
        assert not result["hit"] and result["reason"] == "git_local_evidence_not_verified"
        assert "content" not in result and "evidence" not in result
    else:
        assert result["hit"] and result["git"]["compatibility"] == "matched"
        assert result["evidence"] == local
        assert "current_repository_reads" not in result and "content" not in result
        assert reads[0]["content"] not in json.dumps(result)


@pytest.mark.parametrize(
    "alternate",
    [{}, {"current_repository_reads": None}, {"current_repository_reads": []}],
    ids=["omitted", "null", "empty"],
)
@pytest.mark.usefixtures("matched_git_context")
def test_git_deduplicates_legacy_hints_before_the_limit(transport, monkeypatch, alternate):
    client, repo, store, responses = transport
    trail = publish(client, repo, count=2, git=True)
    spans = [
        {
            "ref": s.ref,
            "line": 2,
            "text": (repo / s.ref).read_text(encoding="utf-8").splitlines()[1],
            "complete_file": False,
        }
        for s in trail.sources
    ]
    serve_citations(store, monkeypatch, evidence=[spans[0]] * 8 + [spans[1]], **alternate)
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    result = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert len(responses) == 1 and result["hit"]
    assert result["evidence"] == spans
    assert "evidence_scope" not in result


@pytest.mark.parametrize(
    ("count", "whole_files", "advertised", "delivered", "scope"),
    [
        (3, False, "cited_files", 2, "partial"),
        (2, False, "cited_files", 2, "partial"),
        (3, True, "partial", 3, "cited_files"),
        (5, True, "cited_files", 4, "partial"),
    ],
    ids=["omitted-file", "all-files-excerpted", "all-files-complete", "whole-file-limit"],
)
@pytest.mark.usefixtures("matched_git_context")
def test_git_scope_reflects_locally_delivered_files(
    transport, monkeypatch, count, whole_files, advertised, delivered, scope
):
    client, repo, store, responses = transport
    trail = publish(client, repo, count=count, git=True)
    reads = [
        {
            "path": s.ref,
            "sha256": s.content_hash,
            "start_line": 1,
            "complete_file": True,
            "content": (repo / s.ref).read_text(encoding="utf-8").rstrip("\n"),
        }
        for s in trail.sources
    ]
    serve_citations(store, monkeypatch, current_repository_reads=reads, evidence_scope=advertised)
    if whole_files:
        result = client.ask(
            trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
        )
    else:
        task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
        result = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert len(responses) == 1 and result["hit"]
    refs = [s.ref for s in trail.sources]
    assert [s["ref"] for s in result["sources"]] == refs
    assert [s["ref"] for s in result["evidence"]] == refs[:delivered]
    assert result["complete_files"] == (refs[:delivered] if whole_files else [])
    assert result["evidence_scope"] == scope


@pytest.mark.parametrize(
    "legacy_complete", [True, False], ids=["complete-in-evidence", "complete-in-reads"]
)
@pytest.mark.parametrize(
    ("peer_size", "tail_size", "same_bytes", "fits"),
    [
        (10, 20, False, True),
        (10, 20, True, True),
        (10, 16_000, False, False),
        (15_000, 10_000, False, False),
    ],
    ids=["first-line", "same-bytes", "per-file-limit", "remaining-budget"],
)
@pytest.mark.usefixtures("matched_git_context")
def test_git_prefers_verified_whole_file(
    transport, monkeypatch, legacy_complete, peer_size, tail_size, same_bytes, fits
):
    client, repo, store, responses = transport
    first_line = "VALUE = 1"
    peer_text = "#" * peer_size
    full_text = first_line + "\n" + "#" * tail_size
    excerpt = full_text if same_bytes else first_line
    trail = publish(client, repo, git=True, file_texts=[peer_text, full_text])
    peer, target = trail.sources
    # Only the hint lengths come from the server. Every delivered byte must be local.
    peer_span = {"ref": peer.ref, "line": 1, "text": peer_text, "complete_file": True}
    legacy = {
        "ref": target.ref,
        "line": 1,
        "complete_file": legacy_complete,
        "text": "?" * len(full_text if legacy_complete else excerpt),
    }
    alternate = {
        "path": target.ref,
        "sha256": target.content_hash,
        "start_line": 1,
        "complete_file": not legacy_complete,
        "content": "?" * len(excerpt if legacy_complete else full_text),
    }
    serve_citations(
        store,
        monkeypatch,
        evidence=[peer_span, legacy],
        current_repository_reads=[alternate],
        evidence_scope="cited_files",
    )
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )

    assert len(responses) == 1 and result["hit"] and result["git"]["compatibility"] == "matched"
    assert result["evidence"] == [
        peer_span,
        {
            "ref": target.ref,
            "line": 1,
            "text": full_text if fits else excerpt,
            "complete_file": fits,
        },
    ]
    assert result["complete_files"] == ([peer.ref, target.ref] if fits else [peer.ref])
    assert result["evidence_scope"] == ("cited_files" if fits else "partial")
    assert "current_repository_reads" not in result


@pytest.mark.parametrize("ordering", ["complete-in-evidence", "complete-in-reads", "both-legacy"])
@pytest.mark.parametrize("excerpt_line", [1, 2])
@pytest.mark.usefixtures("matched_git_context")
def test_git_over_budget_complete_hint_preserves_explicit_excerpt(
    transport, monkeypatch, ordering, excerpt_line
):
    client, repo, store, responses = transport
    peer_text = "#" * 15_000
    lines = ["VALUE = 42", "RETRY_LIMIT = 5", "#" * 10_000]
    trail = publish(client, repo, git=True, file_texts=[peer_text, "\n".join(lines)])
    peer, target = trail.sources
    peer_span = {"ref": peer.ref, "line": 1, "text": peer_text, "complete_file": True}
    full = {"ref": target.ref, "line": 1, "text": "V", "complete_file": True}
    excerpt = {
        "ref": target.ref,
        "line": excerpt_line,
        "text": lines[excerpt_line - 1],
        "complete_file": False,
    }
    excerpt_hint = {**excerpt, "text": "?" * len(excerpt["text"])}
    if ordering == "both-legacy":
        fields = {"evidence": [peer_span, full, excerpt_hint]}
    else:
        legacy, read = (
            (full, excerpt_hint) if ordering == "complete-in-evidence" else (excerpt_hint, full)
        )
        fields = {
            "evidence": [peer_span, legacy],
            "current_repository_reads": [
                {
                    "path": target.ref,
                    "sha256": target.content_hash,
                    "start_line": read["line"],
                    "content": read["text"],
                    "complete_file": read["complete_file"],
                }
            ],
        }
    serve_citations(store, monkeypatch, evidence_scope="cited_files", **fields)
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )

    assert len(responses) == 1 and result["hit"] and result["git"]["compatibility"] == "matched"
    target_spans = [excerpt]
    if excerpt_line != 1:
        prefix = {**full, "complete_file": False}
        target_spans.insert(1 if ordering == "complete-in-reads" else 0, prefix)
    assert result["evidence"] == [peer_span, *target_spans]
    assert result["complete_files"] == [peer.ref] and result["evidence_scope"] == "partial"
    assert "current_repository_reads" not in result


@pytest.mark.parametrize(
    ("legacy_order", "read_order", "fill_window"),
    [
        *[
            pytest.param(order, (), False, id="-".join(order))
            for order in permutations(("whole", "first", "second"))
        ],
        pytest.param(("whole",), ("second", "first"), False, id="whole-in-evidence"),
        pytest.param(("second", "first"), ("whole",), False, id="whole-in-reads"),
        pytest.param(("whole", "second"), ("first",), True, id="explicit-after-window-fills"),
    ],
)
@pytest.mark.usefixtures("matched_git_context")
def test_git_preserves_both_excerpts_when_whole_hint_matches_one(
    transport, monkeypatch, legacy_order, read_order, fill_window
):
    client, repo, store, responses = transport
    peer_text = "#" * 15_000
    lines = ["VALUE = 42", "RETRY_LIMIT = 5", "#" * 10_000]
    trail = publish(client, repo, git=True, file_texts=[peer_text, "\n".join(lines)])
    peer, target = trail.sources
    peer_span = {"ref": peer.ref, "line": 1, "text": peer_text, "complete_file": True}
    first = {"ref": target.ref, "line": 1, "text": lines[0], "complete_file": False}
    second = {**first, "line": 2, "text": lines[1]}
    spans = {"first": first, "second": second, "whole": {**first, "complete_file": True}}
    fields = {"evidence": [peer_span, *(spans[name] for name in legacy_order)]}
    if fill_window:
        fields["evidence"].extend({**first, "line": line} for line in range(10, 18))
    if read_order:
        fields["current_repository_reads"] = [
            _wire_read(spans[name], target) for name in read_order
        ]
    serve_citations(store, monkeypatch, evidence_scope="cited_files", **fields)
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )

    assert len(responses) == 1 and result["hit"] and result["git"]["compatibility"] == "matched"
    expected = [spans[name] for name in (*legacy_order, *read_order) if name != "whole"]
    assert result["evidence"] == [peer_span, *expected]
    assert result["complete_files"] == [peer.ref] and result["evidence_scope"] == "partial"


@pytest.mark.parametrize("mixed", [False, True], ids=["legacy", "mixed-fields"])
@pytest.mark.parametrize(
    ("line", "width", "advance"),
    [(1, 0, False), (2, 2401, False), (3, 1, False), (1, 1, False), (2, 2400, True)],
    ids=["empty-hint", "oversized", "locally-empty", "newline-only", "usable-at-limit"],
)
@pytest.mark.usefixtures("matched_git_context")
def test_only_a_usable_excerpt_can_advance_a_whole_file(
    transport, monkeypatch, mixed, line, width, advance
):
    client, repo, store, responses = transport
    target_text, peer_text = "\n" + "A" * 15_998 + "\n", "B" * 16_000
    trail = publish(client, repo, git=True, file_texts=[target_text + "\n", peer_text])
    target, peer = trail.sources
    whole = {"ref": target.ref, "line": 1, "text": target_text, "complete_file": True}
    peer_span = {**whole, "ref": peer.ref, "text": peer_text}
    # The wire supplies the width. Only the local slice can qualify the excerpt.
    early = {**whole, "line": line, "text": "?" * width, "complete_file": False}
    serve_citations(
        store, monkeypatch, evidence=[early] if mixed else [early, peer_span, whole],
        current_repository_reads=[_wire_read(peer_span, peer), _wire_read(whole, target)] if mixed else [],
        evidence_scope="cited_files",
    )
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )
    winner = whole if advance else peer_span
    assert len(responses) == 1 and result["git"]["compatibility"] == "matched"
    assert [s for s in result["evidence"] if s["complete_file"]] == [winner]
    assert result["complete_files"] == [winner["ref"]] and result["evidence_scope"] == "partial"
    assert "current_repository_reads" not in result


@pytest.mark.parametrize("marker_first", [False, True], ids=["blank-first", "marker-first"])
@pytest.mark.parametrize("blank", ["", "  "], ids=["empty-local-slice", "spaces"])
@pytest.mark.usefixtures("matched_git_context")
def test_whole_file_blank_excerpt_yields_to_prefix(transport, monkeypatch, marker_first, blank):
    client, repo, store, responses = transport
    fact = "RETRIES = 5"
    trail = publish(client, repo, git=True, file_texts=["\n".join([fact, "#" * 16_100, blank, ""])])
    source = trail.sources[0]
    marker = {"ref": source.ref, "line": 1, "text": "?" * len(fact), "complete_file": True}
    explicit = {**marker, "line": 3, "text": "?" * max(len(blank), 1), "complete_file": False}
    first, last = (marker, explicit) if marker_first else (explicit, marker)
    serve_citations(
        store, monkeypatch, evidence=[first], current_repository_reads=[_wire_read(last, source)],
        evidence_scope="cited_files",
    )
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )
    expected = [{**marker, "text": fact, "complete_file": False}, {**explicit, "text": blank}]
    assert len(responses) == 1 and result["evidence"] == (expected if marker_first else expected[::-1])
    assert result["complete_files"] == [] and result["evidence_scope"] == "partial"
    assert "current_repository_reads" not in result


@pytest.mark.parametrize("whole_files", [False, True], ids=["focused", "whole-file"])
@pytest.mark.usefixtures("matched_git_context")
def test_blank_marker_prefix_preserves_later_usable_width(transport, monkeypatch, whole_files):
    client, repo, store, responses = transport
    fact = "  RETRIES = 5"
    trail = publish(client, repo, git=True, file_texts=[fact + "\n" + "#" * 16_100])
    source = trail.sources[0]
    first = {"ref": source.ref, "line": 1, "text": "?", "complete_file": True}
    later = _wire_read({**first, "text": "?" * len(fact)}, source)
    serve_citations(store, monkeypatch, evidence=[first], current_repository_reads=[later, later])
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=whole_files
    )
    assert len(responses) == 1 and result["evidence"] == [{**first, "text": fact, "complete_file": False}]
    assert result["complete_files"] == [] and "current_repository_reads" not in result


@pytest.mark.parametrize("blank", ["", "  "], ids=["empty-local-slice", "spaces"])
@pytest.mark.usefixtures("matched_git_context")
def test_focused_blank_excerpts_leave_room_for_usable_evidence(transport, monkeypatch, blank):
    client, repo, store, responses = transport
    fact = "RETRIES = 5"
    trail = publish(client, repo, git=True, file_texts=[fact, f"B\n{blank}\n", f"C\n{blank}\n"])
    target, b, c = trail.sources
    marker = {"ref": target.ref, "line": 1, "text": fact, "complete_file": True}
    blanks = [
        {**marker, "ref": s.ref, "line": 2, "text": "?" * max(len(blank), 1), "complete_file": False}
        for s in (b, c)
    ]
    serve_citations(
        store, monkeypatch, evidence=[marker],
        current_repository_reads=[_wire_read(h, s) for h, s in zip(blanks, (b, c), strict=True)],
    )
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    assert len(responses) == len(blocks) == 1
    result = json.loads(blocks[0].text)
    assert result["hit"] and result["evidence"] == [
        {**blanks[0], "text": blank}, {**marker, "complete_file": False},
    ]
    assert blocks[0].text.count(fact) == 1
    assert "current_repository_reads" not in result and "content" not in result


@pytest.mark.parametrize("marker_in_reads", [False, True], ids=["marker-first", "excerpt-first"])
@pytest.mark.usefixtures("matched_git_context")
def test_focused_git_research_prefers_explicit_excerpt(transport, monkeypatch, marker_in_reads):
    client, repo, store, responses = transport
    fact, peer_fact = "VALUE = 42", "WORKERS = 12"
    trail = publish(client, repo, git=True, file_texts=[fact + "\nFOCUSED_LOOKUP_TAIL", peer_fact])
    target, peer = trail.sources
    explicit = {"ref": target.ref, "line": 1, "text": "?" * len(fact), "complete_file": False}
    marker = {**explicit, "text": "?", "complete_file": True}
    peer_span = {**explicit, "ref": peer.ref, "text": peer_fact}
    legacy, alternate = (explicit, marker) if marker_in_reads else (marker, explicit)
    serve_citations(
        store, monkeypatch, evidence=[legacy, peer_span],
        current_repository_reads=[_wire_read(alternate, target)], evidence_scope="cited_files",
    )
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    assert len(blocks) == len(responses) == 1
    result = json.loads(blocks[0].text)
    assert result["evidence"] == [{**explicit, "text": fact}, peer_span]
    assert result["git"]["compatibility"] == "matched" and result["complete_files"] == []
    assert result["evidence_scope"] == "partial"
    assert "current_repository_reads" not in result and "content" not in result
    assert blocks[0].text.count(fact) == blocks[0].text.count(peer_fact) == 1
    assert "FOCUSED_LOOKUP_TAIL" not in blocks[0].text


@pytest.mark.parametrize(
    "include_peer", [True, False], ids=["prefer-second-citation", "retain-disjoint-prefix"]
)
@pytest.mark.usefixtures("matched_git_context")
def test_focused_git_research_keeps_disjoint_prefix_when_space_remains(
    transport, monkeypatch, include_peer
):
    client, repo, store, responses = transport
    first_line, fact, peer_fact = "VALUE = 42", "RETRY_LIMIT = 5", "WORKERS = 12"
    files = [first_line + "\n" + fact]
    if include_peer:
        files.append(peer_fact)
    trail = publish(client, repo, git=True, file_texts=files)
    target = trail.sources[0]
    marker = {"ref": target.ref, "line": 1, "text": first_line, "complete_file": True}
    explicit = {"ref": target.ref, "line": 2, "text": fact, "complete_file": False}
    later = []
    expected_second = {**marker, "complete_file": False}
    if include_peer:
        peer = trail.sources[1]
        expected_second = {**explicit, "ref": peer.ref, "line": 1, "text": peer_fact}
        later.append(_wire_read(expected_second, peer))
    serve_citations(store, monkeypatch, evidence=[marker, explicit], current_repository_reads=later)
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    result = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert len(responses) == 1 and result["git"]["compatibility"] == "matched"
    assert result["evidence"] == [explicit, expected_second]
    assert "content" not in result and "current_repository_reads" not in result


@pytest.mark.parametrize(
    ("layout", "target_fits", "explicit"),
    [
        ("legacy", True, False), ("mixed", True, False), ("reads", True, False),
        ("mixed", False, True), ("reads", False, False),
    ],
)
@pytest.mark.usefixtures("matched_git_context")
def test_git_groups_whole_markers_with_different_lengths(
    transport, monkeypatch, layout, target_fits, explicit
):
    client, repo, store, responses = transport
    first_line, fact, peer_text = "VALUE = 42", "RETRY_LIMIT = 5", "WORKERS = 12"
    target_text = first_line + "\n" + fact + ("" if target_fits else "\n" + "#" * 16_000)
    trail = publish(client, repo, git=True, file_texts=[target_text, peer_text])
    target, peer = trail.sources
    markers = [
        {"ref": target.ref, "line": 1, "text": "?" * n, "complete_file": True}
        for n in (2500, 8, 7, 6, 5, 4, 3, 2, 1)
    ]
    excerpt = {"ref": target.ref, "line": 2, "text": fact, "complete_file": False}
    peer_span = {"ref": peer.ref, "line": 1, "text": peer_text, "complete_file": True}
    spans = [*markers, *([excerpt] if explicit else []), peer_span]
    split = {"legacy": len(spans), "mixed": 4, "reads": 0}[layout]
    sources = {s.ref: s for s in trail.sources}
    serve_citations(
        store, monkeypatch, evidence=spans[:split],
        current_repository_reads=[_wire_read(s, sources[s["ref"]]) for s in spans[split:]],
        evidence_scope="cited_files",
    )
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )
    if target_fits:
        expected = [{**markers[0], "text": target_text}]
    else:
        expected = [{**excerpt, "line": 1, "text": first_line[:8]}]
        if explicit:
            expected.append(excerpt)
    assert len(responses) == 1 and result["git"]["compatibility"] == "matched"
    assert result["evidence"] == [*expected, peer_span]
    assert result["complete_files"] == ([target.ref, peer.ref] if target_fits else [peer.ref])
    assert result["evidence_scope"] == ("cited_files" if target_fits else "partial")
    assert "current_repository_reads" not in result


@pytest.mark.parametrize("mixed", [False, True], ids=["legacy", "mixed-fields"])
@pytest.mark.parametrize(
    ("order", "expected"),
    [
        pytest.param(("whole", "workers", "timeout", "prefix"), ("workers", "timeout"), id="defer-prefix"),
        pytest.param(("retry", "whole", "workers", "alpha"), ("retry", "workers"), id="keep-peer-rank"),
        pytest.param(("whole", "workers", "timeout", "alpha"), ("workers", "timeout"), id="late-explicit"),
        pytest.param(("whole", "workers", "prefix"), ("workers", "prefix"), id="spare-prefix"),
        pytest.param(("retry", "whole", "alpha"), ("retry", "alpha"), id="spare-explicit"),
    ],
)
@pytest.mark.usefixtures("matched_git_context")
def test_focused_git_research_respects_cross_file_priority(
    transport, monkeypatch, order, expected, mixed
):
    client, repo, store, responses = transport
    alpha, retry, workers, timeout = "ALPHA = 1", "RETRIES = 5", "WORKERS = 12", "TIMEOUT = 30"
    full_text = "\n".join([alpha, retry, "#" * 2500])
    trail = publish(client, repo, git=True, file_texts=[full_text, workers, timeout])
    a, b, c = trail.sources
    first = {"ref": a.ref, "line": 1, "text": alpha, "complete_file": False}
    spans = {
        "alpha": first, "retry": {**first, "line": 2, "text": retry},
        "workers": {**first, "ref": b.ref, "text": workers},
        "timeout": {**first, "ref": c.ref, "text": timeout},
        "whole": {**first, "text": full_text, "complete_file": True},
        "prefix": {**first, "text": "A", "complete_file": True},
    }
    hints = [spans[name] for name in order]
    split = 2 if mixed else len(hints)
    sources = {s.ref: s for s in trail.sources}
    serve_citations(
        store, monkeypatch, evidence=hints[:split], evidence_scope="cited_files",
        current_repository_reads=[_wire_read(h, sources[h["ref"]]) for h in hints[split:]],
    )
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    assert len(responses) == len(blocks) == 1
    result = json.loads(blocks[0].text)
    assert result["git"]["compatibility"] == "matched" and result["hit"]
    assert result["evidence"] == [{**spans[name], "complete_file": False} for name in expected]
    assert result["evidence_scope"] == "partial" and result["complete_files"] == []
    assert "content" not in result and "current_repository_reads" not in result
    for name in expected:
        if name != "prefix":
            assert blocks[0].text.count(spans[name]["text"]) == 1


@pytest.mark.parametrize("valid_binding", [True, False], ids=["one-slot", "reject-late-hash"])
@pytest.mark.usefixtures("matched_git_context")
def test_focused_git_research_uses_one_reserved_marker_slot(transport, monkeypatch, valid_binding):
    client, repo, store, responses = transport
    lines = ["ALPHA = 1", "RETRIES = 5", "TIMEOUT = 30"]
    trail = publish(client, repo, git=True, file_texts=["\n".join(lines), "WORKERS = 12"])
    target, peer = trail.sources
    marker = {"ref": target.ref, "line": 1, "text": "A", "complete_file": True}
    # Fill all eight slots. Only the target's marker can supply a late excerpt.
    unavailable = [
        {"ref": peer.ref, "line": line, "text": "?", "complete_file": False} for line in range(2, 9)
    ]
    late = [
        {**marker, "line": line, "text": lines[line - 1], "complete_file": False} for line in (2, 3)
    ]
    reads = [_wire_read(span, target) for span in late]
    if not valid_binding:
        reads[-1]["sha256"] = "0" * 64
    serve_citations(store, monkeypatch, evidence=[marker, *unavailable], current_repository_reads=reads)
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    result = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert len(responses) == 1
    if valid_binding:
        assert result["hit"] and result["evidence"] == late[:1]
        assert result["complete_files"] == [] and "content" not in result
    else:
        assert not result["hit"] and result["reason"] == "git_local_evidence_not_verified"
        assert "evidence" not in result


@pytest.mark.parametrize("whole", [False, True], ids=["focused", "whole-files"])
@pytest.mark.parametrize("mixed", [False, True], ids=["legacy", "mixed-fields"])
@pytest.mark.parametrize("repeat_line", [1, 9], ids=["marker-line", "borrowed-line"])
@pytest.mark.usefixtures("matched_git_context")
def test_duplicate_blanks_preserve_fact_in_reserved_slot(
    transport, monkeypatch, whole, mixed, repeat_line
):
    client, repo, store, responses = transport
    fact = "RETRIES = 5"
    lines = [" " * 8] * 9 + [fact, "SECOND FACT", "#" * 16_100]
    trail = publish(client, repo, git=True, file_texts=["\n".join(lines)])
    source = trail.sources[0]
    marker = {"ref": source.ref, "line": 1, "text": " ", "complete_file": True}
    blank = {**marker, "complete_file": False}
    # Fill the eight verification slots. Late citations for this file share its marker slot.
    admitted = [marker] + [{**blank, "line": n} for n in range(2, 9)]
    repeats = [{**blank, "line": repeat_line, "text": " " * width} for width in range(1, 9)]
    late = [{**blank, "line": n, "text": lines[n - 1]} for n in (10, 11)]
    serve_citations(
        store, monkeypatch, evidence=admitted + repeats + ([] if mixed else late),
        current_repository_reads=[_wire_read(s, source) for s in late] if mixed else [],
    )
    if whole:
        result = client.ask(
            trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
        )
    else:
        task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
        blocks = asyncio.run(task.call_tool("research", {}))
        assert len(blocks) == 1 and blocks[0].text.count(fact) == 1
        result = json.loads(blocks[0].text)
        assert "content" not in result
    assert len(responses) == 1 and result["hit"] and result["git"]["compatibility"] == "matched"
    assert [s for s in result["evidence"] if s["text"].strip()] == late[:1]
    assert len(result["evidence"]) <= (4 if whole else 2)
    assert result["complete_files"] == [] and "current_repository_reads" not in result


@pytest.mark.usefixtures("matched_git_context")
def test_duplicate_blank_widths_share_an_ordinary_verification_slot(transport, monkeypatch):
    client, repo, store, responses = transport
    fact = "RETRIES = 5"
    trail = publish(client, repo, git=True, file_texts=[" " * 8 + "\n" + fact])
    source = trail.sources[0]
    explicit = {"ref": source.ref, "line": 2, "text": fact, "complete_file": False}
    blanks = [{**explicit, "line": 1, "text": " " * width} for width in range(1, 9)]
    serve_citations(
        store, monkeypatch, evidence=blanks, current_repository_reads=[_wire_read(explicit, source)]
    )
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    result = json.loads(blocks[0].text)
    assert len(responses) == len(blocks) == 1 and result["evidence"] == [blanks[0], explicit]
    assert blocks[0].text.count(fact) == 1
    assert "content" not in result and "current_repository_reads" not in result


@pytest.mark.parametrize("blank_lines", [7, 8], ids=["fact-at-eighth-line", "fact-at-ninth-line"])
@pytest.mark.usefixtures("matched_git_context")
def test_marker_alternatives_count_distinct_late_lines(transport, monkeypatch, blank_lines):
    client, repo, store, responses = transport
    fact, peer_fact = "RETRIES = 5", "WORKERS = 2"
    trail = publish(client, repo, git=True, file_texts=[
        "\n".join(["  "] * 9 + [fact]), "\n".join([peer_fact] + [" "] * 6),
    ])
    target, peer = trail.sources
    marker = {"ref": target.ref, "line": 1, "text": " ", "complete_file": True}
    blank = {**marker, "complete_file": False}
    peer_hints = [
        {**blank, "ref": peer.ref, "line": n, "text": peer_fact if n == 1 else " "}
        for n in range(1, 8)
    ]
    # Every late line has two widths but either width would consume the same read.
    late = [
        {**blank, "line": n, "text": " " * width}
        for n in range(2, 2 + blank_lines) for width in (1, 2)
    ]
    late.append({**blank, "line": 10, "text": fact})
    serve_citations(
        store, monkeypatch, evidence=[marker, *peer_hints],
        current_repository_reads=[_wire_read(s, target) for s in late],
    )
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    blocks = asyncio.run(task.call_tool("research", {}))
    result = json.loads(blocks[0].text)
    assert len(responses) == len(blocks) == 1 and result["hit"]
    usable = [s["text"] for s in result["evidence"] if s["text"].strip()]
    assert usable == ([fact, peer_fact] if blank_lines == 7 else [peer_fact])


@pytest.mark.parametrize("widths", [(1, 10), (10, 1)], ids=["short-first", "matching-first"])
@pytest.mark.usefixtures("matched_git_context")
def test_whole_marker_width_does_not_change_admission_at_limit(transport, monkeypatch, widths):
    client, repo, store, responses = transport
    lines = ["VALUE = 42", *"ABCDEF"]
    target_text, peer_text = "\n".join(lines), "WORKERS = 12"
    trail = publish(client, repo, git=True, file_texts=[target_text, peer_text])
    target, peer = trail.sources
    whole = {"ref": target.ref, "line": 1, "text": target_text, "complete_file": True}
    peer_span = {**whole, "ref": peer.ref, "text": peer_text}
    markers = [{**whole, "text": "?" * width} for width in widths]
    explicit = [
        {**whole, "line": line, "text": text, "complete_file": False}
        for line, text in enumerate(lines, 1)
    ]
    serve_citations(
        store, monkeypatch, evidence=[*markers, *explicit],
        current_repository_reads=[_wire_read(peer_span, peer)], evidence_scope="partial",
    )
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )
    assert len(responses) == 1 and result["evidence"] == [whole, peer_span]
    assert result["complete_files"] == [target.ref, peer.ref] and result["evidence_scope"] == "cited_files"


@pytest.mark.parametrize("mixed", [False, True], ids=["legacy", "mixed-fields"])
@pytest.mark.parametrize(
    ("spare", "early", "invalid_excerpt"),
    [(0, False, False), (1, False, False), (0, True, False), (0, True, True)],
    ids=["exact-budget", "room-for-prefix", "early-prefix", "unusable-late-excerpt"],
)
@pytest.mark.usefixtures("matched_git_context")
def test_whole_file_prefix_spends_budget_at_its_own_position(
    transport, monkeypatch, mixed, spare, early, invalid_excerpt
):
    client, repo, store, responses = transport
    files = ["A" * 16_100, "B" * 16_000, "C" * (8_000 - spare)]
    trail = publish(client, repo, git=True, file_texts=files)
    whole = [
        {"ref": source.ref, "line": 1, "text": text, "complete_file": True}
        for source, text in zip(trail.sources, files, strict=True)
    ]
    prefix = {**whole[0], "text": "?"}
    hints = [whole[0], prefix, *whole[1:]] if early else [*whole, prefix]
    if invalid_excerpt:
        hints.append({**prefix, "line": 2, "complete_file": False})
    split = 1 if mixed else len(hints)
    sources = {s.ref: s for s in trail.sources}
    serve_citations(
        store, monkeypatch, evidence=hints[:split],
        current_repository_reads=[_wire_read(h, sources[h["ref"]]) for h in hints[split:]],
        evidence_scope="cited_files",
    )
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )
    local_prefix = {**prefix, "text": "A", "complete_file": False}
    expected = [local_prefix, whole[1]] if early else whole[1:] + ([local_prefix] if spare else [])
    assert len(responses) == 1 and result["evidence"] == expected
    assert result["complete_files"] == [s["ref"] for s in expected if s["complete_file"]]
    assert result["evidence_scope"] == "partial" and "current_repository_reads" not in result


@pytest.mark.parametrize("layout", ["legacy", "marker-first", "excerpt-first"])
@pytest.mark.parametrize("remaining,line_length,width,last_length,keep", [
    (300, 100, 100, 2000, True), (699, 100, 100, 2000, True),
    (700, 100, 100, 2000, True), (800, 100, 100, 2000, True),
    (800, 100, 100, 800, False), (300, 100, 102, 2000, False),
    (300, 301, 301, 2000, False), (300, 100, 101, 2000, True), (100, 100, 101, 2000, False),
], ids=["disjoint", "below-selected", "equal-selected", "above-selected",
        "explicit-still-fits", "overlaps-line-two", "over-budget", "ends-at-newline", "newline-over-budget"])
@pytest.mark.usefixtures("matched_git_context")
def test_whole_file_disjoint_prefix_after_explicit_excerpt(
    transport, monkeypatch, layout, remaining, line_length, width, last_length, keep,
):
    from colony import git_client

    client, repo, store, responses = transport
    prefix, fact, last = "a" * line_length, "b" * 700, "c" * last_length
    files = ["B" * 16000, "C" * (7300 - remaining), "\n".join([prefix, fact, last, "x" * 14000])]
    trail = publish(client, repo, git=True, file_texts=files)
    b, c, target = trail.sources
    peers = [dict(ref=s.ref, line=1, text=t, complete_file=True) for s, t in zip((b, c), files[:2], strict=True)]
    marker = dict(ref=target.ref, line=1, text="?" * width, complete_file=True)
    excerpts = [dict(ref=target.ref, line=line, text=text, complete_file=False)
                for line, text in [(2, fact), (3, last)]]
    legacy, reads = [marker, *excerpts], []
    if layout == "marker-first":
        legacy, reads = [marker], excerpts
    elif layout == "excerpt-first":
        legacy, reads = excerpts, [marker]
    serve_citations(store, monkeypatch, evidence=[*peers, *legacy],
                    current_repository_reads=[_wire_read(s, target) for s in reads],
                    evidence_scope="cited_files")
    loads = Mock(wraps=git_client._source_lines)
    monkeypatch.setattr(git_client, "_source_lines", loads)
    result = client.ask(trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True)
    expected = [*peers, excerpts[0]]
    if last_length <= remaining:
        expected.append(excerpts[1])
    if keep:
        fallback = dict(ref=target.ref, line=1, text=files[2][:width], complete_file=False)
        expected.insert(len(expected) if layout == "excerpt-first" else len(peers), fallback)
    assert result["evidence"] == expected
    assert result["complete_files"] == [b.ref, c.ref] and result["evidence_scope"] == "partial"
    assert [call.args[1].ref for call in loads.call_args_list] == [b.ref, c.ref, target.ref]
    assert len(responses) == 1 and "current_repository_reads" not in result


@pytest.mark.parametrize("overlap", [False, True], ids=["ends-at-newline", "enters-occupied-line"])
@pytest.mark.usefixtures("matched_git_context")
def test_newline_at_explicit_excerpt_end_controls_last_git_slot(transport, monkeypatch, overlap):
    client, repo, store, responses = transport
    files = ["A", "B", "prefix\nFACT\nMORE\n" + "#" * 16_000]
    trail = publish(client, repo, git=True, file_texts=files)
    a, b, target = trail.sources
    peers = [dict(ref=s.ref, line=1, text=t, complete_file=True)
             for s, t in zip((a, b), files[:2], strict=True)]
    occupied = dict(ref=target.ref, line=3, text="MORE", complete_file=False)
    marker = dict(ref=target.ref, line=1, text="??????", complete_file=True)
    explicit = {**occupied, "line": 2, "text": "FACT\nM" if overlap else "FACT\n"}
    serve_citations(store, monkeypatch, evidence=[*peers, occupied, marker],
                    current_repository_reads=[_wire_read(explicit, target)])
    result = client.ask(trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True)
    fallback = {**marker, "text": "prefix", "complete_file": False}
    assert len(responses) == 1 and result["evidence"] == [*peers, occupied, fallback if overlap else explicit]


@pytest.mark.parametrize("remaining", [1, 2], ids=["only-short-prefix-fits", "first-prefix-fits"])
@pytest.mark.usefixtures("matched_git_context")
def test_whole_file_prefix_remains_available_when_later_excerpt_no_longer_fits(
    transport, monkeypatch, remaining
):
    client, repo, store, responses = transport
    fact = "RETRIES = 5"
    files = ["AA\n" + fact + "\n" + "#" * 16_000, "B" * 16_000, "C" * (8_000 - remaining)]
    trail = publish(client, repo, git=True, file_texts=files)
    target, b, c = trail.sources
    marker = {"ref": target.ref, "line": 1, "text": "??", "complete_file": True}
    peers = [{**marker, "ref": s.ref, "text": t} for s, t in zip((b, c), files[1:], strict=True)]
    explicit = {**marker, "line": 2, "text": fact, "complete_file": False}
    serve_citations(
        store, monkeypatch, evidence=[marker, *peers],
        current_repository_reads=[_wire_read({**marker, "text": "?"}, target), _wire_read(explicit, target)],
        evidence_scope="cited_files",
    )
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )
    fallback = {**marker, "text": "A" * remaining, "complete_file": False}
    assert len(responses) == 1
    assert result["evidence"] == ([fallback, *peers] if remaining == 2 else [*peers, fallback])
    assert result["complete_files"] == [b.ref, c.ref]
    assert result["evidence_scope"] == "partial" and "current_repository_reads" not in result


@pytest.mark.parametrize("mixed", [False, True], ids=["legacy", "mixed-fields"])
@pytest.mark.parametrize(
    "order", ["excerpt-first", "competitor-first", "shorter-excerpt-still-fits"],
)
@pytest.mark.usefixtures("matched_git_context")
def test_whole_file_retries_prefix_before_lower_ranked_reads(transport, monkeypatch, mixed, order):
    client, repo, store, responses = transport
    fact = "RETRIES = 5"
    files = ["AA\n" + fact + "\nK\n" + "#" * 16_000, "B" * 16_000, "C" * 7_998, "D"]
    trail = publish(client, repo, git=True, file_texts=files)
    target, b, c, d = trail.sources
    marker = {"ref": target.ref, "line": 1, "text": "??", "complete_file": True}
    peers = [{**marker, "ref": s.ref, "text": t} for s, t in zip((b, c), files[1:3], strict=True)]
    explicit = {**marker, "line": 2, "text": fact, "complete_file": False}
    competitor = {**explicit, "ref": d.ref, "line": 1, "text": "D"}
    tail = [competitor, explicit] if order == "competitor-first" else [explicit, competitor]
    expected = [{**marker, "text": "AA", "complete_file": False}, *peers]
    if order == "shorter-excerpt-still-fits":
        short = {**explicit, "line": 3, "text": "K"}
        tail.append(short)
        expected = [*peers, competitor, short]
    sources = {s.ref: s for s in trail.sources}
    serve_citations(
        store, monkeypatch, evidence=[marker, *peers, *([] if mixed else tail)],
        current_repository_reads=[_wire_read(s, sources[s["ref"]]) for s in tail] if mixed else [],
        evidence_scope="cited_files",
    )
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )
    assert len(responses) == 1 and result["evidence"] == expected
    assert result["complete_files"] == [b.ref, c.ref] and result["evidence_scope"] == "partial"
    assert "current_repository_reads" not in result


@pytest.mark.parametrize("mixed", [False, True], ids=["legacy", "mixed-fields"])
@pytest.mark.parametrize("peer_count", [2, 3], ids=["spare-slot", "four-read-limit"])
@pytest.mark.usefixtures("matched_git_context")
def test_whole_file_marker_keeps_global_excerpt_order(transport, monkeypatch, mixed, peer_count):
    client, repo, store, responses = transport
    alpha, retry = "ALPHA = 1", "RETRIES = 5"
    peer_texts = ["WORKERS = 12", "TIMEOUT = 30", "BATCH = 4"][:peer_count]
    files = ["\n".join([alpha, retry, "#" * 16_000]), *peer_texts]
    trail = publish(client, repo, git=True, file_texts=files)
    target, *peers = trail.sources
    first = {"ref": target.ref, "line": 1, "text": alpha, "complete_file": False}
    second = {**first, "line": 2, "text": retry}
    marker = {**first, "text": "?", "complete_file": True}
    peer_spans = [
        {**first, "ref": s.ref, "text": text} for s, text in zip(peers, peer_texts, strict=True)
    ]
    legacy = [second, marker, *peer_spans]
    serve_citations(
        store, monkeypatch, evidence=legacy if mixed else [*legacy, first],
        current_repository_reads=[_wire_read(first, target)] if mixed else [],
        evidence_scope="cited_files",
    )
    result = client.ask(
        trail.question, "team", repo=repo, repository_id="project", include_evidence_files=True
    )
    assert len(responses) == 1 and result["evidence"] == [second, *peer_spans, first][:4]
    assert result["complete_files"] == [] and result["evidence_scope"] == "partial"
    assert "current_repository_reads" not in result


@pytest.mark.parametrize("policy", ["allow-both", "deny-second", "unbound-read"])
def test_client_checks_paths_with_null_legacy_evidence(transport, monkeypatch, policy):
    client, repo, store, responses = transport
    trail = publish(client, repo, count=2)
    reads = [
        {
            "path": s.ref,
            "sha256": s.content_hash,
            "start_line": 2,
            "content": (repo / s.ref).read_text(encoding="utf-8").splitlines()[1],
        }
        for s in trail.sources
    ]
    allowed = {s.ref for s in trail.sources}
    if policy == "deny-second":
        allowed.remove(reads[1]["path"])
    elif policy == "unbound-read":
        reads[1]["path"] = "uncited.py"
    serve_citations(store, monkeypatch, evidence=None, current_repository_reads=reads)
    task = TaskMCP(
        Workflow(client, "team", repo), trail.question, read_path_allowed=allowed.__contains__
    )
    result = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert len(responses) == 1
    if policy == "allow-both":
        assert result["hit"]
        assert result["evidence"] == [
            {"ref": r["path"], "line": 2, "text": r["content"]} for r in reads
        ]
        assert "current_repository_reads" not in result and "content" not in result
    else:
        assert result == {"hit": False, "reason": "lookup_unavailable"}


def test_git_mismatch_retains_verified_local_excerpts(transport, monkeypatch):
    client, repo, _, _ = transport
    trail = publish(client, repo, git=True, content="Interpretation from the original branch")
    fixture_git(repo, "switch", "-c", "other")
    original = client.ask(trail.question, "team", repo=repo, repository_id="project")
    assert original["match_kind"] == "evidence" and original["content"]
    request = client.request

    def with_server_read(route, payload):
        response = request(route, payload)
        if route == "/ask":
            source = response["sources"][0]
            response["current_repository_reads"] = [
                {
                    "path": source["ref"],
                    "sha256": source["content_hash"],
                    "start_line": 1,
                    "content": "SERVER TEXT OUTSIDE THE CALLER READ",
                }
            ]
        return response

    monkeypatch.setattr(client, "request", with_server_read)
    server = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    result = json.loads(asyncio.run(server.call_tool("research", {}))[0].text)
    assert result["git"] == original["git"] and result["git"]["compatibility"] != "matched"
    assert result["provenance"] == original["provenance"]
    assert result["sources"] == original["sources"]
    assert result["evidence"] == original["evidence"] and result["evidence"]
    assert "content" not in result and "current_repository_reads" not in result
    assert "SERVER TEXT OUTSIDE THE CALLER READ" not in json.dumps(result)


def test_stdio_evidence_answer_and_stale_lookup(running_team):
    _, homes, repo, _ = running_team
    client = Client(homes["a"])
    guide = repo / "guide.md"
    guide.write_text(
        "# Worker\n\nThe local processing worker is a background service that executes queued jobs.\n"
    )
    source = snapshot(repo, "guide.md")
    question = "What is the local processing worker?"
    earlier = Trail(
        id="a" * 32,
        namespace="team",
        question="Audit retention period",
        content="Keep audit records for fourteen days.",
        sources=[source],
    )
    assert client.push(earlier)["stored"]

    async def research(session):
        reply = await session.call_tool("research", {})
        assert not reply.isError and reply.structuredContent is None
        assert len(reply.content) == 1 and reply.content[0].type == "text"
        assert "\n" not in reply.content[0].text and '"hit":true' in reply.content[0].text
        assert "publish" not in {tool.name for tool in (await session.list_tools()).tools}
        return json.loads(reply.content[0].text)

    async def exercise():
        params = StdioServerParameters(
            command=sys.executable,
            env=dict(os.environ),
            args=[
                "-m",
                "colony.task_mcp",
                "--home",
                str(homes["b"]),
                "--repo",
                str(repo),
                "--ns",
                "team",
                "--question",
                question,
            ],
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            raw = client.ask(question, "team")
            assert raw["match_kind"] == "evidence" and raw["evidence"][0]["text"] in raw["content"]
            evidence = await research(session)
            assert evidence["status"] == "validated" and evidence["match_kind"] == "evidence"
            assert "content" not in evidence and evidence["sources"] == raw["sources"]
            assert evidence["evidence"] == raw["evidence"]
            assert evidence["provenance"] == raw["provenance"]

            finding = Trail(
                id="b" * 32,
                namespace="team",
                question=question,
                content="The worker processes queued jobs in the background.",
                sources=[source],
            )
            assert client.push(finding)["stored"]
            answer = await research(session)
            assert answer["match_kind"] == "answer" and answer["content"] == finding.content
            assert answer["status"] == "validated" and answer["evidence"]
            assert "Cite current excerpts directly." in answer["provenance"]
            assert client.ask(question, "team")["provenance"] == SAVED_ANSWER_PROVENANCE

            guide.write_text("# Worker\n\nRemoved.\n")
            stale = await research(session)
            assert stale["match_kind"] == "answer"
            assert stale["status"] == stale["content_withheld"] == "stale"
            assert stale["id"] == finding.id and "content" not in stale
            assert stale["provenance"] == SAVED_ANSWER_PROVENANCE
            assert client.ask(question, "team")["content"] == finding.content

    asyncio.run(asyncio.wait_for(exercise(), timeout=30))


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("wire", ["legacy", "alternate", "mixed"])
@pytest.mark.parametrize("body,line,other,whole,valid", [
    ("one\ntwo", 1, "one\ntwo", True, True), ("one\ntwo", 1, "two", True, False),
    ("one\ntwo", 2, "tw", False, True), ("one\ntwo", 2, "three", False, False),
    ("one\r\ntwo", 1, "one\ntwo", True, True),
    ("", 1, "", True, True), ("", 2, "", False, False), ("x\n", 2, "", False, True),
])
def test_full_source_consistency_at_task_boundary(identity, monkeypatch, reverse, wire, body, line, other, whole, valid):
    digest = "a" * 64
    items = [(1, body, True), (line, other, whole)]
    raw = {"hit": True, "status": "validated", "match_kind": "evidence", "complete_files": ["f"],
           "evidence_scope": "cited_files", "sources": [{"ref": "f", "content_hash": digest}]}
    for index, (start, text, complete) in enumerate(items[::-1] if reverse else items):
        if wire == "alternate" or (wire == "mixed" and index):
            raw.setdefault("current_repository_reads", []).append(
                {"path": "f", "sha256": digest, "start_line": start, "content": text, "complete_file": complete})
        else:
            raw.setdefault("evidence", []).append({"ref": "f", "line": start, "text": text, "complete_file": complete})
    result = task_lookup(identity, monkeypatch, raw)
    assert result["hit"] is valid
    if valid:
        assert result["complete_files"] == ["f"] and result["evidence_scope"] == "cited_files"
    else:
        assert result["reason"] == "lookup_unavailable"


@pytest.mark.parametrize("status", ["stale", "unverified"])
@pytest.mark.parametrize("field", [{}, {"evidence": []}, {"evidence": None}, {"evidence": False}])
def test_unusable_evidence_only_is_recoverable(identity, monkeypatch, status, field):
    raw = {"hit": True, "status": status, "match_kind": "evidence", "content": "old", **field}
    assert task_lookup(identity, monkeypatch, raw) == {"hit": False, "reason": "lookup_unavailable", "continue_research": True}


@pytest.mark.parametrize("tail,valid", [("inert", True), ("early-null", False), ("alternate-null", False), ("conflict", False)])
@pytest.mark.usefixtures("matched_git_context")
def test_git_hint_tail_contract(transport, monkeypatch, tail, valid):
    client, repo, store, responses = transport
    trail = publish(client, repo, count=1, git=True)
    ref = trail.sources[0].ref
    span = {"ref": ref, "line": 2, "text": "abc"}
    evidence = [span] * 8
    reads = []
    if tail == "inert":
        evidence.append(None)
    elif tail == "early-null":
        evidence[7] = None
    elif tail == "alternate-null":
        reads.append(None)
    else:
        evidence.append({**span, "sha256": "0" * 64})
    serve_citations(store, monkeypatch, evidence=evidence, current_repository_reads=reads)
    task = TaskMCP(Workflow(client, "team", repo, repository_id="project"), trail.question)
    result = json.loads(asyncio.run(task.call_tool("research", {}))[0].text)
    assert result["hit"] is valid and len(responses) == 1
    if valid:
        assert result["evidence"][0]["text"] == (repo / ref).read_text().splitlines()[1][:3]
    else:
        assert result["reason"] == "git_local_evidence_not_verified"


@pytest.mark.parametrize("widths", [8, 32, 64])
def test_same_line_width_work_tracks_local_usability(widths):
    from colony.git_client import _UnbudgetedHints

    raw = [{"ref": "f", "line": 1, "text": "x" * i} for i in range(1, widths + 1)]
    local = "  " + "x" * widths
    hints = _UnbudgetedHints(raw, None, [{"ref": "f", "content_hash": "a" * 64}])
    candidates = hints.candidates("f", False, (None, {1: local}, len(local)))
    assert len(hints.slots) == 1
    assert [hint.length for hint in candidates] == [1, 3]


@pytest.mark.parametrize("residual", [80, 200, 300])
@pytest.mark.parametrize("widths", [(500, 250, 175, 80), (1, 2, 80, 175, 250, 500)])
def test_local_width_frontier_matches_wire_order_at_residual_budget(monkeypatch, residual, widths):
    from colony import git_client

    bodies = {"one": "a" * 15500, "two": "b" * (8500 - residual), "f": "   " + "c" * 600}
    raw = [{"ref": ref, "line": 1, "text": text, "complete_file": True}
           for ref, text in bodies.items() if ref != "f"]
    raw.extend({"ref": "f", "line": 1, "text": "?" * width} for width in widths)
    calls = []
    def lines(repo, ref, **kwargs):
        calls.append(ref)
        return [bodies[ref]]
    monkeypatch.setattr(git_client, "_source_lines", lines)
    hints = git_client._UnbudgetedHints(raw, [], [{"ref": ref, "content_hash": "a" * 64} for ref in bodies])
    actual = git_client._unbudgeted_reads(None, {ref: ref for ref in bodies}, hints, {}, True, False)
    expected_width = next(w for w in widths if w <= residual and bodies["f"][:w].strip())
    assert [span["text"] for span in actual] == [bodies["one"], bodies["two"], bodies["f"][:expected_width]]
    assert calls == ["one", "two", "f"]
