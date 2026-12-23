"""Explicit profiles for controlled verified-reader diagnostics."""
import hashlib
import json


def reader_profile(question, record, *, aid=False, selective=False, effort="low"):
    from colony.coordinates import coordinates
    from colony.task_mcp import standalone_lookup

    from . import initial_trace
    if not aid or not initial_trace.lookup_guidance(record, question)[1]:
        return effort, ""
    pages = initial_trace._lookup_payload(record["suffix"])["evidence"]
    if not standalone_lookup(question, pages):
        return effort, ""
    info = coordinates(question, pages[0]["text"])
    return ("medium" if selective and info.stride else effort), info.focused_text


def telemetry(args, schema, messages):
    """Record approved metadata only. Missing usage must not look like a cache miss."""
    usage = messages[-1].get("usage", {}) if messages else {}
    cached = usage.get("cached_input_tokens")
    inputs = usage.get("input_tokens")
    effort, = [json.loads(a.split("=", 1)[1]) for a in args if a.startswith("model_reasoning_effort=")]
    return dict(effort=effort, schema_hash=hashlib.sha256(schema.read_bytes()).hexdigest(),
                reported_cached=cached, reasoning_output=usage.get("reasoning_output_tokens"),
                input_uncovered=inputs-cached if inputs is not None and cached is not None else None)

def replay_supplement(prompt, digest, question, record, aid, snapshot, source):
    """Bind diagnostic context to the actual source and captured user prompt."""
    from .initial_trace import _lookup_payload
    pages = _lookup_payload(record["suffix"])["evidence"]
    hint = reader_profile(question, record, aid=aid)[1]
    if (hashlib.sha256(prompt).hexdigest() != digest or len(pages) != 1
            or pages[0]["text"].splitlines() != source.splitlines()
            or not snapshot or (question + "\n" + hint + record["suffix"]).encode() not in prompt):
        raise ValueError("Reader evidence mismatch")
    return dict(version=1, snapshot=snapshot, prompt_sha256=digest, supplemental_data=hint)
