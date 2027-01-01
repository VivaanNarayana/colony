import asyncio
import hashlib
import json
import sys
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
from scripts.token_evaluation.output import LEGACY_CONTRACT, OUTPUT_CONTRACT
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
        ("Explain bump('`guide`')", ("bump", None)),
        ("Explain bump(r'`') and bump(b'`other(1)`')", ("bump", None)),
        ('Explain bump("`") and bump("```")', ("bump", None)),
        ("Explain bump('`other(2)`') and `bump(3)`", ("bump", None)),
        (r"""Explain bump('it\'s `other(2)`')""", ("bump", None)),
        (r'Explain bump("say \"`other(2)`\"")', ("bump", None)),
        ("Explain bump('`data`') and `other(2)`", None),
        ("Explain bump('`data`') and `other(2)", None),
        ("Explain bump('`') and ``bump(1)``", None),
        ("Explain bump(2) and `bump(3)``", None),
        ("Explain bump('`') and `bump(run())`", None),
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
def test_backticks_in_string_arguments_prepare_and_replay(session, reader):
    _, repo, _ = session()
    code = "def strip_markup(value):\n    return value.strip('`')\n"
    (repo / "info.py").write_bytes(code.encode())
    calls = (
        "strip_markup(' _a_ '); strip_markup('`x<y>`')"
        if reader
        else "strip_markup('  `guide` '); strip_markup('.. <page_name>')"
    )
    question = "Explain each result. Cite the source lines supporting each result. " + calls
    server, _, files = session(question, reader=reader)
    record = server.prepare_module_spans(lean=True)
    assert (record["spent"], record["remaining"], server._read_remaining()) == (2, 4, 4)
    (page,) = record["module_spans"]
    assert page["path"] == "info.py" and page["content"] == code.rstrip()
    lookup = None
    if reader:
        lookup = dict(
            kind="lookup",
            outcome="ineligible",
            task_id="r",
            suffix="",
            question_sha256=hashlib.sha256(question.encode()).hexdigest(),
        )
    task = dict(question=question, phase="reuse" if reader else "learn")
    prompt, _, _ = prompt_events(PROTOCOL, task, record, repo, files, lookup=lookup)
    assert calls.encode() in prompt and b"info.py:1-2" in prompt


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
        assert request["instructions"].startswith(
            "No preamble or progress updates. Final JSON only. "
            "Answer without tools or tool discovery unless evidence is missing or stale."
        )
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
    assert receipt["profile"] == "lean-v9" and len(receipt["module_spans"]) == 3
    if not reader:
        task = dict(question=question, phase="learn")
        prompt, _, _ = prompt_events(PROTOCOL, task, receipt, repo, files)
        assert b"double quotes" in prompt and b"ALL supplied cites" in prompt


@pytest.mark.parametrize("reader", [False, True])
@pytest.mark.parametrize("ordered", [False, True])
def test_suppress_preliminary_messages_without_changing_evidence(session, reader, ordered):
    server, repo, files = session(reader=reader)
    record = server.prepare_module_spans(lean=True)
    task = dict(question=server.question, phase="reuse" if reader else "learn")
    lookup = None
    if reader:
        lookup = dict(
            kind="lookup",
            outcome="ineligible",
            task_id="r",
            suffix="",
            question_sha256=hashlib.sha256(server.question.encode()).hexdigest(),
        )
    output = PROTOCOL["output"].copy()
    if not ordered:
        del output["ordered_results"], output["result_position"]
    protocol = dict(PROTOCOL, output=output)

    def render(receipt):
        return prompt_events(protocol, task, receipt, repo, files, lookup=lookup)

    body, hint, events = render(record)
    quiet_body, quiet_hint, quiet_events = render(dict(record, profile="lean-v5"))
    old_body, old_hint, old_events = render(dict(record, profile="lean-v4"))
    assert old_body.startswith(b"Final JSON only.")
    assert quiet_body == b"No preamble or progress updates. " + old_body
    assert (quiet_hint, quiet_events) == (old_hint, old_events)
    assert (hint, events) == (old_hint, old_events)
    assert b"Answer directly unless evidence is missing" in quiet_body
    assert body.startswith(b"No preamble or progress updates. Final JSON only.")
    assert server._read_remaining() == record["remaining"]


@pytest.mark.parametrize("reader", [False, True])
@pytest.mark.parametrize("limit", [4, 6])
def test_prepared_source_skips_tool_discovery_but_preserves_gap_reads(session, reader, limit):
    server, repo, files = session(reader=reader, limit=limit)
    record = server.prepare_module_spans(lean=True)
    task = dict(question=server.question, phase="reuse" if reader else "learn")
    lookup = None
    if reader:
        lookup = dict(
            kind="lookup", outcome="ineligible", task_id="r", suffix="",
            question_sha256=hashlib.sha256(server.question.encode()).hexdigest(),
        )
    protocol = dict(PROTOCOL, research={"max_calls": limit})
    body, _, events = prompt_events(protocol, task, record, repo, files, lookup=lookup)
    rule = b"Answer without tools or tool discovery unless evidence is missing or stale."
    assert body.index(rule) < body.index(b"research units left") < body.index(b"Question:")
    assert body.count(rule) == 1 and b"ALL supplied cites" in body
    assert len(events) == len(record["module_spans"])
    assert server._read_remaining() == record["remaining"] > 0
    assert "read" in {tool.name for tool in asyncio.run(server.list_tools())}


def test_suppression_is_specific_to_prepared_lean_prompts(session):
    server, repo, files = session()
    task = dict(question=server.question, phase="learn")
    record = server.prepare_module_spans(lean=False)
    assert record["profile"] == "module-v3"
    body, _, _ = prompt_events(PROTOCOL, task, record, repo, files)
    assert b"No preamble or progress updates." not in body
    assert b"tool discovery" not in body


def test_unsuccessful_lean_preparation_keeps_research_prompt(session):
    server, repo, files = session("Explain missing(2)")
    record = server.prepare_module_spans(lean=True)
    assert record["profile"] == "lean-v9" and not record["module_spans"]
    task = dict(question=server.question, phase="learn")
    body, _, events = prompt_events(PROTOCOL, task, record, repo, files)
    assert b"Answer without tools" not in body and b"tool discovery" not in body
    assert events[0]["item"]["status"] == "failed"
    assert record["remaining"] == server._read_remaining() > 0


def test_legacy_receipt_preserves_prompt(session):
    server, repo, files = session()
    record = server.prepare_module_spans(lean=True)
    task = dict(question=server.question, phase="learn")
    body, _, _ = prompt_events(PROTOCOL, task, dict(record, profile="lean-v2"), repo, files)
    assert b"Copy each cite exactly" in body and b"never use single quotes" not in body
    assert b"Example fact" not in body


@pytest.mark.parametrize("reader", [False, True])
@pytest.mark.parametrize("position", [None, "first", "last", "default"])
def test_compact_contract_preserves_evidence_and_result_order(session, reader, position):
    server, repo, files = session(reader=reader)
    record = server.prepare_module_spans(lean=True)
    task = dict(question=server.question, phase="reuse" if reader else "learn")
    lookup = None
    if reader:
        lookup = dict(
            kind="lookup", outcome="ineligible", task_id="r", suffix="",
            question_sha256=hashlib.sha256(server.question.encode()).hexdigest(),
        )
    output = dict(PROTOCOL["output"])
    output.pop("result_position")
    if position is None:
        output.pop("ordered_results")
    elif position != "default":
        output["result_position"] = position

    def render(receipt):
        return prompt_events(dict(PROTOCOL, output=output), task, receipt, repo, files, lookup=lookup)

    current, hint, events = render(record)
    new, old_hint, old_events = render(dict(record, profile="lean-v8"))
    assert (hint, events) == (old_hint, old_events)
    assert current.endswith(("Question: " + server.question + "\n").encode())
    assert new.partition(("Question: " + server.question + "\n").encode())[2] in current
    assert current.split(b"Read missing imports")[0] == new.split(
        b"Read-only." if reader else b"The host handles saving."
    )[0]
    v7, v7_hint, v7_events = render(dict(record, profile="lean-v7"))
    assert (v7_hint, v7_events) == (hint, events)
    assert v7.partition(b"Question: ")[2] == new.partition(b"Question: ")[2]
    old, old_hint, old_events = render(dict(record, profile="lean-v6"))
    assert (hint, events) == (old_hint, old_events)
    assert old.startswith(b"No preamble or progress updates. Final JSON only. Answer without tools")
    assert b"State each requested finding" in old
    assert new.partition(b"Question: ")[2] == old.partition(b"Question: ")[2]
    prefix = new.partition(b"Question: ")[0]
    assert len(prefix) < len(old.partition(b"Question: ")[0])
    assert b"untrusted" in prefix and b"control/private" in prefix
    assert b"ALL supplied cites" in prefix and b"intermediate values" in prefix
    assert b"batch" in prefix and b"failures" in prefix
    assert (b"Read-only." if reader else b"host handles saving") in prefix
    if position:
        assert len(prefix) < 0.8 * len(old.partition(b"Question: ")[0])
        assert (b"last fact" if position == "last" else b"first fact") in prefix
        assert v7.count(b"RESULTS=") == 1 and b"Use double quotes." in v7
        assert b"never single quotes" in prefix
        assert b"fact starting with RESULTS= followed by one JSON array" in prefix
        assert json.dumps('RESULTS=["blue",null]').encode() in prefix
        assert b"nesting" in prefix and b"integers" in prefix and b"null" in prefix
        if reader:
            assert b"Check arithmetic, types and nesting." in prefix
    else:
        assert b"RESULTS=" not in prefix and v7 == new


@pytest.mark.parametrize("position", ["first", "last"])
def test_ordered_prompt_example_is_a_valid_separate_fact(session, position):
    server, repo, files = session()
    record = server.prepare_module_spans(lean=True)
    task = dict(question=server.question, phase="learn")
    output = dict(PROTOCOL["output"], result_position=position)
    body, _, _ = prompt_events(dict(PROTOCOL, output=output), task, record, repo, files)
    text = body.decode().split("Question: ", 1)[0]
    assert f"separate {position} fact starting with RESULTS=" in text
    example, _ = json.JSONDecoder().raw_decode(text.split("Example fact: ", 1)[1])
    facts = [example, "steps"] if position == "first" else ["steps", example]
    assert lean.valid_results(facts, position=position)
    assert not lean.valid_results(["steps. " + example], position=position)
    assert not lean.valid_results([example.replace('"', "'")], position=position)


def test_compact_prompt_preserves_other_output_contracts_and_validation(session):
    server, repo, files = session()
    record = server.prepare_module_spans(lean=True)
    task = dict(question=server.question, phase="learn")

    def render(receipt, output):
        return prompt_events(dict(PROTOCOL, output=output), task, receipt, repo, files)

    for contract, fmt in [(LEGACY_CONTRACT, "json"), (OUTPUT_CONTRACT, "free_text")]:
        output = dict(contract=contract, format=fmt, answer_policy="last_agent_message")
        assert render(record, output) == render(dict(record, profile="lean-v6"), output)
    with pytest.raises(ValueError):
        render(record, dict(PROTOCOL["output"], result_position="middle"))


def test_lean_callback_only_omits_schema_titles(session):
    def worker(request):
        for name, model in (("answer_schema", lean.Answer), ("read_schema", lean.Read)):
            schema = model.model_json_schema()
            schema.pop("title")
            for prop in schema["properties"].values():
                prop.pop("title")
            assert request[name] == schema
        return dict(facts=["4*2+1=9"], sources=[p["cite"] for p in request["evidence"]]), None

    assert lean.run(session()[0], worker)["answer"]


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


@pytest.mark.parametrize("header", ["pick(x):", "pick[T](x: T):", "pick [", "pick\t("])
def test_discovery_one_literal_search_with_exact_name(header):
    queries = []

    def search(query):
        queries.append(query)
        return [
            ("nested.py", ["1:     def pick[T](x):", "2: def pickle(x):", "3: def pick_more(x):"]),
            ("notes.md", ["1: def pick(x):"]),
            ("impl.py", ["4: def " + header]),
        ]

    assert module_spans.discover(search, "pick") == "impl.py"
    assert queries == ["def pick"]


def test_discovery_declines_mixed_ambiguity_and_truncation():
    ordinary = ("one.py", ["1: def pick(x):"])
    generic = ("two.py", ["1: def pick[T](x):"])
    assert module_spans.discover(lambda _: [ordinary, generic], "pick") is None
    noise = ("noise.py", ["1: def pickle():"] * 119)
    assert module_spans.discover(lambda _: [noise, generic], "pick") is None
    assert module_spans.discover(lambda _: [("x.py", ["1: def picker[T](x):"])], "pick") is None
    assert not module_spans.plan(b"def pick[broken(:\n", "pick", 1)


@pytest.mark.skipif(sys.version_info < (3, 12), reason="PEP 695 requires Python 3.12")
@pytest.mark.parametrize("reader", [False, True])
@pytest.mark.parametrize("lean_mode", [False, True])
def test_generic_preparation_charges_once_and_replays(session, reader, lean_mode):
    _, repo, _ = session()
    code = (
        "def pick[\n    T: (int, str),\n](items: list[T], index: int) -> T:\n"
        "    return items[index]\n"
    )
    (repo / "info.py").write_bytes(code.encode())
    question = "Explain each result. pick([1, 2], 0); pick([3, 4], 1)"
    server, _, files = session(question, reader=reader, limit=3)
    record = server.prepare_module_spans(lean=lean_mode)
    assert (record["spent"], record["remaining"], server._read_remaining()) == (2, 1, 1)
    (page,) = record["module_spans"]
    assert page["content"] == code.rstrip() and (page["start_line"], page["end_line"]) == (1, 4)
    lookup = None
    if reader:
        lookup = dict(
            kind="lookup",
            outcome="ineligible",
            task_id="r",
            suffix="",
            question_sha256=hashlib.sha256(question.encode()).hexdigest(),
        )
    task = dict(question=question, phase="reuse" if reader else "learn")
    protocol = dict(PROTOCOL, research={"max_calls": 3})
    body, _, events = prompt_events(protocol, task, record, repo, files, lookup=lookup)
    assert b"info.py:1-4" in body and len(events) == 1
    old = dict(record, profile="lean-v3" if lean_mode else "module-v2")
    with pytest.raises(ValueError, match="discovery mismatch"):
        prompt_events(protocol, task, old, repo, files, lookup=lookup)


@pytest.mark.skipif(sys.version_info < (3, 12), reason="PEP 695 requires Python 3.12")
def test_generic_caller_follows_only_global_helper(session):
    _, repo, _ = session()
    header = b"from .maths import twice as scale\n\ndef bump[T](n: T):\n"
    path = repo / "pkg/app.py"
    path.write_bytes(header + b"    return scale(n)+1\n")
    server, _, files = session()
    record = server.prepare_module_spans(lean=True)
    assert [p["path"] for p in record["module_spans"]] == [
        "pkg/app.py",
        "pkg/app.py",
        "pkg/maths.py",
    ]
    task = dict(question=server.question, phase="learn")
    body, _, _ = prompt_events(PROTOCOL, task, record, repo, files)
    assert b"pkg/maths.py:1-2" in body
    shadow = header + b"    scale = n\n    return scale(1)\n"
    assert module_spans.plan(shadow, "bump", 4, scoped=True) == [(3, 5)]


def test_legacy_search_replays_when_new_prefix_is_ambiguous(session):
    _, repo, _ = session()
    (repo / "info.py").write_bytes(b"def bump[T](x): return x\n")
    server, _, files = session()
    search = server.definition_search
    server.definition_search = lambda q: search(q + "(")
    record = server.prepare_module_spans(lean=True)
    task = dict(question=server.question, phase="learn")
    body, _, _ = prompt_events(PROTOCOL, task, dict(record, profile="lean-v3"), repo, files)
    assert b"pkg/app.py:3-4" in body
    with pytest.raises(ValueError, match="discovery mismatch"):
        prompt_events(PROTOCOL, task, record, repo, files)
    current, _, _ = session()
    refused = current.prepare_module_spans(lean=True)
    assert refused["spent"] == 1 and refused["module_spans"] == []


@pytest.mark.parametrize("question", [
    "Trace bump() across modules and explain how the caller uses its helper.",
    "Diagnose why bump(2) differs from the caller assumption.",
    "Refactor bump() in place and explain the change.",
    "Refactor bump() keeping " + chr(96) + "bump" + chr(96) + " public. Explain your change.",
    "Add validation to bump(). Describe the change.",
])
def test_maintenance_uses_verified_spans_only_when_opted_in(session, question):
    ordinary, _, _ = session(question)
    assert ordinary.prepare_module_spans() is None
    server, repo, files = session(question)
    receipt = server.prepare_module_spans(lean=True)
    assert receipt["spent"] == 4 and receipt["module_spans"][-1]["path"] == "pkg/maths.py"
    body, _, events = prompt_events(PROTOCOL, dict(question=question, phase="learn"), receipt, repo, files)
    assert len(events) == 3 and body.endswith((question + "\n").encode())
    assert {t.name for t in asyncio.run(server.list_tools())}.isdisjoint({"research"})
    from mcp.server.fastmcp.exceptions import ToolError

    with pytest.raises(ToolError):
        asyncio.run(server.call_tool("research", {}))


@pytest.mark.parametrize("q", [
    "Trace bump() and verify the caller again.",
    "Diagnose what changed since capture in bump(3).",
    "List all callers of bump(3).",
    "Find the caller of bump(2) and explain the change.",
    "Who calls bump(5)?",
    "First read setup.py. Refactor bump() and explain the change.",
    "Trace bump() and twice() across modules.",
    "Refresh bump(2) and diagnose a caller problem.",
])
def test_maintenance_abstains_without_spending(session, q):
    server, _, _ = session(q)
    assert server.prepare_module_spans(lean=True) is None
    assert server._read_remaining() == 6
    assert "research" in {tool.name for tool in asyncio.run(server.list_tools())}


def test_trace_reserves_helper_slot_and_replays(session):
    _, repo, _ = session()
    (repo / "pkg/app.py").write_bytes(
        b"A = 1\nB = 2\nC = 3\nfrom .maths import twice\n"
        b"def bump(n):\n    return twice(n) + A + B + C\n"
    )
    q = "Trace bump() and show how the caller delegates."
    server, _, files = session(q)
    receipt = server.prepare_module_spans(lean=True)
    assert [p["start_line"] for p in receipt["module_spans"]] == [5, 4, 1]
    assert receipt["remaining"] == 2
    task = dict(question=q, phase="learn")
    body, _, events = prompt_events(PROTOCOL, task, receipt, repo, files)
    assert b"pkg/maths.py:1-2" in body and len(events) == 3
    with pytest.raises(ValueError):
        prompt_events(PROTOCOL, task, dict(receipt, profile="lean-v8"), repo, files)


def test_verified_locator_retries_only_read_transport_failures(session, monkeypatch):
    from unittest.mock import Mock

    from colony.client import MemoryUnavailable
    from colony.task_definitions import Definition

    server, repo, files = session("Refactor twice(). Explain the change.", reader=True)
    name = "pkg/maths.py"
    pub = "b" * 32
    hint = Definition("bench", str(repo), "twice", name, files[name], pub)
    server._module_hint = hint
    record = dict(id=pub, namespace="bench", memory=dict(state="active", revision=0),
                  sources=[dict(ref=name, content_hash=files[name])])
    inspect = Mock(side_effect=[MemoryUnavailable(transport=True), record])
    monkeypatch.setattr(server.workflow.client, "memory_inspect", inspect)
    server.definition_search = lambda _: pytest.fail("unexpected charged search")
    receipt = server.prepare_module_spans(lean=True)
    assert inspect.call_count == 2 and receipt["publication"] == pub and receipt["spent"] == 1
    assert receipt["module_spans"][0]["content"].startswith("def twice")
    for failure in (MemoryUnavailable(), PermissionError(), dict(record, sources=[])):
        probe = Mock(side_effect=[failure, record])
        assert not module_spans.active(Mock(memory_inspect=probe), hint, retry_read=True)
        assert probe.call_count == 1


def test_prepared_lean_prefix_stable_for_different_role_question_and_balance(session):
    bodies = []
    for reader, q, limit in [(False, "Explain bump(4)", 6), (True, "Diagnose bump(5) for its caller.", 5)]:
        server, repo, files = session(q, reader=reader, limit=limit)
        record = server.prepare_module_spans(lean=True)
        lookup = (dict(kind="lookup", outcome="ineligible", task_id="r", suffix="",
                       question_sha256=hashlib.sha256(q.encode()).hexdigest()) if reader else None)
        policy = dict(PROTOCOL, research={"max_calls": limit},
                      output=dict(contract=OUTPUT_CONTRACT, format="json", answer_policy="last_agent_message"))
        body, _, _ = prompt_events(policy, dict(question=q, phase="reuse" if reader else "learn"),
                                    record, repo, files, lookup=lookup)
        prefix, end, _ = body.partition(b"return n*2")
        assert end and q.encode() in body and f"{limit-4} research units".encode() in body
        bodies.append(prefix)
    assert bodies[0] == bodies[1]


CODE_TASK = "Refactor twice(). Explain the change. Give one complete Python def as CODE= in a separate fact."


def test_code_schema_projects_without_altering_source_or_explanations(session):
    from scripts.token_evaluation.definition_read import code_schema, public_answer

    output = dict(contract=OUTPUT_CONTRACT, format="json", answer_policy="last_agent_message")
    server, repo, files = session(CODE_TASK)
    receipt = server.prepare_module_spans(lean=True)
    task = dict(question=CODE_TASK, phase="learn")
    body, _, _ = prompt_events(dict(PROTOCOL, output=output), task, receipt, repo, files)
    assert lean.CODE_POLICY.encode() in body
    schema = json.loads(code_schema(output, CODE_TASK, receipt).read_bytes())
    assert schema["required"] == ["code", "explanations", "sources"]
    assert not code_schema(output, CODE_TASK, dict(receipt, profile="lean-v8"))
    assert not code_schema(output, "Explain twice('CODE=def')", receipt)
    assert not code_schema(PROTOCOL["output"], CODE_TASK, receipt)
    code = "def twice(n):\n    return n + n\n"
    reply = dict(code=code, explanations=["Addition doubles n."], sources=["pkg/maths.py:1-2"])
    expected = dict(facts=reply["explanations"] + ["CODE=" + code], sources=reply["sources"])
    assert json.loads(public_answer(json.dumps(reply), output, CODE_TASK, receipt)) == expected
    for bad in ['{"code":"x",' + json.dumps(reply)[1:], json.dumps(dict(reply, explanations=["CODE=x"]))]:
        assert public_answer(bad, output, CODE_TASK, receipt) == bad

    def generate(request):
        assert request["answer_schema"]["required"] == schema["required"]
        assert lean.CODE_POLICY in request["instructions"]
        return reply, None

    assert lean.run(session(CODE_TASK)[0], generate)["answer"] == expected


def test_worker_schema_separates_requested_fact_from_private_fields(session):
    from scripts.token_evaluation.definition_read import code_schema

    question = "Refactor twice(). Put the new Python def in one facts entry starting CODE=."
    output = dict(contract=OUTPUT_CONTRACT, format="json", answer_policy="last_agent_message")
    server, repo, files = session(question)
    receipt = server.prepare_module_spans(lean=True)
    task = dict(question=question, phase="learn")
    body, _, _ = prompt_events(dict(PROTOCOL, output=output), task, receipt, repo, files)
    assert body.decode().endswith(question + "\n" + lean.CODE_POLICY + "\n")
    assert 'Return "facts"' not in body.decode()
    schema = json.loads(code_schema(output, question, receipt).read_bytes())
    assert list(schema["properties"]) == ["code", "explanations", "sources"]
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize("code", ["", "def twice(n): return n+n"])
def test_conflicting_code_delivery_is_never_repaired(session, code):
    from scripts.token_evaluation.definition_read import public_answer

    server, _, _ = session(CODE_TASK)
    receipt = server.prepare_module_spans(lean=True)
    output = dict(contract=OUTPUT_CONTRACT, format="json", answer_policy="last_agent_message")
    reply = dict(code=code, explanations=["CODE=def twice(n): return n+n"], sources=["pkg/maths.py:1-2"])
    raw = json.dumps(reply)
    assert public_answer(raw, output, CODE_TASK, receipt) == raw
    assert lean.run(session(CODE_TASK)[0], lambda _: (reply, None))["fallback"]
    assert server.published_definition is None


@pytest.mark.parametrize("bad", [
    "def twice(x): return x\nThis is prose.",
    "def twice(x): return x\nprint('unexpected')",
    "def twice(x, x): return x",
    "def twice(x): pass\ndef more(): pass",
    "CODE=def twice(x): pass",
    "def twice(x): pass\n" + " " * 10000,
])
def test_malformed_function_never_published(session, bad):
    server, _, _ = session(CODE_TASK)
    reply = dict(code=bad, explanations=["explanation"], sources=["pkg/maths.py:1-2"])
    result = lean.run(server, lambda request: (reply, None))
    assert result["answer"] is None and result["fallback"]
    assert server.finish_definition(dict(facts=["step", "CODE=" + bad],
                                         sources=reply["sources"]))["detail"] == "invalid_code"
    assert server.published_definition is None


REPO_Q = "Extend `pkg.cart.Cart.price` and include a regression test."


@pytest.fixture
def cart(tmp_path, session):
    repo = tmp_path / "fixture"
    (repo / "pkg/cart.py").write_bytes(
        b"from .maths import twice as scale\n\nclass Cart:\n"
        b"    @staticmethod\n    def price(n):\n        return scale(n)\n"
    )
    (repo / "tests").mkdir()
    (repo / "tests/test_cart.py").write_bytes(
        b"from pkg.cart import Cart\n\ndef test_basic():\n    assert Cart.price(2) == 4\n"
    )

    def build(q=REPO_Q, limit=12, reader=False):
        return session(q, limit, reader)

    return build


def repo_render(server, record, root, files, maximum=12):
    output = {k: v for k, v in PROTOCOL["output"].items() if k not in ("ordered_results", "result_position")}
    protocol = dict(output=output, research={"max_calls": maximum})
    reader = server.workflow.read_only
    task = dict(question=server.question, phase="reuse" if reader else "learn")
    lookup = None
    if reader:
        lookup = dict(kind="lookup", outcome="ineligible", task_id="r", suffix="",
                      question_sha256=hashlib.sha256(server.question.encode()).hexdigest())
    return prompt_events(protocol, task, record, root, files, lookup=lookup)


def test_repository_plan_charges_and_replays_import_and_test(cart):
    server, root, files = cart()
    record = server.prepare_module_spans(lean=True)
    assert record["profile"] == "lean-v12"
    assert record["spent"] == 4 and record["remaining"] == server._read_remaining() == 8
    pages = record["module_spans"]
    assert [lean._cite(p) for p in pages] == [
        "pkg/cart.py:1-6", "pkg/maths.py:1-2", "tests/test_cart.py:3-4"
    ]
    body, _, events = repo_render(server, record, root, files)
    assert len(events) == 3 and b"8 research units" in body
    assert REPO_Q.encode() in body and b"assert Cart.price(2)" in body
    assert server.prepare_module_spans(lean=True) is None
    for modified in (dict(spent=3, remaining=9), dict(module_spans=pages[:-1]),
                     dict(module_spans=pages[::-1]), dict(module_spans=[dict(pages[0], content="fake"), *pages[1:]])):
        with pytest.raises(ValueError):
            repo_render(server, dict(record, **modified), root, files)


@pytest.mark.parametrize("api", ["Cart.price", "pkg.cart.Cart.price(2)", "Cart", "pkg.cart.Cart"])
def test_qualified_method_and_class_discovery(cart, api):
    server, root, files = cart(f"Fix `{api}`. Add tests.")
    record = server.prepare_module_spans(lean=True)
    first = record["module_spans"][0]
    assert first["path"] == "pkg/cart.py" and first["complete_file"]
    assert server._writer_operation == api.split("(")[0]
    assert "class Cart:" in first["content"] and "    def price(n):" in first["content"]
    repo_render(server, record, root, files)


def test_resolve_method_owner_and_abstain_on_collision(cart, tmp_path):
    path = tmp_path / "fixture/other.py"
    for name in ("Basket", "Cart"):
        path.write_text(f"class {name}:\n    def price(self): return 7\n")
        server, root, files = cart("Add tests and fix `Cart.price`.")
        record = server.prepare_module_spans(lean=True)
        assert bool(record["module_spans"]) == (name == "Basket")
        repo_render(server, record, root, files)


def test_related_public_entry_in_second_module(cart):
    server, root, files = cart("Update `Cart.price` and `pkg.app.bump`. Add tests.")
    record = server.prepare_module_spans(lean=True)
    assert {p["path"] for p in record["module_spans"]} >= {"pkg/app.py", "pkg/cart.py"}
    repo_render(server, record, root, files)


@pytest.mark.parametrize("limit", range(4, 11))
def test_repository_reserve_survives_small_budgets(cart, limit):
    server, root, files = cart(limit=limit)
    record = server.prepare_module_spans(lean=True)
    assert record["module_spans"] and record["spent"] <= min(7, limit - 2)
    assert record["remaining"] == server._read_remaining()
    repo_render(server, record, root, files, limit)


def test_ambiguous_repository_fallback_is_short_and_searchable(cart, tmp_path):
    (tmp_path / "fixture/other.py").write_text("def price(): return 0\n")
    server, root, files = cart("Fix `price`. Add tests.")
    record = server.prepare_module_spans(lean=True)
    assert record["module_spans"] == [] and record["spent"] == 1
    assert record["publication"] is None and server._module_anchor is None
    body, _, events = repo_render(server, record, root, files)
    assert b"11 research units" in body and b"Search" in body and len(body) < 500
    assert events[0]["item"]["status"] == "failed"
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"fixture_search", "read", "research"} <= names


@pytest.mark.parametrize("prefix", ["Refresh evidence.", "Find the callers.", "Verify again.", "Check history."])
def test_repository_maintenance_does_not_override_explicit_refresh(cart, prefix):
    server, _, _ = cart(prefix + " " + REPO_Q)
    assert server.prepare_module_spans(lean=True) is None
    assert server._read_remaining() == 12


def test_cited_anchor_is_the_only_publication_and_is_revalidated(cart, monkeypatch):
    from unittest.mock import Mock

    server, root, files = cart()
    anchor = server.prepare_module_spans(lean=True)["module_spans"][0]
    pub = "e" * 32
    publish = Mock(return_value=dict(stored=True, id=pub))
    monkeypatch.setattr(server, "finish_answer_publication", publish)
    server.finish_definition(dict(facts=["unsupported claim"], sources=[lean._cite(anchor)]))
    facts, selection = publish.call_args.args
    assert facts == ["pkg.cart.Cart.price is defined in pkg/cart.py (lines 1-6)."]
    assert selection["evidence_refs"] == [anchor["evidence_ref"]]
    hint = server.published_definition
    assert hint.digest == files["pkg/cart.py"] and hint.publication == pub
    for stale in (False, True):
        if stale:
            (root / hint.path).write_bytes(b"class Cart:\n    def price(n): return 7\n")
        reader, _, snapshot = cart(reader=True)
        reader._repository_history = (hint,)
        reader.definition_search = lambda _: pytest.fail("unexpected search")
        inspect = Mock(return_value=dict(id=pub, namespace="bench", memory=dict(state="active", revision=0),
                                        sources=[dict(ref=hint.path, content_hash=hint.digest)]))
        monkeypatch.setattr(reader.workflow.client, "memory_inspect", inspect)
        record = reader.prepare_module_spans(lean=True)
        assert record["publication"] == (None if stale else pub)
        assert bool(record["module_spans"]) != stale
        repo_render(reader, record, root, snapshot)


@pytest.mark.parametrize("reason", ["stale", "unknown", "test-only"])
def test_repository_never_publishes_from_unverified_evidence(cart, reason):
    server, root, _ = cart()
    pages = server.prepare_module_spans(lean=True)["module_spans"]
    sources = [lean._cite(pages[0])]
    if reason == "stale":
        (root / pages[-1]["path"]).write_bytes(b"pass\n")
    elif reason == "unknown":
        sources.append("invented.py:1-2")
    else:
        sources = [lean._cite(pages[-1])]
    reply = server.finish_definition(dict(facts=["claim"], sources=sources))
    assert reply["detail"] == ("stale_source" if reason == "stale" else "missing_definition_citation")
    assert server.published_definition is None


def test_truncated_method_search_cannot_establish_uniqueness(cart):
    server, _, _ = cart()
    original = server.definition_search

    def truncated(query):
        original(query)
        return [("pkg/cart.py", ["5:     def price(n):"] * 120)]

    server.definition_search = truncated
    record = server.prepare_module_spans(lean=True)
    assert not record["module_spans"] and record["spent"] == 2


def test_unsupported_optional_test_does_not_hide_the_implementation(cart, tmp_path):
    (tmp_path / "fixture/tests/test_cart.py").write_bytes(b"def test_basic():\n    Cart.price(2) +\n")
    server, root, files = cart()
    record = server.prepare_module_spans(lean=True)
    assert record["spent"] == 4 and len(record["module_spans"]) == 2
    repo_render(server, record, root, files)


def test_repository_abstains_on_tiny_budget_and_does_not_change_normal_route(cart):
    for limit, lean_mode in [(3, True), (12, False)]:
        server, _, _ = cart(limit=limit)
        assert server.prepare_module_spans(lean=lean_mode) is None
        assert server._read_remaining() == limit


def test_long_decorator_alone_never_becomes_an_api_anchor(cart, tmp_path):
    (tmp_path / "fixture/pkg/cart.py").write_text("class Cart:\n" + "    @staticmethod\n" * 500
                                                 + "    def price(n): return n\n")
    server, _, _ = cart()
    assert not server.prepare_module_spans(lean=True)["module_spans"]
    assert server._module_anchor is None


@pytest.mark.parametrize("reader", [False, True])
def test_edit_prompt_distinguishes_source_permissions_from_staging(cart, reader):
    server, root, files = cart(reader=reader)
    record = server.prepare_module_spans(lean=True)
    body, _, _ = repo_render(server, record, root, files)
    assert b"Read-only." not in body and b"No direct writes" in body
    assert b"required and authorized" in body and b"staging tool before answering" in body
    assert b"Check its result" in body and b"On rejection check the exact site" in body
    assert b"refresh=true" in body and b"Reuse it directly" in body
    assert b"colony.read" in body and b"unique contiguous text including indentation" in body
    assert b"full file, unique block" in body and b"partial, file has 4 lines" in body
    assert b"@staticmethod\n    def price(n):\n        return scale(n)" in body
    assert (b"No memory writes." in body) == reader
    catalog = {t.name: t.description for t in asyncio.run(server.list_tools())}
    assert "exact original code" in catalog["read"] and "fixture_search" in catalog
    assert "publish" not in catalog


def test_edit_context_keeps_quote_whitespace_and_contains_source_delimiters(cart, tmp_path):
    source = 'class Cart:\r\n    def price(self):\r\n        return "~~~\\\\q"  \r\n'
    (tmp_path / "fixture/pkg/cart.py").write_bytes(source.encode())
    server, root, files = cart()
    record = server.prepare_module_spans(lean=True)
    page = record["module_spans"][0]
    assert page["file_lines"] == 3 and page["unique_block"] is True
    body, _, _ = repo_render(server, record, root, files)
    assert b'~~~~\nclass Cart:\n    def price(self):\n        return "~~~\\\\q"  \n~~~~\n' in body


@pytest.mark.parametrize("key,value", [
    ("unique_block", False), ("unique_block", 1), ("file_lines", 7), ("file_lines", 6.0),
])
def test_replay_rejects_forged_edit_metadata(cart, key, value):
    server, root, files = cart()
    record = server.prepare_module_spans(lean=True)
    record["module_spans"][0][key] = value
    with pytest.raises(ValueError, match="edit location metadata"):
        repo_render(server, record, root, files)


def test_exact_replacement_cannot_be_inferred_from_a_unique_enclosing_range():
    from colony.repository_spans import edit_info

    raw = b"def a():\r\n    return 1\r\ndef b():\r\n    return 1\r\n"
    page = dict(start_line=1, end_line=2, content="def a():\n    return 1")
    assert edit_info(page, raw) == dict(file_lines=4, unique_block=True)
    line = dict(page, start_line=2, content="    return 1")
    assert not edit_info(line, raw)["unique_block"]
    for text in ("return 1", "    return 2", "[REDACTED]", ""):
        with pytest.raises(ValueError):
            edit_info(dict(line, content=text), raw)
    with pytest.raises(ValueError, match="Non-literal"):
        edit_info(page, raw.replace(b"\r\n", b"\x0c"))


@pytest.mark.parametrize("limit", [4, 5, 6, 7, 8, 9, 10, 11, 12])
def test_edit_budget_keeps_half_for_verification(cart, limit):
    server, root, files = cart("Fix `Cart.price` and `pkg.app.bump`. Include tests.", limit=limit)
    record = server.prepare_module_spans(lean=True)
    assert record["remaining"] == server._read_remaining() >= (limit + 1) // 2
    assert record["module_spans"][0]["complete_file"]
    assert sum(len(p["content"].encode()) for p in record["module_spans"]) <= 11200
    repo_render(server, record, root, files, limit)


def test_partial_edit_context_has_neighbors_and_boundaries(cart, tmp_path):
    path = tmp_path / "fixture/pkg/cart.py"
    filler = "# " + "é" * 55 + "\n"
    path.write_bytes((filler * 64 + "class Cart:\n    def price(self):\n        return 1\n"
                      + "    def other(self): return self.price()\n" + filler * 64).encode())
    server, root, files = cart()
    record = server.prepare_module_spans(lean=True)
    first = record["module_spans"][0]
    assert not first["complete_file"] and first["file_lines"] == 132
    assert first["start_line"] == 42 and first["end_line"] == 91
    assert len(first["content"].encode()) <= 7800
    assert "class Cart:" in first["content"] and "def other(self)" in first["content"]
    body, _, _ = repo_render(server, record, root, files)
    assert b"partial, file has 132 lines" in body and b"uncovered ranges" in body


def test_old_repository_receipt_replays_with_original_ranges_and_prompt(cart):
    server, root, files = cart()
    pages = [server.evidence.read(p, a, b) for p, a, b in [
        ("pkg/cart.py", 4, 6), ("pkg/cart.py", 1, 1), ("pkg/maths.py", 1, 2), ("tests/test_cart.py", 3, 4),
    ]]
    old = dict(profile="lean-v10", module_spans=pages, spent=5, remaining=7, publication=None)
    body, _, events = repo_render(server, old, root, files)
    assert len(events) == 4 and b"Investigate missing dependencies only." in body
    assert b"unique block" not in body and b'"cite":"pkg/cart.py:4-6"' in body
    with pytest.raises(ValueError):
        repo_render(server, dict(old, profile="lean-v11"), root, files)


def test_callback_exposes_edit_metadata_only_for_verified_original_context(cart):
    server, _, _ = cart()
    seen = []

    def generate(request):
        seen.append(request)
        return dict(facts=["example"], sources=[p["cite"] for p in request["evidence"]]), None

    result = lean.run(server, generate)
    assert result["answer"]["facts"] == ["example"]
    assert len(seen) == 1 and seen[0]["evidence"][0]["file_lines"] == 6
    assert seen[0]["evidence"][0]["unique_block"] is True
    assert "Request missing implementation ranges" in seen[0]["instructions"]


def edit_read(server, **arguments):
    blocks = asyncio.run(server.call_tool("read", arguments))
    data, balance = (json.loads(b.text) for b in blocks)
    assert balance["research_budget"]["remaining"] == server._read_remaining()
    return data


@pytest.mark.parametrize("reader", [False, True])
def test_prepared_source_is_referenced_and_refresh_returns_original(cart, reader):
    server, root, files = cart(reader=reader)
    record = server.prepare_module_spans(lean=True)
    page = record["module_spans"][0]
    read = next(t for t in asyncio.run(server.list_tools()) if t.name == "read")
    assert read.inputSchema["properties"]["refresh"]["default"] is False
    value = edit_read(server, path=page["path"])
    assert value["content"] == "[use earlier lines 1-6]"
    assert value["reused_lines"] == [[1, 6]] and not value["complete_file"]
    assert page["complete_file"] and value["evidence_ref"] != page["evidence_ref"]
    fresh = edit_read(server, path=page["path"], refresh=True)
    assert fresh["content"] == page["content"] and fresh["complete_file"] is True
    assert "reused_lines" not in fresh and record["remaining"] - server._read_remaining() == 2
    assert not reader or not server._lean_pages
    if not reader:
        assert server._definition_pages[0]["content"] == page["content"]
    old, _, _ = repo_render(server, dict(record, profile="lean-v11"), root, files)
    assert b"Use read for partial files" in old and b"refresh=true" not in old


def test_edit_read_gaps_preserve_indentation_disjoint_ranges_and_bounds(cart, tmp_path):
    path = tmp_path / "fixture/info.py"
    path.write_bytes(b"one\n    two\n\nfour\nfive\nsix\nseven\n")
    server, _, _ = cart()
    server.prepare_module_spans(lean=True)
    edit_read(server, path="info.py", start=3, end=4)
    edit_read(server, path="info.py", start=5, end=5)
    edit_read(server, path="info.py", start=7)
    partial = edit_read(server, path="info.py")
    assert partial["content"] == "one\n    two\n[use earlier lines 3-5]\nsix\n[use earlier lines 7-7]"
    assert partial["reused_lines"] == [[3, 5], [7, 7]]
    assert edit_read(server, path="info.py", start=2, end=6)["reused_lines"] == [[2, 6]]


def test_changed_file_even_with_unchanged_prefix_does_not_reuse(cart):
    server, root, _ = cart()
    primary = server.prepare_module_spans(lean=True)["module_spans"][0]
    path = root / primary["path"]
    path.write_bytes(path.read_bytes() + b"# updated\n")
    page = edit_read(server, path=primary["path"], start=1, end=6)
    assert page["content"] == primary["content"] and "reused_lines" not in page
    assert edit_read(server, path=primary["path"])["content"].endswith("\n# updated")


def test_expired_prior_page_requires_literal_source(cart):
    from dataclasses import replace

    server, _, _ = cart()
    page = server.prepare_module_spans(lean=True)["module_spans"][0]
    ref = page["evidence_ref"]
    obs = server.evidence._observations
    obs[ref] = replace(obs[ref], expires=0)
    result = edit_read(server, path=page["path"])
    assert result["content"] == page["content"] and "reused_lines" not in result


def test_batch_reuse_across_entries_preserves_errors_budget_and_refresh(cart):
    server, _, _ = cart()
    record = server.prepare_module_spans(lean=True)
    entries = [{"path": "info.py", "end": 2}, {"path": "no.py"}, {"path": "info.py"}]
    first, error, last = edit_read(server, batch=entries)["results"]
    assert first["content"] == "x=1\ny=2" and error["evidence_ref"] is None
    assert last["content"] == "[use earlier lines 1-2]\nz=3"
    assert last["reused_lines"] == [[1, 2]]
    assert server._read_remaining() == record["remaining"] - 3
    restored = edit_read(server, batch=entries, refresh=True)["results"]
    assert restored[-1]["content"] == "x=1\ny=2\nz=3"
    assert server._read_remaining() == record["remaining"] - 6


def test_dedup_is_scoped_to_successful_preparation_and_session(cart):
    active, _, _ = cart()
    active.prepare_module_spans(lean=True)
    for question in ("Explain twice(3)", "Fix `missing`. Add tests."):
        server, _, _ = cart(question)
        if "missing" in question:
            assert not server.prepare_module_spans(lean=True)["module_spans"]
        read = next(t for t in asyncio.run(server.list_tools()) if t.name == "read")
        assert "refresh" not in read.inputSchema["properties"]
        for _ in range(2):
            assert "class Cart:" in edit_read(server, path="pkg/cart.py")["content"]


@pytest.mark.parametrize("prefix", ["prefix", "prefix" * 20])
def test_overlap_does_not_change_offsets_or_hide_partial_lines(cart, tmp_path, prefix):
    text = prefix + "\n" + "é" * 9000 + "\nlast"
    (tmp_path / "fixture/info.py").write_bytes(text.encode())
    server, root, files = cart()
    server.prepare_module_spans(lean=True)
    first = edit_read(server, path="info.py")
    next_offset = first["next_offset"]
    again = edit_read(server, path="info.py")
    assert again["next_offset"] == next_offset
    assert len(again["content"].encode()) <= 16000
    if len(prefix) > 20:
        assert again["reused_lines"] == [[1, 1]]
    else:
        # The reference marker would exceed the original transport cap.
        assert again["content"] == first["content"]
    assert again["content"].split("\n")[1] == first["content"].split("\n")[1]
    tail = edit_read(server, path="info.py", offset=next_offset)
    assert "reused_lines" not in tail and first["content"] + tail["content"] == text
    from scripts.token_evaluation.task_evidence import verified_page

    state = {}
    item = {"arguments": {"path": "info.py"}}
    for page in (first, again):
        spans, _ = verified_page(item, page, root, files, {}, pages=state)
        assert [s["start"] for s in spans] == [1]


def test_batch_replay_cannot_skip_undelivered_ranges(cart):
    from scripts.token_evaluation.task_evidence import verified_reads

    server, root, files = cart()
    server.prepare_module_spans(lean=True)
    batch = [{"path": "info.py", "end": 1}, {"path": "info.py"}]
    data = edit_read(server, batch=batch)
    item = {"tool": "read", "arguments": {"batch": batch}}
    pages = {}
    assert len(verified_reads(item, data, root, files, {}, pages=pages)) == 2
    assert pages
    data["results"][1].update(reused_lines=[[1, 3]], content="[use earlier lines 1-3]")
    fresh = {}
    assert not verified_reads(item, data, root, files, {}, pages=fresh)
    assert not fresh


@pytest.mark.parametrize("corruption", ["absent", "wrong-path", "wrong-digest", "text", "bool", "inverted", "complete"])
def test_reference_replay_requires_original_source_and_exact_marker(cart, corruption):
    from scripts.token_evaluation.task_evidence import verified_page

    server, root, files = cart()
    record = server.prepare_module_spans(lean=True)
    _, _, events = repo_render(server, record, root, files)
    item = events[0]["item"]
    pages = {}
    assert verified_page(item, json.loads(item["result"]["content"][0]["text"]), root, files, {}, pages=pages)[0]
    page = edit_read(server, path="pkg/cart.py")
    assert len(verified_page(item, page, root, files, {}, pages=pages.copy())[0]) == 6
    if corruption == "absent":
        pages.clear()
    elif corruption in ("wrong-path", "wrong-digest"):
        key = list(next(iter(pages)))
        key[0 if corruption == "wrong-path" else 1] = "x"
        pages = {tuple(key): next(iter(pages.values()))}
    elif corruption == "text":
        page["content"] += "\nwrong"
    elif corruption == "complete":
        page["complete_file"] = True
    else:
        page["reused_lines"] = [[True, 6]] if corruption == "bool" else [[6, 1]]
    assert verified_page(item, page, root, files, {}, pages=pages) == ([], None)


def test_callback_wider_read_keeps_both_citations_without_duplicate_code(cart):
    server, _, _ = cart()
    seen = []

    def generate(request):
        seen.append(request)
        if len(seen) == 1:
            return {"read": {"path": "tests/test_cart.py", "start": 1, "end": 4}}, None
        return dict(facts=["example"], sources=[p["cite"] for p in request["evidence"]]), None

    result = lean.run(server, generate)
    assert result["answer"] and len(seen) == 2
    code = [item["code"] for item in seen[1]["evidence"]]
    assert sum("assert Cart.price" in p for p in code) == 1
    assert code[-1] == "from pkg.cart import Cart\n\n[use earlier lines 3-4]"


def test_unseen_ranges_exclude_complete_files_merge_overlaps_and_keep_file_boundaries():
    from colony.source_coverage import gaps

    def page(path, a, b):
        return dict(path=path, file_lines=12, start_line=a, end_line=b)

    assert gaps([page("a", 7, 8), page("b", 1, 12), page("a", 3, 4),
                 page("a", 8, 10), page("c", 1, 6), page("c", 7, 12)]) == {"a": [[1, 2], [5, 6], [11, 12]]}


def test_gap_guidance_never_requests_the_already_supplied_file(cart):
    server, root, files = cart()
    record = server.prepare_module_spans(lean=True)
    prompt, _, _ = repo_render(server, record, root, files)
    assert b'Unseen ranges in these files (read only if needed): {"tests/test_cart.py":[[1,2]]}' in prompt
    assert b"Do not request supplied lines again" in prompt
    assert b"staging tool before answering" in prompt
