"""Offline replay and consistency checks for four matched task rotations."""
import json
from pathlib import Path

from . import report, runner
from .protocol import digest, four_arm, require, validate_manifest

METRICS = ("gross_tokens", "uncached_input_plus_output")


def _measure(result, metric):
    comparison = result["memory_comparison"]
    arms = result["arms"]
    on, off, main = (arms[key]["total_usage"] for key in ("colony", "memory_disabled", "main"))
    if on is None or off is None:
        return None
    saved = off[metric] - on[metric]
    control = None
    if result["primary_comparison"]["identical_runtime_control"] and main is not None:
        control = main[metric] - on[metric]
    verified = [r for r in result["attempts"] if r["arm"] == "colony" and r["useful_reuse"]]
    disabled = {(r["workload"], r["task"]): r for r in result["attempts"] if r["arm"] == "memory_disabled"}
    verified_saved = sum(disabled[r["workload"], r["task"]]["known_usage"][metric]
                         - r["known_usage"][metric] for r in verified) if verified else None
    return dict(on=on[metric], off=off[metric], saved=saved,
                savings_rate=saved / off[metric] if off[metric] else None,
                verified_pair_saved=verified_saved, identical_runtime_difference=control,
                within_control_variation=abs(saved) <= abs(control) if control is not None else None,
                qualified_savings=bool(comparison["quality_qualified"] and saved > 0
                                       and verified_saved is not None and verified_saved > 0))


def _summary(runs, metric):
    values = [r["metrics"][metric] for r in runs if r["metrics"] and r["metrics"][metric] is not None]
    rates = [x["savings_rate"] for x in values if x["savings_rate"] is not None]
    denominator = sum(x["off"] for x in values)
    return dict(measured_runs=len(values),
                qualified_savings_runs=sum(x["qualified_savings"] for x in values),
                consistent_qualified_savings=len(values) == 4 and all(x["qualified_savings"] for x in values),
                savings_rate_range=[min(rates), max(rates)] if rates else None,
                pooled_savings_rate=(sum(x["saved"] for x in values) / denominator
                                     if len(values) == 4 and denominator else None))


def _replay(root, quality, seen):
    run = json.loads((root / "run.json").read_bytes())
    spec = run["protocol"]
    validate_manifest(spec)
    require(four_arm(spec), "Four matched task arms required")
    collection = json.loads((root / "collection.json").read_bytes())
    require(collection.get("native_evidence") is True
            and digest(spec) == run["protocol_sha256"] == collection["protocol_sha256"],
            "Native collection binding changed")
    ledger = runner.inventory(root)
    require(collection["inventory"] == ledger and collection["attempts"] == len(ledger["attempts"]),
            "Collection inventory changed")
    entry = dict(offset=spec.get("arm_order_offset", 0), protocol_sha256=digest(spec),
                 status=collection["status"], attempts=collection["attempts"],
                 known_gross_tokens=ledger["known_gross_tokens"], metrics=None)
    if collection["status"] == "partial":
        require(str(quality) == "-", "Supply - to record an interrupted run without grading it")
        return spec, run["run_dir"], entry
    require(collection["status"] == "complete" and ledger["usage_complete"]
            and collection["attempts"] == spec["limits"]["max_attempts"], "Incomplete native accounting")
    result = report.build_report(root, quality)
    require(result["native_evidence"] and result["protocol_sha256"] == entry["protocol_sha256"],
            "Mismatched replay")
    sessions = {r["session_id"] for r in result["quality_reviews"]}
    require(len(sessions) == 2 and seen.isdisjoint(sessions), "Two fresh review sessions required per run")
    seen.update(sessions)
    entry.update(metrics={m: _measure(result, m) for m in METRICS},
                 quality_artifact_sha256=result["quality_artifact_sha256"],
                 memory_comparison=result["memory_comparison"], scope=result["evaluation_scope"])
    return spec, run["run_dir"], entry


def balanced_report(inputs):
    require(len(inputs) == 4, "Supply exactly four rotations")
    common, roots, reviewers, runs = set(), set(), set(), {}
    for directory, quality in inputs:
        spec, launch, entry = _replay(Path(directory), quality, reviewers)
        roots.add(Path(launch).resolve())
        common.add(digest({k: v for k, v in spec.items() if k != "arm_order_offset"}))
        runs[entry["offset"]] = entry
    require(len(roots) == 4, "Rotations must use distinct launch directories")
    require(len(common) == 1, "Protocols must match except for arm order")
    require(set(runs) == set(range(4)), "Expected arm order offsets 0 through 3 exactly once")
    ordered = [runs[i] for i in range(4)]
    complete = all(r["status"] == "complete" for r in ordered)
    return dict(contract="colony.balanced-evaluation/1", status="complete" if complete else "partial",
                common_protocol_sha256=common.pop(), runs=ordered,
                metrics={m: _summary(ordered, m) for m in METRICS},
                certifying=False, limitations=[
                    "Partial rotations contribute no savings estimate. Known usage is a subtotal.",
                    "Rate ranges describe measured runs only. They are not confidence intervals.",
                    "Shared provider caches and sampling can correlate rotations. Session identities are declared.",
                    "The identical-runtime comparison describes observed variation, not a statistical bound."])
