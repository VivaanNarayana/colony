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
    assert "untrusted prose" not in saved[0].model_dump_json() and "999" not in saved[0].model_dump_json(exclude={"id"})
    assert json.dumps(ANSWER) == raw


@pytest.mark.parametrize("case", ["wrong", "partial", "change", "empty", "multiple", "dependency", "no_answer"])
def test_definition_abstains(identity, monkeypatch, case):
    server, saved = writer(identity, monkeypatch, TEXT.replace("min", "external") if case == "dependency" else TEXT)
    if case == "change":
        (identity[1] / "rate.py").write_text("new")
    if case == "multiple":
        (identity[1] / "other.py").write_text(TEXT)
        asyncio.run(server.call_tool("read", {"path": "other.py"}))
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
        assert "Check saved claims" in reader._startup_instructions()
        reader.legacy_lookup_guidance = False
        assert "without a confirmation read" in reader._startup_instructions()
    elif case in {"wrong_id", "partial", "stale", "miss"}:
        assert status == "declined" and len(calls) == 1 and not packets
        assert "Read the current definition" in reader._startup_instructions()
    else:
        assert status == "ineligible" and not calls and not packets


@pytest.mark.parametrize("citation", [
    "rate.py:1-2: normalize/round/clamp and return.",
    "rate.py:1-2. Current source", "rate.py:1-2 — price", "rate.py:1-2: returns `[full, loose]`",
    "rate.py:1-2.", "`rate.py`, lines 1–2: base rate and cap.",
    "rate.py lines 1–2: `price` handles the cap.", "[rate.py:1-2]", "`rate.py:1-2`",
])
def test_definition_citation_variants_preserve_frozen_answer(identity, monkeypatch, citation):
    server, saved = writer(identity, monkeypatch)
    answer = dict(ANSWER, sources=[citation])
    raw = json.dumps(answer)
    assert server.finish_definition(answer)["stored"]
    assert json.dumps(answer) == raw
    content = saved[0].model_dump_json(exclude={"id"})
    assert "price is defined in rate.py" in content
    assert "999" not in content and "cap." not in content and "untrusted prose" not in content


@pytest.mark.parametrize("citation", [
    "rate.py:1-2. other.py:3-4", "rate.py:1-2 — [other.py]",
    "rate.py:1-2: also other.py:1-2", "rate.py:1-2: actually lines 2–4",
    "rate.py:1-2: see 3-5", "rate.py:1-2: [elsewhere]", "rate.py:1-2: unclosed `code",
    "rate.py:1-2\nother.py:1-3", "./rate.py:1-2", "Rate.py:1-2", "rate.py:1-20.",
    "rate.py:1-2: " + "x" * 385, "`rate.py:1-2", "rate.py:1-1: partial",
])
def test_definition_ambiguous_citations_do_not_publish(identity, monkeypatch, citation):
    server, saved = writer(identity, monkeypatch)
    receipt = server.finish_definition(dict(ANSWER, sources=[citation]))
    assert receipt["reason"] == "writer_skipped" and receipt["detail"] == "citation_format"
    assert not saved


@pytest.mark.parametrize("case", [
    "unrelated", "comment", "import", "call", "ambiguous", "multiple", "stale", "partial",
    "wrong_id", "good", "good_unhinted", "paraphrase",
])
def test_definition_relevance_before_delivery_and_manual_research(identity, monkeypatch, case):
    server, _ = writer(identity, monkeypatch)
    server.finish_definition(ANSWER)
    hint = server.published_definition
    client, repo, _ = identity
    content = {
        "unrelated": "def fee(n):\n    return n",
        "comment": "def fee(n):\n    return n  # price(n)",
        "import": "from other import price",
        "call": "def fee(n):\n    return price(n)",
    }.get(case, TEXT)
    (repo / "rate.py").write_text(content + "\n", encoding="utf8")
    monkeypatch.setattr(client, "memory_availability", lambda *_: "present")
    response = {"hit": True, "id": "other" if case == "wrong_id" else "abc", "match_kind": "answer",
                "content": "Definition of fee\nfee is defined in rate.py" if content != TEXT else
                           "Definition of price\nprice is defined in rate.py",
                "status": "stale" if case == "stale" else "validated", "provenance": SAVED_ANSWER_PROVENANCE,
                "checks": [{"ref": "rate.py", "result": "validated"}],
                "sources": [{"ref": "rate.py", "content_hash": hashlib.sha256((repo / "rate.py").read_bytes()).hexdigest()}],
                "evidence": [{"ref": "rate.py", "line": 1,
                              "text": content.splitlines()[0] if case == "partial" else content}]}
    calls = []
    monkeypatch.setattr(client, "request", lambda *a, **kw: calls.append(a) or json.loads(json.dumps(response)))
    history = {"ambiguous": [hint, replace(hint, path="other.py")], "good": [hint], "wrong_id": [hint]}.get(case, [])
    question = {"multiple": "As before, compare price(8) and fee(7)",
                "paraphrase": "As before, explain the rate cap"}.get(case, "As before, explain price(8)")
    reader = TaskMCP(Workflow(client, "team", repo, read_only=True), question, prior_definitions=history)
    packets = []
    status = asyncio.run(reader.prepare_initial_lookup(lambda s: packets.append(s) or True))
    accepted = case in {"good", "good_unhinted", "paraphrase"}
    assert status == ("delivered" if accepted else "declined")
    assert len(packets) == int(accepted) and len(calls) == 1
    if not accepted:
        assert reader.definition_rejection and not reader._followup
        assert "Read the current definition" in reader._startup_instructions()
    result = json.loads(asyncio.run(reader.call_tool("research", {}))[0].text)
    assert result["hit"] is accepted
    if not accepted:
        assert "evidence" not in result and "content" not in result
    assert len(calls) == 2


@pytest.mark.parametrize("prefix", ["", "def unrelated(x): return x\n"])
def test_sibling_and_repeated_reads(identity, monkeypatch, prefix):
    server, saved = writer(identity, monkeypatch, prefix + TEXT + "\ndef tax(n): return n")
    (identity[1] / "other.py").write_text("def misc(n): return n")
    for path in ("other.py", "rate.py"):
        asyncio.run(server.call_tool("read", {"path": path}))
    span = "2-3" if prefix else "1-2"
    answer = dict(ANSWER, sources=[f"rate.py:{span} (current source)"])
    assert server.finish_definition(answer)["stored"]
    assert len(saved) == 1 and server.published_definition.path == "rate.py"


@pytest.mark.parametrize("suffix", [TEXT, "def min(x): return x", "def fee(x): return price(x)",
                                    "def fee(x=run()): return x", "price = None"])
def test_reject_unsafe_siblings(identity, monkeypatch, suffix):
    server, saved = writer(identity, monkeypatch, TEXT + "\n" + suffix)
    assert not server.finish_definition(ANSWER)["stored"]
    assert not saved


def test_host_history_across_sessions(identity, monkeypatch):
    from colony.task_definitions import DefinitionHistory
    client, repo, _ = identity
    history = DefinitionHistory()
    (repo / "rate.py").write_text(TEXT)
    monkeypatch.setattr(client, "push", lambda *a, **kw: {"stored": True, "id": "saved"})
    server = TaskMCP(Workflow(client, "team", repo), "Explain price(7)", answer_first=True,
                     prior_definitions=history)
    asyncio.run(server.call_tool("read", {"path": "rate.py"}))
    assert not len(history)
    assert server.finish_definition(ANSWER)["stored"]
    reader = TaskMCP(Workflow(client, "team", repo, read_only=True), "Explain price(2)",
                     prior_definitions=history)
    assert reader._definition == server.published_definition
    other = TaskMCP(Workflow(client, "team", repo, read_only=True), "Explain price(2)",
                    prior_definitions=DefinitionHistory())
    assert other._definition is None


@pytest.mark.parametrize("statement,body", [
    ("from helper import cost", "return v"),
    ("from helper import *", "return cost(v)"),
    ("from .helper import cost", "return cost(v)"),
    ("from pkg.helper import cost", "return cost(v)"),
    ("from helper import cost", "cost = int\n    return cost(v)"),
    ("from main import cost", "return cost(v)"),
    ("from helper import cost as v", "return v(1)"),
])
def test_definition_import_selection_is_conservative(statement, body):
    from colony.task_definitions import direct_imports

    page = {"content": f"{statement}\n\ndef total(v):\n    {body}\n", "path": "main.py"}
    assert direct_imports(page, "total", ["main.py", "helper.py"]) == {}


def test_definition_import_selection_requires_unique_scoped_paths():
    from colony.task_definitions import direct_imports

    page = {"content": "from helper import cost, fee\n\ndef total(v):\n    return cost(v) + fee(v)\n",
            "path": "main.py"}
    paths = ["main.py", "helper.py"]
    assert direct_imports(page, "total", paths) == {"helper.py": ["cost", "fee"]}
    for scope in [paths[:1], paths + ["Helper.py"], paths + ["helper/__init__.py"]]:
        assert direct_imports(page, "total", scope) == {}
