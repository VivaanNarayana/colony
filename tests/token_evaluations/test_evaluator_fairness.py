"""Counterfactual parity checks using frozen source bytes and synthetic review pairs."""
import json
from collections import Counter
from itertools import permutations

import pytest

from scripts.token_evaluation import evidence, order_diagnostic, protocol, quality, report
from scripts.token_evaluation import tool_receipts as receipts
from tests.token_evaluations.test_agent_quality import judgments, set_verdict
from tests.token_evaluations.test_evidence import call, trace  # noqa: F401
from tests.token_evaluations.test_order_diagnostic import answer, sample, sha


def message(text):
    return {"type": "item.completed", "item": {"type": "agent_message", "text": text}}


@pytest.mark.parametrize("position", ["first", "last"])
@pytest.mark.parametrize("state", ["passed", "failed", "unresolved"])
def test_same_source_and_result_receive_identical_grades(tmp_path, position, state):
    value = ["RESULTS=", "record (id: " + "a"*32 + ")", "publication ID " + "b"*32,
             ["evidence ref " + "x"*24, "RESULTS=[42]"]]
    source = "value = " + repr(value)
    files = {"rule.py": sha(source)}
    root = tmp_path / "workspaces/no_colony/w/v1"
    root.mkdir(parents=True)
    (root/"rule.py").write_bytes(source.encode())
    (tmp_path/"logs").mkdir()
    (tmp_path/"control").mkdir()
    task, _ = sample()
    task.update(id="q", question="What is value?")
    task["oracle"] = dict(facts=dict(outputs_in_question_order=value), evidence_policy={"kind": "support"})
    output = order_diagnostic.policy(position)
    manifest = dict(output=output, quality_review=quality.review_policy(), workloads=[
        dict(id="w", tasks=[task], snapshots=[dict(id="v1", files=files)])])
    result = "RESULTS= " + json.dumps(value if state != "failed" else value[::-1])
    prose = "Literal RESULTS= marker. Published with ID " + "c"*32
    raw = answer([result, prose] if position == "first" else [prose, result])
    public = []
    for i, arm in enumerate(protocol.FOUR_ARMS):
        args = dict(path="rule.py")
        if arm == "no_colony":
            event = call("repository", "fixture_read", args,
                         dict(**args, sha256=sha(source), start=1, end=1, content=source))
        else:
            event = call("colony", "read", args, dict(**args, start_line=1, end_line=1,
                         content=source, complete_file=True, evidence_ref="x"*24))
        logs = [event, message(raw)]
        (tmp_path/"logs"/arm).write_text("\n".join(map(json.dumps, logs)))
        with (tmp_path/"control/attempts.jsonl").open("a") as journal:
            print(json.dumps(dict(id=arm, events=arm)), file=journal)
        row = dict(id=arm, arm=arm, workload="w", task="q", text=raw, answer_sha256=sha(raw),
                   question_sha256=sha(task["question"]), citation_sha256=protocol.digest(task["oracle"]),
                   label_sha256=protocol.digest(task["rubric"]),
                   source_sha256=protocol.digest(dict(snapshot="v1", files=files)),
                   output_sha256=protocol.digest(dict(output=output, output_instruction=report.instruction(output))),
                   tool_receipts_sha256=receipts.digest(receipts.collect(logs, files)))
        public.append(report.review_subject(tmp_path, {"protocol_sha256": "d"*64}, manifest, row, str(i)))
    advice = judgments(public)
    if state == "unresolved":
        for case in advice["reviews"][0]["cases"]:
            set_verdict(case, "correct", "unresolved")
    valid = quality.validate_reviews(public, advice)
    for i, subject in enumerate(public):
        assert "c"*32 not in subject["answer"]
        assert subject["observed_current_evidence"] == public[0]["observed_current_evidence"]
        pair = [r["cases"][i] for r in valid]
        for text in [raw, subject["answer"]]:
            assert quality.assess(text, output, pair, oracle=task["oracle"])["quality_state"] == state


def test_review_dispute_is_structured_and_exact():
    raw = answer(["RESULTS=[false,2]", "Explanation"])
    public = [order_diagnostic.subject("a", "a"*64, *sample(), raw)]
    advice = judgments(public)
    case = advice["reviews"][0]["cases"][0]
    set_verdict(case, "correct", "failed")
    finding = case["findings"][case["judgments"]["correct"]["evidence"][0]]
    with pytest.raises(ValueError, match="finding fields"):
        quality.validate_reviews(public, advice)
    finding["dispute"] = dict(actual=[False, 2], expected=[0, 2])
    quality.validate_reviews(public, advice)
    finding["dispute"]["actual"] = [0, 2]
    with pytest.raises(ValueError, match="adjudication"):
        quality.validate_reviews(public, advice)


def test_first_mention_order_uses_the_selected_answer(tmp_path):
    one, two = "a"*32, "b"*32
    write = call("colony", "publish", {"content": "usable", "applicability": "here"}, dict(id=two, stored=True))
    logs = [message("Published with ID " + one), write, message("Stored finding (ID: " + two + ")")]
    path = tmp_path/"events"
    path.write_text("\n".join(map(json.dumps, logs)))
    for policy in ["last_agent_message", "all_agent_messages"]:
        raw = report.extract_answer(path, policy)["text"]
        _, packet = report._review_receipts(tmp_path, {}, {}, {}, {"files": {}}, logs, raw)
        receipts.validate(packet["tool_receipts"], packet["tool_receipt_limits"], {})
        out = packet["tool_receipts"][0]["outcome"]
        masked = receipts.mask_publication_ids(raw)
        assert one not in masked and two not in masked
        if policy == "all_agent_messages":
            assert out["claim_checks"] == ["mismatch", "match"]
            assert "[publication-id-2]" in masked
        else:
            assert out["publication_id_check"] == "match"
            assert "[publication-id]" in masked
    assert receipts.mask_publication_ids("record (id: " + one + ")") == "record (id: " + one + ")"


def test_saved_finding_hides_identifiers():
    subject = order_diagnostic.subject("a", "a"*64, *sample(), answer(["RESULTS=[0,2]"]))
    report._finding_subject(subject, dict(content="Evidence ref " + "x"*24 + ", published with ID " + "b"*32,
                                         spans=[dict(path="rule.py", start=1, end=1)]))
    quality.validate_packet([subject])
    assert subject["answer"] == "Evidence ref [evidence-ref-1], published with ID [publication-id]"


@pytest.mark.parametrize("route", ["push", "publish", "host"])
@pytest.mark.parametrize("stored", [False, True])
def test_writer_denominators_cover_every_route(trace, route, stored):  # noqa: F811
    root, manifest, events, _, read, _ = trace
    manifest["track"] = "natural"
    manifest["workloads"][0]["tasks"][0]["question"] = "alpha beta"
    receipt = dict(stored=True, id="memory") if stored else dict(stored=False)
    path = root/"events"
    row = dict(id="l", arm="colony", workload="w", task="learn", phase="learn", successful=True, events_path=str(path))
    if route == "push":
        first, second = events["learn"]
        logs = [first, call("colony", "push", second["item"]["arguments"], receipt)]
    else:
        page = dict(path="a.py", start_line=1, end_line=2, content=read["content"],
                    complete_file=True, evidence_ref="a"*24)
        logs = [call("colony", "read", {"path": "a.py"}, page)]
        decision = dict(content="alpha is 1", applicability="settings", evidence_refs=["a"*24])
        if route == "host":
            row["terminal_publication"] = dict(receipt=receipt, decision=decision)
        else:
            logs.append(call("colony", "publish", decision, receipt))
    path.write_text("\n".join(map(json.dumps, logs)))
    row["activity"] = report.activity(path, "ordinary" if route == "push" else "task")
    row["activity"]["host_terminal_save_decisions"] = int(route == "host")
    row["mechanism_proof"] = evidence.evaluate_mechanisms(root, manifest, [row])["l"]
    result = report.reuse_diagnostics([row])
    assert result["publication_attempted"] == result["publication_attempts_by_route"][route] == 1
    assert result["published"] == result["verified_publications_by_route"][route] == int(stored)


def test_four_arm_positions_and_predecessors():
    spec = dict(target=dict(adapter="task"), main_target=dict(adapter="task"))
    for task in range(8):
        orders = [protocol.arm_order(dict(spec, arm_order_offset=i), 1, task) for i in range(4)]
        for position in zip(*orders, strict=True):
            assert set(position) == set(protocol.FOUR_ARMS)
        pairs = Counter(pair for order in orders for pair in zip(order, order[1:], strict=False))
        assert pairs == Counter(permutations(protocol.FOUR_ARMS, 2))
