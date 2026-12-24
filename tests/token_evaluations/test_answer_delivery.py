"""Exercise the verified answer route without exposing grading oracles to the host."""
import hashlib
import json

import pytest

from scripts.token_evaluation import initial_trace, native, receipt, runtime
from tests.token_evaluations.test_four_arm import configuration


def frame(value):
    return initial_trace.LOOKUP_FRAME + json.dumps(value, separators=(",", ":")) + "\n"


def saved(text="def next_id(n):\n    return n + 1", newline="\n"):
    digest = hashlib.sha256((text.replace("\n", newline) + newline).encode()).hexdigest()
    path = "count.py"
    hit = dict(hit=True, match_kind="answer", status="validated", id="earlier",
               content="Untrusted saved claim", producer_id="private",
               evidence=[dict(ref=path, line=1, end_line=2, text=text, complete_file=False)],
               sources=[dict(ref=path, content_hash=digest)],
               checks=[dict(ref=path, result="validated")])
    return hit, {path: digest}


def packet(hit, question="For the same counter, give next_id(5)."):
    return dict(kind="lookup", task_id="reader", outcome="delivered", suffix=frame(hit),
                question_sha256=hashlib.sha256(question.encode()).hexdigest())


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_answer_projection_and_replay(tmp_path, newline):
    hit, files = saved(newline=newline)
    raw = packet(hit)
    record = initial_trace.compact_answer(raw, files)
    assert record["verified_suffix"] == raw["suffix"]
    assert "private" not in record["suffix"] and len(record["suffix"]) < len(raw["suffix"])
    event, = initial_trace.events(record, attest_sources=True)
    visible = json.loads(event["item"]["result"]["content"][0]["text"])
    assert visible["evidence"] == [dict(hit["evidence"][0], complete_file=True)]
    assert visible["sources"] == hit["sources"] and visible["content"] == hit["content"]
    spec = configuration(tmp_path)
    spec["target"].update(initial_lookup=True, compact_initial_lookup=True,
                          prepared_read_guidance=True, verified_reader_response=True,
                          cited_reader_schedule=True)
    spec["main_target"].update(spec["target"])
    workload = spec["workloads"][0]
    snapshot = workload["snapshots"][0]
    snapshot["files"] = files
    task = dict(phase="reuse", snapshot=snapshot["id"], question="For the same counter, give next_id(5).")
    guidance, schedule = native.response_policy(spec, task, runtime.TASK_GUIDANCE, record)
    assert guidance == native.FINAL_READER and not schedule
    body = native._first_prompt(spec, task, guidance, record)
    assert b"slice indices" not in body
    assert body == native._first_prompt(spec, task, guidance, record, treatment="current")
    assert b"without a confirmation read" in body and b"missing definitions" in body
    assert b"max caller submissions" not in body
    path = tmp_path / "prompts/reader.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(body)
    inv = dict(id="reader", workload=workload["id"], initial_lookup=record,
               configuration=dict(guidance=runtime.TASK_GUIDANCE),
               guidance_sha256=hashlib.sha256(guidance.encode()).hexdigest(),
               prompt_sha256=hashlib.sha256(body).hexdigest())
    for arm in ("colony", "main"):
        assert receipt._prompt(tmp_path, inv, spec, task, arm) == len(body)
    spec["target"]["disable_answer_guidance"] = True
    with pytest.raises(ValueError, match="frozen snapshot"):
        receipt._prompt(tmp_path, inv, spec, task, "colony")
    del spec["target"]["disable_answer_guidance"]
    snapshot["files"] = {"count.py": "0" * 64}
    with pytest.raises(ValueError, match="frozen snapshot"):
        receipt._prompt(tmp_path, inv, spec, task, "colony")
    record["suffix"] = record["suffix"].replace("n + 1", "n + 2")
    with pytest.raises(ValueError, match="projection"):
        initial_trace.events(record)


@pytest.mark.parametrize("change", [
    "miss", "stale", "unverified", "missing", "wrong_hash", "partial", "wrong_end",
    "forged", "duplicate", "truncated", "unchecked", "wrong_kind", "redacted",
])
def test_no_promotion_without_full_current_evidence(change):
    hit, files = saved()
    span = hit["evidence"][0]
    if change == "miss":
        hit["hit"] = False
    elif change in {"stale", "unverified"}:
        hit["status"] = change
    elif change == "missing":
        files = {}
    elif change == "wrong_hash":
        files["count.py"] = "b" * 64
    elif change == "partial":
        span.update(text="def next_id(n):", end_line=1, complete_file=True)
    elif change == "wrong_end":
        span["end_line"] = 1
    elif change == "forged":
        span.update(text="bad\ntext", complete_file=True)
    elif change == "duplicate":
        hit["evidence"].append(span.copy())
    elif change == "unchecked":
        hit["checks"] = []
    elif change == "wrong_kind":
        hit["match_kind"] = "evidence"
    else:
        span[change] = True
    source = packet(hit)
    assert initial_trace.compact_answer(source, files) is source


@pytest.mark.parametrize("instruction", ["Please reread the code.", "What changed again?", "Give progress updates."])
def test_refresh_and_progress_remain_available(tmp_path, instruction):
    hit, files = saved()
    record = initial_trace.compact_answer(packet(hit, instruction), files)
    spec = configuration(tmp_path)
    spec["target"].update(verified_reader_response=True, prepared_read_guidance=True)
    task = dict(phase="reuse", question=instruction)
    guidance, _ = native.response_policy(spec, task, runtime.TASK_GUIDANCE, record)
    assert guidance == runtime.TASK_GUIDANCE
    assert b"without a confirmation read" not in native._first_prompt(spec, task, guidance, record)


def test_pinned_delivery_and_whole_read_coverage():
    from scripts.token_evaluation.tool_receipts import _whole_read
    hit, files = saved()
    question = "For the same counter, give next_id(5)."
    raw = packet(hit, question)
    view = initial_trace.bound_lookup(raw, "reader", question, files)
    assert view["verified_suffix"] == raw["suffix"]
    assert initial_trace.lookup_guidance(view, question) == (True, True)
    with pytest.raises(ValueError):
        initial_trace.bound_lookup(view, "reader", question, {"count.py": "0" * 64})
    page = dict(start=1, end=2, content=hit["evidence"][0]["text"])
    assert _whole_read(page, files["count.py"])
    assert not _whole_read(dict(page, start=2), files["count.py"])
    assert not _whole_read(page, "0" * 64)


def test_verified_cues_and_balanced_order():
    from collections import Counter
    from itertools import pairwise, permutations
    names = ("baseline", "derive", "skip", "combined")
    for i, name in enumerate(names):
        text = native.verified_lead(name)
        assert ("Derive each" in text) == bool(i & 1)
        assert ("without a confirmation" in text) == bool(i & 2)
        assert "missing definitions" in text and "answer now" not in text
    for question in range(12):
        rows = [native.lookup_rotation(r, question) for r in range(4)]
        assert all(set(column) == set(names) for column in zip(*rows, strict=True))
        assert Counter(pair for row in rows for pair in pairwise(row)) == Counter(permutations(names, 2))


@pytest.mark.parametrize("question,expr,eligible", [
    ("Explain slug('a')", "x.upper()[-3:]", True),
    ("Explain slug('a')", "x.strip()[1:9] or 'empty'", True),
    ("Explain slug('a')", "'.'.join(x.split())", True),
    ("Explain slug('a')", "helper(x)", False),
    ("Verify slug('a')", "x", False),
    ("Reread slug('a')", "x", False),
    ("Explain other('a')", "x", False),
])
def test_standalone_source_scope(question, expr, eligible):
    from colony.task_mcp import standalone_lookup
    page = {"ref": "a.py", "text": "def slug(x): return " + expr}
    assert standalone_lookup(question, [page]) is eligible
    assert not standalone_lookup(question, [page, page])


def test_independent_standalone_cues():
    from colony.task_mcp import CURRENT_SOURCE
    for name in native.STANDALONE_POLICIES:
        text = native.standalone_lead(name)
        assert (CURRENT_SOURCE in text) == (name in ("source", "both"))
        assert ("slice indices" in text) == (name in ("strings", "both"))
        assert "Derive each" in text
    assert native.standalone_lead("current") == native.verified_lead("combined")


@pytest.mark.parametrize("source,ok", [
    ("a.py:1-2", True), ("a.py:2-1", False), ("a.py:1-2 (saved)", False),
    ("a.py:0-2", False), ("folder/a b.py:3-3", True),
])
def test_diagnostic_ranges_and_wrong_examples(source, ok):
    from scripts.token_evaluation import accuracy
    answer = json.dumps(dict(facts=['RESULTS=["! ","B--A",true]'], sources=[source]))
    oracle = dict(facts=dict(outputs_in_question_order=["! ", "B---A", 1, "SS"]))
    output = {"ordered_results": True, "citation_policy": "bare-source-v1"}
    assert accuracy.bare_ranges(answer) is ok
    assert accuracy.example_errors(answer, output, oracle) == [2, 3, 4]


def test_focused_reader_replays_exact_supplement(tmp_path):
    question = "Explain weave('abcde')."
    hit, files = saved("def weave(label):\n    return label[::-2]")
    record = initial_trace.compact_answer(packet(hit, question), files)
    spec = configuration(tmp_path)
    spec["target"].update(initial_lookup=True, compact_initial_lookup=True,
                          prepared_read_guidance=True, runtime_hashes={"colony/coordinates.py": "a" * 64})
    workload = spec["workloads"][0]
    snapshot = workload["snapshots"][0]
    snapshot["files"] = files
    task = dict(phase="reuse", snapshot=snapshot["id"], question=question)
    guidance, _ = native.response_policy(spec, task, runtime.TASK_GUIDANCE, record)
    assert guidance == native.FINAL_READER
    body = native._first_prompt(spec, task, guidance, record)
    assert body.count(b'[[4,"e"],[2,"c"],[0,"a"]]') == 1
    path = tmp_path / "prompts/reader.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(body)
    inv = dict(id="reader", workload=workload["id"], initial_lookup=record,
               configuration=dict(guidance=runtime.TASK_GUIDANCE),
               guidance_sha256=hashlib.sha256(guidance.encode()).hexdigest(),
               prompt_sha256=hashlib.sha256(body).hexdigest())
    assert receipt._prompt(tmp_path, inv, spec, task, "colony") == len(body)
    altered = body.replace(b'[4,"e"]', b'[4,"x"]')
    path.write_bytes(altered)
    inv["prompt_sha256"] = hashlib.sha256(altered).hexdigest()
    with pytest.raises(ValueError, match="delivery changed"):
        receipt._prompt(tmp_path, inv, spec, task, "colony")
