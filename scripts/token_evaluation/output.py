"""Shared prospective answer instructions and provider-free structural checks."""
from __future__ import annotations

import json
from pathlib import Path

OUTPUT_CONTRACT = "colony.token-evaluation-output/2"
LEGACY_CONTRACT = "colony.token-evaluation-output/1"
ANSWER_SCHEMA = Path(__file__).resolve().with_name("answer.schema.json")
JSON_INSTRUCTION = (
    'Return one JSON object with "facts" and "sources", both arrays of strings. '
    'State each requested finding and qualification in facts. Cite paths and line ranges '
    'or observed tool outcomes in sources.'
)
LEGACY_INSTRUCTION = (
    "Final answer must be exactly one JSON object with top-level keys \"facts\" and "
    "\"sources\". Both keys are required at the top level; sources nested inside facts "
    "does not satisfy this requirement. Do not wrap the object in Markdown fences or "
    "add surrounding prose. Progress is evaluated separately under the frozen "
    "extraction policy."
)


RESULT_INSTRUCTION = (
    ' Start the first fact text with RESULTS= followed by one JSON array of outputs in question order. '
    'Use one element per requested example, nesting lists of records as one output, arrays for tuples, '
    'null for None and integer numbers for integers. Preserve exact strings. '
    'Then give the requested explanations and citations as usual.'
)


def result_instruction(output):
    if output.get("result_position", "first") == "first":
        return RESULT_INSTRUCTION
    return (
        " Explain each result first. Cite bare path:line-line ranges. Use a separate final facts element for return values only, excluding intermediate steps."
        " Start the last fact text with RESULTS= followed by one JSON array of outputs in question order. "
        "Use one element per requested example, nesting lists of records as one output, arrays for tuples, "
        "null for None and integer numbers for integers. Preserve exact strings."
    )


def validate_output(output):
    if not isinstance(output, dict) or output.get("contract") not in (OUTPUT_CONTRACT, LEGACY_CONTRACT):
        raise ValueError("Missing or unsupported frozen output contract")
    if output.get("format") not in {"json", "free_text"}:
        raise ValueError("Freeze output contract format")
    if output.get("answer_policy") not in {"last_agent_message", "all_agent_messages"}:
        raise ValueError("Freeze answer extraction")
    if "ordered_results" in output and not (
            output["ordered_results"] is True and output["format"] == "json"
            and output["contract"] == OUTPUT_CONTRACT and output["answer_policy"] == "last_agent_message"):
        raise ValueError("Ordered results require a single final structured JSON answer")
    if "result_position" in output and not (
            output.get("ordered_results") and output["result_position"] in ("first", "last")):
        raise ValueError("Result position requires ordered results and first or last")
    return output


def instruction(output):
    validate_output(output)
    if output["format"] != "json":
        return ""
    base = JSON_INSTRUCTION if output["contract"] == OUTPUT_CONTRACT else LEGACY_INSTRUCTION
    return base + (result_instruction(output) if output.get("ordered_results") else "")


def uses_host_schema(output):
    return validate_output(output)["format"] == "json" and output["contract"] == OUTPUT_CONTRACT


def _invalid_constant(value):
    raise ValueError("Nonfinite values are not JSON")


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def structurally_compliant(text, output):
    """Check JSON syntax and required keys only; independent quality is still required."""
    validate_output(output)
    if output["format"] == "free_text":
        return True
    if not isinstance(text, str):
        return False
    try:
        # Only structure matters: do not impose Python's integer-size/float limits
        # on otherwise valid JSON values that remain for independent quality review.
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_constant, parse_int=lambda _: 0, parse_float=lambda _: 0)
    except (TypeError, ValueError, RecursionError):
        return False
    if not isinstance(value, dict) or not {"facts", "sources"} <= value.keys():
        return False
    if not uses_host_schema(output):
        return True
    return len(value) == 2 and all(
        isinstance(items, list) and all(isinstance(item, str) for item in items)
        for items in value.values()
    )
