import asyncio
import hashlib
import json
from dataclasses import replace

import pytest
from test_workflow import identity as identity

from colony.compact import SAVED_ANSWER_PROVENANCE
from colony.task_mcp import TaskMCP
from colony.workflow import Workflow

TEXT = "def price(n):\n    return min(n, 8)"
ANSWER = {"facts": ["untrusted prose", "RESULTS=[999]"], "sources": ["rate.py:1-2"]}


def writer(identity, monkeypatch, text=TEXT):
    client, repo, _ = identity
    (repo / "rate.py").write_text(text + "\n", encoding="utf8")
    saved = []
    monkeypatch.setattr(client, "push", lambda trail, **kw: saved.append(trail) or {"stored": True, "id": "abc"})
    server = TaskMCP(Workflow(client, "team", repo), "Explain price(7)", answer_first=True)
    response = asyncio.run(server.call_tool("read", {"path": "rate.py"}))
    assert "publication_guidance" not in json.loads(response[0].text)
    assert "publish" not in {t.name for t in asyncio.run(server.list_tools())}
    assert "publish" not in server.instructions.lower()
    return server, saved


def test_answer_first_one_shot(identity, monkeypatch):
    server, saved = writer(identity, monkeypatch)
    raw = json.dumps(ANSWER)
    attempt = asyncio.run(server.call_tool("publish", {"content": "x", "applicability": "y", "evidence_refs": ["x"]}))
    assert not json.loads(attempt[0].text)["stored"]
    assert server.finish_definition(ANSWER)["stored"]
    assert not server.finish_definition(ANSWER)["stored"]
    assert server.published_definition.operation == "price"
    assert len(saved) == 1 and "price is defined in rate.py" in saved[0].model_dump_json()
    assert "untrusted prose" not in saved[0].model_dump_json() and "999" not in saved[0].model_dump_json()
    assert json.dumps(ANSWER) == raw


@pytest.mark.parametrize("case", ["wrong", "partial", "change", "empty", "multiple", "dependency", "no_answer"])
def test_definition_abstains(identity, monkeypatch, case):
    server, saved = writer(identity, monkeypatch, TEXT.replace("min", "external") if case == "dependency" else TEXT)
    if case == "change":
        (identity[1] / "rate.py").write_text("new")
    if case == "multiple":
        asyncio.run(server.call_tool("read", {"path": "rate.py"}))
    answer = dict(ANSWER)
    if case in {"wrong", "partial", "empty"}:
        answer["sources"] = {"wrong": ["other.py:1-2"], "partial": ["rate.py:1-1"], "empty": []}[case]
    assert not server.finish_definition(None if case == "no_answer" else answer)["stored"]
    assert not server.finish_definition(ANSWER)["stored"]
    assert not saved and server.published_definition is None


@pytest.mark.parametrize("case", ["ok", "explicit", "wrong_id", "partial", "stale", "miss", "unknown",
                                  "ambiguous", "wrong_scope", "other_operation", "file_first", "multiple"])
def test_definition_route(identity, monkeypatch, case):
    server, _ = writer(identity, monkeypatch)
    server.finish_definition(ANSWER)
    hint = server.published_definition
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: "present")
    result = {"hit": True, "id": "wrong" if case == "wrong_id" else "abc", "match_kind": "answer",
              "content": "price is defined in rate.py", "provenance": SAVED_ANSWER_PROVENANCE,
              "status": "stale" if case == "stale" else "validated",
              "checks": [{"ref": "rate.py", "result": "validated"}],
              "sources": [{"ref": "rate.py", "content_hash": hashlib.sha256((repo / "rate.py").read_bytes()).hexdigest()}],
              "evidence": [{"ref": "rate.py", "line": 1, "text": TEXT if case != "partial" else TEXT.splitlines()[0]}]}
    calls = []
    monkeypatch.setattr(client, "request", lambda *a, **kw: calls.append(a) or (
        {"hit": False, "reason": "no_relevant_trail"} if case == "miss" else result))
    question = {"explicit": "As before, compare price(8)", "other_operation": "Compare tax(8)",
                "file_first": "First read rate.py then explain price(8)",
                "multiple": "Compare price(8) and tax(9)"}.get(case, "Compare price(8) and price(9)")
    history = {"unknown": [], "ambiguous": [hint, replace(hint, path="other.py")],
               "wrong_scope": [replace(hint, namespace="other")]}.get(case, [hint])
    reader = TaskMCP(Workflow(client, "team", repo, read_only=True), question, prior_definitions=history)
    packets = []
    status = asyncio.run(reader.prepare_initial_lookup(lambda s: packets.append(s) or True))
    if case in {"ok", "explicit"}:
        assert status == "delivered" and len(packets) == len(calls) == 1
        assert "complete cited files" in reader._startup_instructions()
    elif case in {"wrong_id", "partial", "stale", "miss"}:
        assert status == "declined" and len(calls) == 1 and not packets
        assert "Read the current definition" in reader._startup_instructions()
    else:
        assert status == "ineligible" and not calls and not packets
