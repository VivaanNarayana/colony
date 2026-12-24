"""Prospective, arm-independent checks and descriptive paired quality diagnostics."""
import json
import re
from collections import Counter

from .output import _invalid_constant, _unique


def _supported(value):
    return (value is None or type(value) in (bool, int, str)
            or isinstance(value, list) and all(_supported(x) for x in value))


def expected_results(oracle):
    facts = oracle.get("facts") if isinstance(oracle, dict) else None
    expected = facts.get("outputs_in_question_order") if isinstance(facts, dict) else None
    if not isinstance(expected, list) or not expected or not _supported(expected):
        raise ValueError("Require nonempty outputs_in_question_order with exact JSON scalars or arrays, no floats")
    return expected


_DECLARATION = re.compile(r"\bRESULTS=\s*\[")


def declared_result(answer, output):
    """Decode the single declaration before checking for duplicates outside its payload."""
    try:
        decoder = json.JSONDecoder(object_pairs_hook=_unique, parse_constant=_invalid_constant)
        facts = decoder.decode(answer)["facts"]
        if not isinstance(facts, list) or not facts or not all(isinstance(x, str) for x in facts):
            return None
        prefix = "RESULTS="
        position = output.get("result_position", "first")
        if position not in ("first", "last"):
            return None
        text = facts[0 if position == "first" else -1].lstrip()
        if not text.startswith(prefix) or any(
                _DECLARATION.search(f) for f in (facts[1:] if position == "first" else facts[:-1])):
            return None
        raw = text[len(prefix):].lstrip()
        actual, end = decoder.raw_decode(raw)
        if (not isinstance(actual, list) or not _supported(actual)
                or (raw[end:] and not raw[end].isspace()) or _DECLARATION.search(raw[end:])):
            return None
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    return actual


def example_errors(answer, output, oracle):
    """One-based positions, including missing and extra values. None means invalid."""
    values = declared_result(answer, output)
    if values is None:
        return None
    expected = expected_results(oracle)
    return [i + 1 for i in range(max(len(values), len(expected)))
            if i >= min(len(values), len(expected)) or json.dumps(values[i]) != json.dumps(expected[i])]


def bare_ranges(answer):
    """Syntax only for source-only diagnostics. Keep semantic grounding separate."""
    try:
        refs = json.loads(answer, object_pairs_hook=_unique)["sources"]
    except (ValueError, TypeError, KeyError, RecursionError):
        return False
    if not isinstance(refs, list) or not refs:
        return False
    for ref in refs:
        match = isinstance(ref, str) and re.fullmatch(r"[^:\r\n]+:([1-9][0-9]{0,8})-([1-9][0-9]{0,8})", ref)
        if not match or ref != ref.strip() or int(match[1]) > int(match[2]):
            return False
    return True


def ordered_result(answer, output, oracle):
    """Read one declared result array. Never infer an answer by mining the prose."""
    if not output.get("ordered_results"):
        return "not_requested"
    expected = expected_results(oracle)
    actual = declared_result(answer, output)
    if actual is None:
        return "invalid"
    # JSON distinguishes true from 1, including inside a list.
    return "matched" if json.dumps(actual) == json.dumps(expected) else "mismatch"


def claim_state(cases, category):
    """Report only explicitly judged claims. A missing source assessment never passes."""
    if not cases:
        return "unassessed"
    outcomes = []
    for case in cases:
        dimensions = []
        for key in ("correct", "grounded"):
            judgment = case["judgments"][key]
            refs = [case["findings"][i] for i in judgment["evidence"]]
            claims = [f for f in refs if f["claim_type"] == category]
            if not claims:
                continue
            if judgment["verdict"] == "unresolved":
                dimensions.append("unresolved")
            elif any(f["kind"] != "support" for f in claims):
                dimensions.append("failed")
            else:
                dimensions.append("passed")
        outcomes.append("failed" if "failed" in dimensions else
                        "passed" if dimensions == ["passed", "passed"] else
                        "unresolved" if dimensions else "unassessed")
    return outcomes[0] if len(outcomes) == 2 and outcomes[0] == outcomes[1] else "unresolved"


def common_concern(cases, key):
    """Do not treat a disputed tool quote and an unrelated source failure as agreement."""
    def concerns(case):
        refs = case["judgments"][key]["evidence"]
        return {case["findings"][i]["claim_type"] for i in refs if case["findings"][i]["kind"] != "support"}
    return bool(concerns(cases[0]) & concerns(cases[1]))


def _quality(row):
    if row["state"] != "completed" or not row["native_finished"]:
        return "interrupted"
    return row["quality_state"]


def _paired_summary(pairs):
    # Bounds let either side of each unresolved observation be a pass or a failure.
    # They are identification bounds for this sample, not sampling confidence intervals.
    counts = Counter((_quality(left), _quality(right)) for left, right in pairs)
    n = len(pairs)
    left = sum(v for (a, _), v in counts.items() if a == "passed")
    right = sum(v for (_, b), v in counts.items() if b == "passed")
    unknown = {"unresolved", "interrupted"}
    missing_left = sum(v for (a, _), v in counts.items() if a in unknown)
    missing_right = sum(v for (_, b), v in counts.items() if b in unknown)
    return dict(pairs=n, baseline_passes=left, candidate_passes=right,
                both_passed=counts["passed", "passed"], both_failed=counts["failed", "failed"],
                candidate_only_passed=counts["failed", "passed"],
                baseline_only_passed=counts["passed", "failed"],
                uncertain_pairs=sum(v for (a, b), v in counts.items() if a in unknown or b in unknown),
                observed_pass_rate_delta=(right - left) / n,
                possible_pass_rate_delta=[(right - left - missing_left) / n, (right - left + missing_right) / n])


def paired_quality(rows, baseline, candidate):
    def index(arm):
        return {(r["workload"], r["task"]): r for r in rows if r["arm"] == arm}
    left, right = index(baseline), index(candidate)
    if not left or left.keys() != right.keys():
        raise ValueError("Unmatched quality comparison")
    pairs = [(left[k], right[k]) for k in left]
    by_workload = {w: _paired_summary([p for p in pairs if p[0]["workload"] == w])
                   for w in sorted({k[0] for k in left})}
    return dict(**_paired_summary(pairs), by_workload=by_workload)


def memory_decision(rows, efficiency_pass):
    """Require savings overall and on the verified subset before crediting reuse."""
    control = {(r["workload"], r["task"]): r for r in rows if r["arm"] == "memory_disabled"}
    pairs = [(r, control[r["workload"], r["task"]]) for r in rows if r["arm"] == "colony" and r["useful_reuse"]]
    saving = None
    if pairs and all(r["usage_complete"] and r["native_finished"] and r["state"] == "completed"
                     for pair in pairs for r in pair):
        saving = sum(off["known_usage"]["gross_tokens"] - on["known_usage"]["gross_tokens"] for on, off in pairs)
    return dict(verified_pairs=len(pairs), verified_pair_gross_saved=saving,
                memory_reuse_with_savings=bool(efficiency_pass and saving is not None and saving > 0))



def scope(manifest, rows, public):
    target = manifest.get("target", {})
    preparation = [k for k in ("initial_lookup", "initial_source_read", "initial_caller_trace",
                               "initial_inventory_read", "initial_reader_trace", "terminal_writer",
                               "prepared_read_guidance", "verified_reader_response") if target.get(k)]
    return dict(host_preparation=preparation, product_only=False,
                verified_answer_guidance=bool(target.get("compact_initial_lookup")
                                              and target.get("initial_source_read")
                                              and target.get("prepared_read_guidance")
                                              and not target.get("disable_answer_guidance")),
                review_masking="arm labels withheld, behavioral cues possible",
                answers_naming_control=sum("memory_disabled" in r["text"].casefold() for r in rows),
                reviewed_answers_with_memory_receipts=sum(
                    any(t["tool"].startswith("memory.") for t in s["tool_receipts"]) for s in public),
                reviewed_answers_with_disabled_write=sum(
                    any(t["outcome"].get("reason") == "storage_disabled" for t in s["tool_receipts"]) for s in public),
                excluded_catalogs=sorted(manifest.get("excluded_catalogs", {})),
                novelty_verified=False,
                uncertainty="Possible pass-rate deltas vary unresolved and interrupted cases only, "
                            "without assuming that repeated questions are independent.")
