"""Synthetic controls for the prospective evaluation contract."""
import json

import pytest

from scripts.token_evaluation import accuracy, native, output, protocol, runtime, tool_receipts
from scripts.token_evaluation.task_adapter import MemoryDisabledClient
from tests.token_evaluations.test_four_arm import call, configuration


def test_exact_disabled_write_quote_is_not_rewritten():
    # The v48 reviewer was shown a different literal than the worker had quoted.
    outcome = MemoryDisabledClient.push(None)
    answer = f"The tool reported stored: false, reason {outcome['reason']}."
    event = call("colony.publish", outcome)
    last = {"type": "item.completed", "item": {"type": "agent_message", "text": answer}}
    packet = tool_receipts.collect([event, last], {})
    visible, = packet["tool_receipts"]
    assert visible["outcome"]["reason"] == outcome["reason"] == "storage_disabled"
    assert visible["outcome"]["stored"] is False
    assert "memory_disabled" not in json.dumps(packet)
    ambiguous = call("colony.publish", {"stored": False, "reason": "memory_disabled"})
    old = tool_receipts.collect([ambiguous, last], {})
    assert old["tool_receipts"][0]["outcome"]["reason"] == "other"


@pytest.mark.parametrize(("value", "decision"), [
    ('RESULTS=[["K",510],null] [agenda.py:3-4]', "matched"),
    ('RESULTS= [ [ "K", 510 ], null ]', "matched"),
    ('RESULTS=[null,["K",510]]', "mismatch"),
    ('RESULTS=[["K",510],false]', "mismatch"),
    ('RESULTS=[["K",510],null,0]', "mismatch"),
    ('RESULTS=[["K",510.0],null]', "invalid"),
    ('RESULTS=[NaN]', "invalid"),
    ('RESULTS=[["K",510],null] RESULTS=[]', "invalid"),
    ('Maybe RESULTS=[["K",510],null]', "invalid"),
    ('RESULTS=[["K",510],null]garbage', "invalid"),
])
def test_exact_check(value, decision):
    oracle = {"facts": {"outputs_in_question_order": [["K", 510], None]}}
    answer = json.dumps({"facts": [value], "sources": []})
    assert accuracy.ordered_result(answer, {"ordered_results": True}, oracle) == decision
    assert accuracy.ordered_result(answer, {}, oracle) == "not_requested"


def test_reject_ambiguous_json_and_type_coercion(tmp_path):
    spec = configuration(tmp_path)
    schema = dict(spec["output"], ordered_results=True)
    oracle = {"facts": {"outputs_in_question_order": [1]}}
    duplicate = '{"facts":["RESULTS=[0]"],"facts":["RESULTS=[1]"],"sources":[]}'
    assert not output.structurally_compliant(duplicate, schema)
    assert accuracy.ordered_result(duplicate, schema, oracle) == "invalid"
    assert accuracy.ordered_result('{"facts":["RESULTS=[true]"]}', schema, oracle) == "mismatch"
    with pytest.raises(ValueError, match="single final"):
        output.validate_output(dict(schema, format="free_text"))
    with pytest.raises(ValueError, match="outputs_in_question_order"):
        protocol.validate_manifest(dict(spec, output=schema))


def test_ordered_prompt_parity(tmp_path):
    spec = configuration(tmp_path)
    spec["output"]["ordered_results"] = True
    task = dict(question="Select the events", phase="learn", expected_use="optional")
    for guidance, writer in [("", False), (runtime.TASK_GUIDANCE, False), (runtime.TASK_GUIDANCE, True)]:
        prompt = native._prompt(spec, task, guidance, terminal_writer=writer)
        assert prompt.count("RESULTS=") == 1


def test_tool_concern_stays_separate_from_source_support():
    findings = [{"claim_type": "source", "kind": "support"}, {"claim_type": "tool", "kind": "concern"}]
    case = dict(findings=findings, judgments={k: dict(verdict="failed", evidence=[0, 1])
                                             for k in ("correct", "grounded")})
    assert accuracy.claim_state([case, case], "source") == "passed"
    assert accuracy.claim_state([case, case], "tool") == "failed"
    source_case = dict(case, findings=[{"claim_type": "source", "kind": "concern"},
                                      {"claim_type": "tool", "kind": "support"}])
    assert not accuracy.common_concern([case, source_case], "correct")
    assert accuracy.common_concern([case, case], "grounded")


def observation(arm, task, quality="passed", cost=100, **flags):
    return dict(arm=arm, task=task, workload="w", quality_state=quality,
                known_usage={"gross_tokens": cost}, **dict(dict(state="completed", native_finished=True,
                usage_complete=True, useful_reuse=False), **flags))


def test_paired_bounds_never_treat_aborts_as_observed_losses():
    rows = [observation("off", "one", "failed"), observation("on", "one"),
            observation("on", "two", "unresolved"), observation("off", "two"),
            observation("off", "three", state="failed"), observation("on", "three", "failed")]
    result = accuracy.paired_quality(rows, "off", "on")
    assert result["possible_pass_rate_delta"] == pytest.approx([-1 / 3, 1 / 3])
    assert result["uncertain_pairs"] == 2 and result["candidate_only_passed"] == 1
    assert result["observed_pass_rate_delta"] == 0
    with pytest.raises(ValueError):
        accuracy.paired_quality(rows[:-1], "off", "on")


def test_attribution_requires_verified_pair_savings_and_aggregate_pass():
    rows = [observation("colony", "one", cost=101, useful_reuse=True), observation("memory_disabled", "one"),
            observation("colony", "two", cost=1), observation("memory_disabled", "two")]
    assert not accuracy.memory_decision(rows, True)["memory_reuse_with_savings"]
    rows[0]["known_usage"]["gross_tokens"] = 99
    assert accuracy.memory_decision(rows, True)["memory_reuse_with_savings"]
    assert not accuracy.memory_decision(rows, False)["memory_reuse_with_savings"]
    rows[0]["usage_complete"] = False
    assert accuracy.memory_decision(rows, True)["verified_pair_gross_saved"] is None


def test_previous_private_catalog_overlap(tmp_path):
    spec = configuration(tmp_path)
    w = spec["workloads"][0]
    w["id"] = "private"
    for t in w["tasks"]:
        t["question"] = "Unpublished " + t["id"]
    for s in w["snapshots"]:
        s["files"] = dict.fromkeys(s["files"], "f" * 64)
    spec.update(holdout_catalog_sha256="1" * 64)
    protocol.validate_holdout(spec)
    prior = [{"id": "elsewhere", "tasks": [{"question": "  " + w["tasks"][0]["question"].upper()}],
              "snapshots": [{"files": {"other": "e" * 64}}]}]
    spec["excluded_catalogs"] = {"2" * 64: protocol.catalog_fingerprints(prior)}
    with pytest.raises(ValueError, match="previously exposed"):
        protocol.validate_holdout(spec)
    w["tasks"][0]["question"] = "A distinct problem"
    protocol.validate_holdout(spec)



def test_auto_exact_check_and_deliberate_opt_out(tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    from scripts.token_evaluation import cli

    spec = configuration(tmp_path)
    catalog = tmp_path / "catalog.json"
    for w in spec["workloads"]:
        for task in w["tasks"]:
            task["oracle"]["facts"]["outputs_in_question_order"] = ["synthetic"]
    catalog.write_text(json.dumps({"workloads": spec["workloads"]}))
    client = tmp_path / "client.exe"
    client.write_bytes(b"local-only")
    monkeypatch.setattr(cli, "_target", lambda *a: dict(spec["target"]))
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="frozen"))
    for mode, enabled in [([], True), (["--no-ordered-results"], False)]:
        dest = tmp_path / f"{enabled}.json"
        args = cli.parser().parse_args(["template", "--catalog", str(catalog),
            "--adapter", "ordinary", "--paired", "--target-python", "python", "--target-repo", ".",
            "--revision", "HEAD", "--client", str(client), "--model", "gpt-6-luna", "--track", "natural",
            "--answer-policy", "last_agent_message", "--format", "json", "--output", str(dest), *mode])
        assert cli.template(args)["native_sessions_started"] == 0
        assert json.loads(Path(dest).read_bytes())["output"].get("ordered_results", False) is enabled


def test_distinct_failure_types_do_not_establish_consensus(tmp_path):
    from scripts.token_evaluation.quality import assess

    def response(claim):
        return dict(findings=[dict(kind="concern", claim_type=claim)],
                    judgments={key: dict(verdict="failed" if key == "correct" else "passed", evidence=[0])
                               for key in ("complete", "correct", "grounded")})
    verdict = assess('{"facts":["X"],"sources":[]}', configuration(tmp_path)["output"],
                     [response("source"), response("tool")])
    assert verdict["quality_state"] == "unresolved"
    assert verdict["review_agreement"]["correct"] == "disagreement"


def test_unanimous_procedural_praise_cannot_pass_a_source_task(tmp_path):
    from scripts.token_evaluation.quality import assess

    case = dict(findings=[dict(kind="support", claim_type="tool")],
                judgments={key: dict(verdict="passed", evidence=[0]) for key in ("complete", "correct", "grounded")})
    result = assess('{"facts":["looked up"],"sources":[]}', configuration(tmp_path)["output"],
                    [case, case], oracle={"evidence_policy": {"kind": "support"}})
    assert result["tool_claims"] == "passed" and result["source_claims"] == "unassessed"
    assert result["quality_state"] == "unresolved" and not result["successful"]
