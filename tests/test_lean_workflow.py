import asyncio
import hashlib
import json
import time
import tomllib

import pytest

from colony import lean, module_spans, module_targets
from colony.mcp import create_mcp
from colony.models import Grant, Scope
from colony.security import generate_keys, issue, private_write
from colony.setup import setup_codex
from colony.task_mcp import _question_prose
from scripts.token_evaluation.definition_read import prompt_events
from scripts.token_evaluation.output import OUTPUT_CONTRACT
from scripts.token_evaluation.task_adapter import create_server
from scripts.token_evaluation.usage import turn_breakdown

PROTOCOL = {
    "output": dict(
        contract=OUTPUT_CONTRACT,
        format="json",
        answer_policy="last_agent_message",
        ordered_results=True,
        result_position="last",
    ),
    "research": {"max_calls": 6},
}


@pytest.fixture
def session(tmp_path):
    repo, home = tmp_path / "fixture", tmp_path / "agent"
    (repo / "pkg").mkdir(parents=True)
    generate_keys(home)
    grant = Grant(
        member_id="local",
        name="Local",
        server="http://127.0.0.1:7331",
        expires_at=int(time.time()) + 3600,
        scopes=[Scope(namespace="bench", pull=True, push=True)],
    )
    private_write(
        home / "identity.json", issue(home / "issuer.pem", grant).model_dump_json().encode()
    )
    (repo / "pkg/app.py").write_bytes(
        b"from .maths import twice as scale\n\ndef bump(n):\n    return scale(n)+1\n"
    )
    (repo / "pkg/maths.py").write_bytes(b"def twice(n):\n    return n*2\n")
    (repo / "info.py").write_bytes(b"x=1\ny=2\nz=3\n")
    sessions = []

    def build(q="Explain bump(4)", limit=6, reader=False):
        files = {
            p.relative_to(repo).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in repo.rglob("*.py")
        }
        server = create_server(
            home,
            repo,
            q,
            list(files),
            limit,
            read_only=reader,
            initial_lookup=reader,
            memory_disabled=True,
            answer_first=not reader,
            startup_journal=tmp_path / str(len(sessions)),
        )
        sessions.append(server)
        return server, repo, files

    yield build
    for server in sessions:
        server.evidence.close()


@pytest.mark.parametrize(
    "q,expected",
    [
        ("Explain `bump(2)` and `bump(3)`", ("bump", None)),
        ("Explain bump (2)", ("bump", None)),
        ("Explain sorted(bump(2).items())", ("bump", None)),
        ("Explain `pkg.app.bump(2)`", ("bump", "pkg/app.py")),
        ("Explain 'bump(2)'", None),
        ("Explain other.bump(2)", None),
        ('Explain the string "`bump(2)`"', None),
        ("Explain `other.bump(2)`", None),
        ("Explain `bump(2)` and other(2)", None),
        ("Explain `bump(run())`", None),
        ("Explain `bump(2); evil()`", None),
        ("Explain ```bump(2)```", None),
        ("The log contains `bump(2)`", None),
        ("Explain foo . bump(1)", None),
        ("Explain foo. bump(1)", None),
        ("Explain foo .bump(1)", None),
        ("Explain pkg.result. bump(1)", None),
        ("Explain foo(). bump(1)", None),
        ("Explain each result. bump(1); bump(3)", ("bump", None)),
        ("Explain the calls.\n pkg.app.bump(1)", ("bump", "pkg/app.py")),
        ("Explain the following. bump(1) and other(1)", None),
    ],
)
def test_target(q, expected):
    assert module_targets.target(q, _question_prose(q), ["pkg/app.py"]) == expected


@pytest.mark.parametrize("reader", [False, True])
def test_replay_and_scope(session, reader):
    q = "Explain `pkg.app.bump(4)`"
    server, repo, files = session(q, reader=reader)
    record = server.prepare_module_spans(lean=True)
    assert [p["path"] for p in record["module_spans"]] == [
        "pkg/app.py",
        "pkg/app.py",
        "pkg/maths.py",
    ]
    assert (record["spent"], record["remaining"]) == (4, 2)
    task = dict(question=q, phase="reuse" if reader else "learn")
    lookup = (
        dict(
            kind="lookup",
            outcome="ineligible",
            task_id="r",
            suffix="",
            question_sha256=hashlib.sha256(q.encode()).hexdigest(),
        )
        if reader
        else None
    )

    def replay(r):
        return prompt_events(PROTOCOL, task, r, repo, files, lookup=lookup)

    body, _, events = replay(record)
    assert len(events) == 3 and b"pkg/maths.py:1-2" in body and b"evidence_ref" not in body
    assert b"untrusted" in body and b"2 research units" in body
    with pytest.raises(ValueError):
        replay(dict(record, profile="unknown"))
    with pytest.raises(ValueError):
        replay(dict(record, module_spans=record["module_spans"][:-1], spent=3, remaining=3))
    (repo / "pkg/maths.py").write_bytes(b"def twice(n):\n    return n*3\n")
    with pytest.raises(ValueError):
        replay(record)


def test_reserve_and_fallback(session):
    server, _, _ = session(limit=4)
    r = server.prepare_module_spans(lean=True)
    assert len(r["module_spans"]) == 2 and r["remaining"] == 1
    for question in (
        "Explain ghost.bump(2)",
        "Refresh and explain `bump(2)`",
        "Explain bump(2) and run(1)",
    ):
        server, _, _ = session(question)
        assert server.prepare_module_spans(lean=True) is None
        assert server._read_remaining() == 6


def test_shadowed_or_ambiguous_import():
    for code in (
        "def bump(scale):\n    return scale(1)",
        "def bump(n):\n    scale = n\n    return scale(1)",
        "def bump(n):\n    return [scale(i) for i in n]",
        "def bump(n):\n    return scale(n)\nscale=None",
    ):
        raw = ("from .maths import twice as scale\n" + code).encode()
        plan = module_spans.plan(raw, "bump", 4)
        assert not module_targets.dependency(raw, "pkg/app.py", plan, ["pkg/maths.py"])
    raw = b"from .maths import twice as scale\ndef bump(n):\n    return scale(n)"
    assert not module_targets.dependency(
        raw,
        "pkg/app.py",
        module_spans.plan(raw, "bump", 4),
        ["pkg/maths.py", "pkg/maths/__init__.py"],
    )


def test_lean_worker_scoped_reads_usage_and_masking(session):
    server, _, _ = session()

    def worker(request):
        assert "evidence_ref" not in json.dumps(request)
        if request["remaining"]:
            return {"read": {"path": "info.py", "start": 1, "end": 3 - request["remaining"]}}, None
        assert request["read_schema"] is None
        cites = [p["cite"] for p in request["evidence"]]
        assert "info.py:1-1" not in cites and "info.py:1-2" in cites
        return {"facts": ["4*2+1=9"], "sources": cites}, dict(
            input_tokens=100, cached_input_tokens=30, output_tokens=20
        )

    result = lean.run(server, worker)
    assert result["answer"] and len(result["reads"]) == 2 and not result["fallback"]
    assert len(result["generations"]) == 3 and server._read_remaining() == 0
    assert result["generations"][0]["usage"] is None
    assert result["generations"][-1]["usage"]["uncached_input_plus_output"] == 90
    assert result["generations"][-1]["usage"]["gross_tokens"] == 120


@pytest.mark.parametrize(
    "reply",
    [
        {"read": {"path": "../secret", "start": 1, "end": 1}},
        {"read": {"path": "info.py", "start": 1, "end": 121}},
        {"read": {"path": "pkg/app.py", "start": 3, "end": 4}},
        {"read": {"path": "info.py", "start": True, "end": 2}},
        {"facts": ["wrong"], "sources": ["unseen.py:1-2"]},
    ],
)
def test_reject_bad_gaps_and_answers(session, reply):
    result = lean.run(session()[0], lambda request: (reply, None))
    assert result["fallback"] and not result["answer"] and not result["reads"]


def test_changed_before_answer(session):
    server, repo, _ = session()

    def worker(request):
        (repo / "pkg/maths.py").write_bytes(b"deleted=True")
        return dict(facts=["old"], sources=[p["cite"] for p in request["evidence"]]), None

    assert lean.run(server, worker)["answer"] is None


def test_profile_independent_of_budget(session):
    server, repo, _ = session()
    home = server.workflow.client.home
    options = dict(workflow_repo=repo, workflow_namespace="bench")

    def catalog(**args):
        mcp = create_mcp(home, **options, **args)
        return {t.name: t.inputSchema for t in asyncio.run(mcp.list_tools())}

    full = catalog()
    routine = catalog(routine_tools=True)
    assert routine == {n: full[n] for n in ("ask", "push")} and "memory_correct" in full
    assert "max_context_tokens" not in routine["ask"]["properties"]
    assert set(catalog(routine_tools=True, workflow_read_only=True)) == {"ask"}
    setup_codex(home, repo, "install", namespace="bench", routine_tools=True)
    conf = tomllib.loads((repo / ".codex/config.toml").read_text())
    args = conf["mcp_servers"]["colony"]["args"]
    assert "--routine-tools" in args and "--context-budget" not in args
    assert "colony memory commands" in (repo / "AGENTS.md").read_text()


def test_turn_usage_retains_partial_and_failed(tmp_path):
    log = tmp_path / "usage.jsonl"
    events = [
        dict(type="turn.started"),
        dict(
            type="turn.completed",
            usage=dict(input_tokens=10, cached_input_tokens=5, output_tokens=3),
        ),
        dict(type="turn.started"),
        dict(type="turn.failed", usage=dict(input_tokens=12)),
    ]
    log.write_text("\n".join(map(json.dumps, events)))
    result = turn_breakdown(log)
    assert not result["usage_complete"]
    assert result["turns"][0]["uncached_input_plus_output"] == 8
    assert result["turns"][1]["gross_tokens"] is None
    events[1]["usage"]["cached_input_tokens"] = 11
    log.write_text("\n".join(map(json.dumps, events)))
    with pytest.raises(ValueError):
        turn_breakdown(log)


def test_scope_aware_packing_drops_shadowed_bindings_and_preserves_defaults():
    raw = b"result = 'unrelated'\nLIMIT=3\ndef f(LIMIT=LIMIT):\n    result=LIMIT+1\n    return result\n"
    assert module_spans.plan(raw, "f", 4, scoped=True) == [(3, 5), (2, 2)]
    assert module_spans.plan(raw, "f", 4) == [(3, 5), (1, 1)]
    raw = b"CAP=3\ndef wrap(fn):\n    return fn\n@wrap\ndef f(n):\n    return [CAP+i for i in range(n)]"
    assert module_spans.plan(raw, "f", 4, scoped=True) == [(4, 6), (1, 1), (2, 3)]


def test_same_source_lean_prompt_smaller(session):
    task = dict(question="Explain twice(4)", phase="learn")
    prompts = []
    for use_lean in (False, True):
        server, repo, files = session(task["question"])
        receipt = server.prepare_module_spans(lean=use_lean)
        prompt, _, events = prompt_events(PROTOCOL, task, receipt, repo, files)
        assert len(events) == 1 and b"pkg/maths.py:1-2" in prompt
        prompts.append(prompt)
    assert len(prompts[1]) < len(prompts[0])


def test_generation_failure_and_invalid_usage(session):
    def failing(_):
        raise TimeoutError("private details")

    result = lean.run(session()[0], failing)
    assert result["fallback"] == "generation_failed" and result["generations"][0]["usage"] is None
    assert "private details" not in repr(result)
    result = lean.run(
        session()[0], lambda r: ({}, dict(input_tokens=5, cached_input_tokens=6, output_tokens=1))
    )
    assert result["generations"][0]["usage"] is None


def test_failed_gap_charged_and_no_callback_on_ambiguous_target(session):
    server, repo, _ = session()
    (repo / "info.py").unlink()
    result = lean.run(server, lambda r: (dict(read=dict(path="info.py", start=1, end=1)), None))
    assert result["fallback"] == "unavailable" and server._read_remaining() == 1
    assert result["reads"][0]["page"] is None
    result = lean.run(session("Explain unknown.bump(2)")[0], lambda r: pytest.fail("unprepared"))
    assert result["fallback"] == "unprepared" and not result["generations"]


def test_incomplete_helper_citation_abstains(session):
    server, _, _ = session()
    server.prepare_module_spans(lean=True)
    result = server.finish_definition({"facts": ["value"], "sources": ["pkg/app.py:3-4"]})
    assert result["detail"] == "missing_definition_citation"


def test_optional_helper_too_large_preserves_caller_and_charges_failure(session):
    _, repo, _ = session()
    (repo / "pkg/maths.py").write_bytes(b"def twice(x):\n" + b"    x += 1\n" * 121)
    server, repo, files = session()
    receipt = server.prepare_module_spans(lean=True)
    assert receipt["skipped_helper"] and receipt["remaining"] == 2
    assert [p["path"] for p in receipt["module_spans"]] == ["pkg/app.py"] * 2
    task = dict(question=server.question, phase="learn")
    body, _, events = prompt_events(PROTOCOL, task, receipt, repo, files)
    assert b"helper unavailable" in body and b"pkg/maths.py" not in body
    assert events[-1]["item"]["status"] == "failed"
    budgets = [
        json.loads(e["item"]["result"]["content"][-1]["text"])["research_budget"] for e in events
    ]
    assert [b["remaining"] for b in budgets] == [4, 3, 2]
    assert sum(b["admitted"] for b in budgets) == 4
    del receipt["skipped_helper"]
    with pytest.raises(ValueError):
        prompt_events(PROTOCOL, task, receipt, repo, files)


@pytest.mark.parametrize("reader", [True, False])
def test_sentence_boundary_and_legacy_lean_prompt(session, reader):
    question = "Explain each result. Cite the source lines supporting each result. bump(1); bump(2)"
    server, repo, files = session(question, reader=reader)
    receipt = server.prepare_module_spans(lean=True)
    assert receipt["profile"] == "lean-v3" and len(receipt["module_spans"]) == 3
    if not reader:
        task = dict(question=question, phase="learn")
        prompt, _, _ = prompt_events(PROTOCOL, task, receipt, repo, files)
        assert b"double quotes" in prompt and b"ALL supplied cites" in prompt


def test_legacy_receipt_preserves_prompt(session):
    server, repo, files = session()
    record = server.prepare_module_spans(lean=True)
    task = dict(question=server.question, phase="learn")
    body, _, _ = prompt_events(PROTOCOL, task, dict(record, profile="lean-v2"), repo, files)
    assert b"Copy each cite exactly" in body and b"never use single quotes" not in body
    assert b"Example fact" not in body


@pytest.mark.parametrize(
    "facts",
    [
        ["explanation"],
        ["RESULTS=['bad']"],
        ["RESULTS=[1,]"],
        ["RESULTS=[NaN]"],
        ["RESULTS=[1.0]"],
        ["RESULTS=[]"],
        ["RESULTS=[{}]"],
        ["RESULTS=[1] extra"],
        ["RESULTS=[1]", "RESULTS=[2]"],
        ["RESULTS=[1]", "explanation"],
        ["RESULTS=" + "[" * 1500 + "]" * 1500],
    ],
)
def test_ordered_worker_fails_closed(session, facts):
    def worker(request):
        return dict(facts=facts, sources=[p["cite"] for p in request["evidence"]]), None

    result = lean.run(session()[0], worker, result_position="last")
    assert result["answer"] is None and result["fallback"] == "invalid_answer"
    assert len(result["generations"]) == 1


@pytest.mark.parametrize("position", ["first", "last"])
def test_ordered_worker_nested_results(session, position):
    facts = ["steps", 'RESULTS=[["a",true],null,-3]']
    if position == "first":
        facts.reverse()

    def worker(request):
        assert position in request["instructions"]
        return dict(facts=facts, sources=[p["cite"] for p in request["evidence"]]), None

    result = lean.run(session()[0], worker, result_position=position)
    assert result["answer"]["facts"] == facts


@pytest.mark.parametrize(
    "extra",
    ["other.py:1-1", "pkg/app.py:1-4", "pkg/app.py:0-1", "pkg/maths.py:1-3", None],
)
def test_unseen_citation_prevents_handoff(session, extra):
    server, _, _ = session()
    record = server.prepare_module_spans(lean=True)
    sources = [lean._cite(p) for p in record["module_spans"]]
    # Adding a fabricated range must fail even alongside all legitimate cites.
    reply = server.finish_definition(dict(facts=["step", "RESULTS=[9]"], sources=sources + [extra]))
    assert not reply["stored"] and reply["detail"] == "missing_definition_citation"
    assert server.published_definition is None


def test_bad_results_prevent_handoff(session):
    server, _, _ = session()
    record = server.prepare_module_spans(lean=True)
    sources = [lean._cite(p) for p in record["module_spans"]]
    reply = server.finish_definition(dict(facts=["step", "RESULTS=['9']"], sources=sources))
    assert not reply["stored"] and reply["detail"] == "invalid_results"


def test_native_ordered_handoff_rejects_missing_result(monkeypatch):
    from unittest.mock import Mock

    from scripts.token_evaluation import terminal

    writer = terminal.DefinitionWriter(prepare=True, result_position="last")
    writer.connection = Mock()
    sent = []
    monkeypatch.setattr(terminal, "_send", lambda stream, data: sent.append(data))
    monkeypatch.setattr(terminal, "_receive", lambda stream: {})
    writer.finish('{"facts":["answer"],"sources":["a.py:1-2"]}', 2)
    assert sent == [None]
