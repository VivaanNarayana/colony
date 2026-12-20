"""Regression controls for separately scored ordered results and procedural evidence."""
import hashlib
import json
from collections import Counter

import pytest

from scripts.token_evaluation import (
    accuracy,
    native,
    order_diagnostic,
    output,
    quality,
    tool_receipts,
)
from tests.token_evaluations.test_accuracy import configuration
from tests.token_evaluations.test_agent_quality import judgments, set_verdict
from tests.token_evaluations.test_review_receipts import call, final, project

ORACLE = {"facts": {"outputs_in_question_order": [0, 2]}, "evidence_policy": {"kind": "support"}}


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def sample():
    task = dict(question="What do these calls return?", snapshot="v1", oracle=ORACLE,
                rubric=dict.fromkeys(("complete", "correct", "grounded"), "Check against current files"))
    sources = [dict(path="rule.py", content="return 0", sha256=sha("return 0"))]
    return task, sources


def answer(facts):
    return json.dumps(dict(facts=facts, sources=["rule.py:1"]))


def test_balanced_schedule():
    schedule = order_diagnostic.schedule(list(range(12)))
    assert len(set(schedule)) == 48
    assert set(Counter((i % 4, c) for i, (_, c) in enumerate(schedule)).values()) == {3}
    assert set(Counter((a, b) for (k, a), (j, b) in zip(schedule, schedule[1:], strict=False) if k == j).values()) == {3}
    with pytest.raises(ValueError):
        order_diagnostic.schedule([0] * 12)


@pytest.mark.parametrize("pos", ["first", "last"])
def test_blinded_order_does_not_repair_submission(tmp_path, pos):
    task, sources = sample()
    prompt = order_diagnostic.prompt(task, sources, pos)
    assert pos + " fact text" in prompt and "outputs_in_question_order" not in prompt
    cfg = configuration(tmp_path)
    cfg["output"] = order_diagnostic.policy(pos)
    for writer in [True, False]:
        text = native._prompt(cfg, dict(task, phase="learn", expected_use="optional"), "", terminal_writer=writer)
        assert pos + " fact text" in text and text.count("RESULTS=") == 1
    facts = ["RESULTS=[0,2]", "Both outputs are shown"]
    first, last = answer(facts), answer(facts[::-1])
    public = [order_diagnostic.subject("a", "a"*64, task, sources, last)]
    assert public[0] == order_diagnostic.subject("a", "a"*64, task, sources, first)
    reviews = judgments(public)
    original = {"a": (last, pos, sha(last))}
    score = order_diagnostic.score(public, reviews, original)["a"]
    assert score["successful"] == (pos == "last")
    with pytest.raises(ValueError, match="Raw answer"):
        order_diagnostic.score(public, reviews, {"a": (first, pos, sha(last))})
    sources[0]["content"] = "stale"
    with pytest.raises(ValueError, match="changed"):
        order_diagnostic.prompt(task, sources, pos)


def test_blocked_matching_array_requires_review_only_for_a_contradictory_claim():
    public = [order_diagnostic.subject("a", "a"*64, *sample(), answer(["RESULTS=[0,2]", "False prose"]))]
    advice = judgments(public)
    pair = [review["cases"][0] for review in advice["reviews"]]
    for c in pair:
        set_verdict(c, "correct", "failed")
        c["findings"][c["judgments"]["correct"]["evidence"][0]]["dispute"] = "explanation"
        c["judgments"]["correct"]["rationale"] = "The RESULTS array disagrees with the explanation, which is wrong."
    quality.validate_reviews(public, advice)
    assert quality.assess(public[0]["answer"], public[0]["output"], pair, oracle=ORACLE)["quality_state"] == "failed"
    pair[0]["judgments"]["correct"]["rationale"] = "Required RESULTS array disagrees with current evaluation: expected [0, 2]."
    quality.validate_reviews(public, advice)  # Prose alone does not classify the dispute.
    concern = pair[0]["findings"][pair[0]["judgments"]["correct"]["evidence"][0]]
    concern["dispute"] = {"actual": [0, 2], "expected": [5, 5]}
    with pytest.raises(ValueError, match="Blinded adjudication required"):
        quality.validate_reviews(public, advice)


def test_strict_last_result():
    conf = order_diagnostic.policy("last")
    for value in (answer(["RESULTS=[0,2]", "explanation"]), "{}", "bad",
                  answer(["earlier RESULTS=[0,2]", "RESULTS=[0,2]"])):
        assert accuracy.ordered_result(value, conf, ORACLE) == "invalid"
    assert accuracy.ordered_result(answer(["Both values are 0 and 2", "RESULTS=[2,0]"]), conf, ORACLE) == "mismatch"
    with pytest.raises(ValueError):
        output.validate_output(dict(conf, result_position="middle"))


@pytest.mark.parametrize("key,expected", [("a"*32, "match"), ("b"*32, "mismatch"), (None, "unknown")])
def test_vat_publication_id_private_check(key, expected):
    message = final()
    message["item"]["text"] = "Publication ID " + "a"*32
    item = call("colony.publish", {"content": "rule", "applicability": "here"}, {"stored": True, "id": key})
    receipt = tool_receipts.collect([item, message], {})
    tool_receipts.validate(receipt["tool_receipts"], receipt["tool_receipt_limits"], {})
    assert receipt["tool_receipts"][0]["outcome"]["publication_id_check"] == expected
    assert "a"*32 not in json.dumps(receipt) + tool_receipts.mask_publication_ids(message["item"]["text"])
    assert tool_receipts.collect([message, item], {})["tool_receipts"] == []
    message["item"]["text"] += " and trail ID " + "c"*32
    assert tool_receipts.collect([item, message], {})["tool_receipts"][0]["outcome"]["publication_id_check"] == "unknown"


@pytest.mark.parametrize("flag", [True, False, "true", None])
def test_storm_observed_boolean_only(flag):
    page = dict(path="berth.py", start_line=1, end_line=2, complete_file=flag)
    value = project([call("colony.read", {"path": "berth.py"}, page)], {"berth.py": "a"*64})
    outcome = value["tool_receipts"][0]["outcome"]
    if type(flag) is bool:
        assert outcome["complete_file"] is flag
    else:
        assert "complete_file" not in outcome
