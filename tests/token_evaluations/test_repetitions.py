"""Replay all rotations with simulated workers, including inspection of failed campaigns."""
import json

import pytest

from scripts.token_evaluation import cli, repetitions
from tests.token_evaluations.test_four_arm import make_campaign, score


def test_balanced_cli_validates_native_logs_and_review_bindings(tmp_path, monkeypatch):
    pairs = []
    for offset in [2, 0, 3, 1]:
        root, _ = make_campaign(tmp_path, monkeypatch, offset=offset)
        score(root, "graded")
        pairs.append((root, root / "graded/quality.json"))
    output = tmp_path / "balanced.json"
    flags = [word for root, quality in pairs for word in ("--input", str(root), str(quality))]
    assert cli.main(["balanced-report", *flags, "--output", str(output)]) == 0
    summary = json.loads(output.read_bytes())
    assert [r["offset"] for r in summary["runs"]] == list(range(4))
    gross = summary["metrics"]["gross_tokens"]
    assert gross["pooled_savings_rate"] == pytest.approx(40 / 220)
    assert not gross["consistent_qualified_savings"]  # no verified reuse
    assert all(r["metrics"]["gross_tokens"]["within_control_variation"] for r in summary["runs"])
    root, quality = pairs[-1]
    original = quality.read_bytes()
    changed = json.loads(original)
    changed["reviews"][0]["session_id"] = json.loads(pairs[0][1].read_bytes())["reviews"][0]["session_id"]
    quality.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="fresh review"):
        repetitions.balanced_report(pairs)
    quality.write_bytes(original)
    collection = root / "collection.json"
    changed = json.loads(collection.read_bytes())
    changed["status"] = "partial"
    collection.write_text(json.dumps(changed))
    pairs[-1] = root, "-"
    stopped = repetitions.balanced_report(pairs)
    assert stopped["status"] == "partial"
    assert stopped["runs"][1]["metrics"] is None
    assert stopped["metrics"]["gross_tokens"]["pooled_savings_rate"] is None
    next((root / "logs").glob("*.events.jsonl")).write_text("")
    with pytest.raises(ValueError, match="inventory"):
        repetitions.balanced_report(pairs)


def test_summary_does_not_promote_pooled_or_unqualified_wins():
    def measure(saved, accepted):
        return dict(saved=saved, off=100, qualified_savings=accepted, savings_rate=saved / 100)

    runs = [dict(metrics={"gross_tokens": measure(x, x > 0)}) for x in [20, 20, 20, -1]]
    result = repetitions._summary(runs, "gross_tokens")
    assert result["savings_rate_range"] == [-0.01, 0.2]
    assert result["pooled_savings_rate"] > 0 and not result["consistent_qualified_savings"]
    runs[3]["metrics"]["gross_tokens"] = measure(1, True)
    assert repetitions._summary(runs, "gross_tokens")["consistent_qualified_savings"]


@pytest.mark.parametrize("change,error", [("offset", "offsets"), ("launch", "distinct"), ("budget", "Protocols")])
def test_mixed_rotations_rejected(monkeypatch, change, error):
    def replay(path, quality, seen):
        i = int(path.name)
        return (dict(arm_order_offset=i, budget=(i if change == "budget" else 1)),
                str(i if change != "launch" else 0),
                dict(offset=i if change != "offset" else 0))

    monkeypatch.setattr(repetitions, "_replay", replay)
    with pytest.raises(ValueError, match=error):
        repetitions.balanced_report([(str(i), "-") for i in range(4)])
