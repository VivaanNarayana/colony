"""Provider-free command boundaries and blinded-review binding controls."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.token_evaluation import cli
from scripts.token_evaluation.output import OUTPUT_CONTRACT, instruction
from scripts.token_evaluation.protocol import CONTRACT, collector_hashes
from scripts.token_evaluation.quality import review_policy, review_template
from scripts.token_evaluation.tool_receipts import collect as collect_tool_receipts
from scripts.token_evaluation.tool_receipts import digest as receipt_digest


def write(path, value):
    path.write_bytes(json.dumps(value).encode())


def refresh_reviews(root):
    advice = review_template(json.loads((root / "answers.json").read_text()))
    for review in advice["reviews"]:
        review["session_id"] = "fixture-session-" + review["slot"]
        for case in review["cases"]:
            case["uncertainty"] = "Synthetic advisory fixture; semantics unresolved."
            case["judgments"] = {key: {"verdict": "unresolved", "rationale": "Synthetic fixture; insufficient evidence.", "evidence": []} for key in ("complete", "correct", "grounded")}
    write(root / "review.json", advice)


def packet(tmp_path):
    value = {"case": "random", "answer": "current fact", "protocol_sha256": "protocol",
             "observed_current_evidence": [], "evidence_limit": "Synthetic review fixture",
             "question": "State the current fact.", "snapshot": "v1",
             "current_sources": [], "oracle": {}, "rubric": {"complete": "Requested parts", "correct": "Asserted facts", "grounded": "Observed support"}, "review_policy": review_policy(),
             "answer_sha256": hashlib.sha256(b"current fact").hexdigest(),
             "question_sha256": hashlib.sha256(b"State the current fact.").hexdigest(),
             "source_sha256": cli.digest({"snapshot": "v1", "files": {}}),
             "citation_sha256": cli.digest({}), "label_sha256": cli.digest({})}
    value["label_sha256"] = cli.digest(value["rubric"])
    projection = collect_tool_receipts([], {})
    value.update(**projection, tool_receipts_sha256=receipt_digest(projection))
    value.update(output={"contract": OUTPUT_CONTRACT, "format": "free_text",
                         "answer_policy": "last_agent_message"}, output_instruction="")
    value["output_sha256"] = cli.digest({key: value[key] for key in ("output", "output_instruction")})
    write(tmp_path / "answers.json", [value])
    write(tmp_path / "private-map.json", [{"id": "work-task-colony", **{k: value[k] for k in
        ("case", "answer_sha256", "question_sha256", "source_sha256", "citation_sha256",
         "label_sha256", "output_sha256", "tool_receipts_sha256")}}])
    refresh_reviews(tmp_path)
    return tmp_path


@pytest.mark.skipif(os.name != "nt", reason="Windows evaluator storage policy")
def test_bind_review_rejects_output_on_other_volume(tmp_path):
    root = packet(tmp_path)
    base = tmp_path if tmp_path.drive.lower() != "d:" else Path.home()
    if base.drive.lower() == "d:":
        pytest.skip("Requires a writable non-D: test directory")
    with tempfile.TemporaryDirectory(dir=base) as scratch:
        output = Path(scratch) / "quality.json"
        with pytest.raises(ValueError, match="must use D storage"):
            cli.bind_quality(root, root / "review.json", output)
        assert not output.exists()


def test_bind_review_without_exposing_arm_to_grader(evaluation_tmp_path):
    root = packet(evaluation_tmp_path)
    output = root / "quality.json"
    cli.bind_quality(root, root / "review.json", output)
    value = json.loads(output.read_text())
    assert value["labels"][0]["id"] == "work-task-colony"
    assert "correct" not in value["labels"][0]
    assert value["reviews"][0]["model"] == "gpt-6.1-sol"
    assert all("arm" not in row and "id" not in row
               for row in json.loads((root / "answers.json").read_text()))
    assert "work-task-colony" not in (root / "answers.json").read_text()


@pytest.mark.parametrize("corruption", ["changed_answer", "missing_label", "unknown", "duplicate", "truthy"])
def test_bind_rejects_corrupt_or_incomplete_review(evaluation_tmp_path, corruption):
    root = packet(evaluation_tmp_path)
    review = json.loads((root / "review.json").read_text())
    if corruption == "changed_answer":
        answers = json.loads((root / "answers.json").read_text())
        answers[0]["answer"] = "altered"
        write(root / "answers.json", answers)
    elif corruption == "missing_label":
        review["reviews"][0]["cases"][0].pop("uncertainty")
    elif corruption == "unknown":
        review["reviews"][0]["cases"][0]["case"] = "unknown"
    elif corruption == "duplicate":
        review["reviews"][0]["cases"] *= 2
    else:
        review["reviews"][0]["cases"][0]["correct"] = 1
    write(root / "review.json", review)
    with pytest.raises(ValueError):
        cli.bind_quality(root, root / "review.json", root / "quality.json")
    assert not (root / "quality.json").exists()


def test_quality_template_is_explicitly_ungraded_and_no_overwrite(evaluation_tmp_path):
    root = packet(evaluation_tmp_path)
    output = root / "quality.json"
    cli.quality_template(root, output)
    value = json.loads(output.read_text())
    assert value["reviews"][0]["session_id"] == ""
    assert "labels" not in value
    assert "work-task-colony" not in output.read_text()
    with pytest.raises(FileExistsError):
        cli.quality_template(root, output)


def test_bind_rejects_changed_grading_source_or_oracle(evaluation_tmp_path):
    root = packet(evaluation_tmp_path)
    answer = json.loads((root / "answers.json").read_text())[0]
    answer.update(current_sources=[{"path": "source.py", "sha256": hashlib.sha256(b"source").hexdigest(),
                                    "content": "source"}], snapshot="v1", oracle={})
    answer["source_sha256"] = cli.digest({"snapshot": "v1", "files": {"source.py": answer["current_sources"][0]["sha256"]}})
    answer["citation_sha256"] = cli.digest({})
    answer["label_sha256"] = cli.digest(answer["rubric"])
    write(root / "answers.json", [answer])
    write(root / "private-map.json", [{"id": "work-task-colony", **{k: answer[k] for k in
        ("case", "answer_sha256", "question_sha256", "source_sha256", "citation_sha256",
         "label_sha256", "output_sha256", "tool_receipts_sha256")}}])
    refresh_reviews(root)
    cli.bind_quality(root, root / "review.json", root / "good-quality.json")
    answer["current_sources"][0]["content"] = "wrong source"
    write(root / "answers.json", [answer])
    with pytest.raises(ValueError, match="grading evidence changed"):
        cli.bind_quality(root, root / "review.json", root / "bad-quality.json")


@pytest.mark.parametrize("change", ["instruction", "format", "version", "digest", "private_digest"])
def test_bind_rejects_changed_reviewer_output_contract(evaluation_tmp_path, change):
    root = packet(evaluation_tmp_path)
    answers = json.loads((root / "answers.json").read_text())
    if change == "instruction":
        answers[0]["output_instruction"] = "No particular format required."
    elif change == "format":
        answers[0]["output"]["format"] = "json"
        answers[0]["output_instruction"] = instruction(answers[0]["output"])
        answers[0]["output_sha256"] = cli.digest({key: answers[0][key]
            for key in ("output", "output_instruction")})
    elif change == "version":
        answers[0]["output"]["contract"] = "other"
    elif change == "digest":
        answers[0]["output_sha256"] = "0" * 64
    else:
        private = json.loads((root / "private-map.json").read_text())
        private[0]["output_sha256"] = "0" * 64
        write(root / "private-map.json", private)
    write(root / "answers.json", answers)
    with pytest.raises(ValueError):
        cli.bind_quality(root, root / "review.json", root / "refused-quality.json")
    assert not (root / "refused-quality.json").exists()


@pytest.mark.parametrize("identity", ["work-task-no_colony", "work-task-colony"])
def test_complete_review_subject_with_explicit_empty_sources_binds_each_arm(evaluation_tmp_path, identity):
    root = packet(evaluation_tmp_path)
    private = json.loads((root / "private-map.json").read_text())
    private[0]["id"] = identity
    write(root / "private-map.json", private)
    cli.bind_quality(root, root / "review.json", root / "quality.json")
    label = json.loads((root / "quality.json").read_text())["labels"][0]
    assert label["id"] == identity
    assert label["question_sha256"] == hashlib.sha256(b"State the current fact.").hexdigest()
    assert label["source_sha256"] == cli.digest({"snapshot": "v1", "files": {}})


@pytest.mark.parametrize("identity", ["work-task-no_colony", "work-task-colony"])
@pytest.mark.parametrize("mutation", [
    "question", "missing_question", "question_rehashed", "question_hash",
    "missing_question_hash", "private_question_hash", "missing_private_question_hash",
    "missing_sources", "invalid_sources", "missing_sources_and_changed_oracle",
    "snapshot", "missing_snapshot", "oracle", "missing_oracle", "rubric", "missing_rubric",
])
def test_independent_review_subject_cannot_change_or_drop_fields(evaluation_tmp_path, identity, mutation):
    root = packet(evaluation_tmp_path)
    answer = json.loads((root / "answers.json").read_text())[0]
    private = json.loads((root / "private-map.json").read_text())
    private[0]["id"] = identity
    if mutation in {"question", "question_rehashed"}:
        answer["question"] = "A different and easier task."
        if mutation == "question_rehashed":
            answer["question_sha256"] = hashlib.sha256(answer["question"].encode()).hexdigest()
    elif mutation == "missing_question":
        answer.pop("question")
    elif mutation == "question_hash":
        answer["question_sha256"] = "f" * 64
    elif mutation == "missing_question_hash":
        answer.pop("question_sha256")
    elif mutation == "private_question_hash":
        private[0]["question_sha256"] = "f" * 64
    elif mutation == "missing_private_question_hash":
        private[0].pop("question_sha256")
    elif mutation in {"missing_sources", "missing_sources_and_changed_oracle"}:
        answer.pop("current_sources")
        if mutation == "missing_sources_and_changed_oracle":
            answer["oracle"] = {"facts": {"easier_fact": "already known"}}
            answer["rubric"] = {"grounded": "No evidence needed."}
            answer["snapshot"] = "different"
    elif mutation == "invalid_sources":
        answer["current_sources"] = None
    elif mutation == "snapshot":
        answer["snapshot"] = "different"
    elif mutation == "missing_snapshot":
        answer.pop("snapshot")
    elif mutation in {"oracle", "rubric"}:
        answer[mutation] = {"changed": "reviewed a different requirement"}
    else:
        answer.pop(mutation.removeprefix("missing_"))
    write(root / "answers.json", [answer])
    write(root / "private-map.json", private)
    with pytest.raises(ValueError):
        cli.bind_quality(root, root / "review.json", root / "rejected-quality.json")
    assert not (root / "rejected-quality.json").exists()


def test_template_freezes_prospective_output_and_complete_collector(evaluation_tmp_path, monkeypatch):
    catalog = Path(__file__).parent / "fixtures/catalog.json"
    target, client = evaluation_tmp_path / "python.exe", evaluation_tmp_path / "codex.exe"
    target.touch()
    client.write_bytes(b"provider-free-metadata-client")
    frozen = evaluation_tmp_path / "protocol.json"
    args = cli.parser().parse_args(["template", "--catalog", str(catalog),
        "--adapter", "ordinary", "--target-python", str(target), "--target-repo", str(evaluation_tmp_path), "--revision", "main",
        "--client", str(client), "--model", "frozen", "--track", "controlled",
        "--format", "json", "--output", str(frozen), "--paired"])
    source = b"clean installed bytes"
    installed = {"colony/__init__.py": hashlib.sha256(source).hexdigest()}
    responses = iter([b"a" * 40 + b"\n", b"src/colony/__init__.py\n", source])
    monkeypatch.setattr(cli, "_git", lambda *args: next(responses))
    calls = []
    def metadata(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(stdout="frozen-client" if command[-1] == "--version"
                               else json.dumps(installed))
    monkeypatch.setattr(cli.subprocess, "run", metadata)
    receipt = cli.template(args)
    value = json.loads(frozen.read_text())
    assert receipt["native_sessions_started"] == 0 and len(calls) == 2
    assert value["contract"] == CONTRACT
    assert value["output"] == {"contract": OUTPUT_CONTRACT, "format": "json",
                               "answer_policy": "last_agent_message"}
    assert value["collector"]["files"] == collector_hashes()


def test_run_cannot_be_selected_without_explicit_native_opt_in():
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["run", "--run", "dir", "--authorization", "auth", "--auth-home", "home"])


def test_template_rejects_installed_revision_mismatch_before_client(evaluation_tmp_path, monkeypatch):
    catalog = evaluation_tmp_path / "catalog.json"
    write(catalog, {"workloads": []})
    target = evaluation_tmp_path / "python.exe"
    target.touch()
    args = SimpleNamespace(catalog=catalog, target_python=target, target_repo=evaluation_tmp_path, revision="main")
    responses = iter([b"a" * 40 + b"\n", b"src/colony/__init__.py\n", b"clean git bytes"])
    monkeypatch.setattr(cli, "_git", lambda *a: next(responses))
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout='{"colony/__init__.py":"different"}'))
    with pytest.raises(ValueError, match="exactly match"):
        cli.template(args)


def test_help_is_provider_free(capsys):
    with pytest.raises(SystemExit) as caught:
        cli.main(["--help"])
    assert caught.value.code == 0
    assert "preflight" in capsys.readouterr().out


def test_script_entrypoint_runs_inventory_outside_checkout(tmp_path):
    entrypoint = Path(__file__).resolve().parents[2] / "scripts/token_evaluation.py"
    result = subprocess.run([sys.executable, str(entrypoint), "inventory", "--run", str(tmp_path)],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30, check=True)
    value = json.loads(result.stdout)
    assert value["native_evidence"] is False
    assert value["usage_complete"] is False
    assert value["native_logs"] == []
