"""Materialize an explicitly authorized answer from one complete, issued caller batch."""
import json
import re
from itertools import chain

from colony.evidence_refs import UnknownEvidenceReference, cited_references
from colony.security import scrub

from . import initial_trace
from .evidence import _objects
from .research_budget import source_blocks
from .task_evidence import handle, verified_reads

SKIP_REASONS = ("standalone_value", "unsupported_or_mixed", "sensitive", "already_saved", "not_reusable")
INSTRUCTION = (
    "End each fact with [path:start-end] citations; list those ranges in sources. "
    "Save newly established reusable behavior with cited_answer and its scope, including derived counts "
    "or timings. Otherwise select the applicable skip reason. Do not claim storage."
)
CITATION = re.compile(r"([\w.-]+(?:/[\w.-]+)*):([1-9][0-9]{0,8})-([1-9][0-9]{0,8})")
# The parenthesized form also accepts the inline citations in historical public answers.
END_CITATIONS = re.compile(r"(?:\[([^\[\]]+)\]|\(([^()]+)\))[.]?$")


def batch(target, record):
    if not target.get("cited_answer_save") or not record or record.get("kind") == "lookup":
        return None
    blocks = source_blocks(record.get("result", {}).get("content", []))
    if len(blocks) != 1:
        return None
    try:
        payload = json.loads(blocks[0]["text"])
        pages = payload["results"]
        if (not pages or payload.get("pending_paths") != [] or payload.get("pending_truncated") is not False
                or payload.get("unresolved_paths") or payload.get("read_accounting", {}).get("denied") != 0):
            return None
        bounds = {}
        for page in pages:
            path = page["path"]
            end = page["end_line"]
            if (path in bounds or page.get("complete_file") is not True or not page.get("evidence_ref")
                    or page.get("error") or page.get("next_offset") is not None or page.get("start_line") != 1
                    or type(end) is not int or end < 1 or end != len(page["content"].splitlines())):
                return None
            bounds[path] = [(1, end, page["evidence_ref"])]
        if payload.get("evidence_refs") == ["batch:" + path for path in bounds]:
            return bounds
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


def delivered_pages(initial, record, log, source_root, files, task):
    """Verify later native read results against the same snapshot during collection and replay."""
    if initial is None:
        return None
    pages = {}
    answered = {}
    with log.open(encoding="utf-8") as stream:
        for event in chain(initial_trace.events(record), map(json.loads, stream)):
            item = event.get("item", {})
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                # A later call cannot support an already-authored terminal answer.
                answered = {path: spans.copy() for path, spans in pages.items()}
            if (event.get("type") != "item.completed" or item.get("type") != "mcp_tool_call"
                    or item.get("server") != "colony" or item.get("tool") not in ("read", "trace_read")
                    or item.get("error") or (item.get("result") or {}).get("is_error")):
                continue
            for value in _objects(item):
                for lines, source, page in verified_reads(item, value, source_root, files, task):
                    ref = handle(page)
                    if not ref or not source:
                        continue
                    spans = pages.setdefault(source["ref"], [])
                    for interval in lines:
                        start, end = interval["start"], interval["end"]
                        if spans and spans[-1][2] == ref and spans[-1][1] + 1 == start:
                            spans[-1] = (spans[-1][0], end, ref)
                        else:
                            spans.append((start, end, ref))
    return answered


def materialize(public, decision, pages):
    """An empty dict is a rejected decision sent to the existing one-shot validator."""
    if (not isinstance(decision, dict) or set(decision) != {"mode", "applicability"}
            or decision["mode"] != "cited_answer" or not isinstance(decision["applicability"], str)):
        return {}
    scope = decision["applicability"]
    facts, sources = public["facts"], public["sources"]
    content = "\n".join(facts)
    if (not scope.strip() or not facts or not sources or len(set(sources)) != len(sources)
            or scrub(scope + "\n" + content) != scope + "\n" + content):
        return {}
    cited = set()
    for fact in facts:
        remaining = fact.rstrip()
        group = END_CITATIONS.search(remaining)
        if not group:
            return {}
        while group:
            refs = group[1] or group[2]
            for ref in re.split(r"\s*;\s*", refs):
                if ref.startswith('`') and ref.endswith('`'):
                    ref = ref[1:-1]
                if ref not in sources:
                    return {}
                cited.add(ref)
            remaining = remaining[:group.start()].rstrip()
            if remaining.endswith((';', ',')):
                remaining = remaining[:-1].rstrip()
            group = END_CITATIONS.search(remaining)
            # A parenthetical explanation before the citation is part of the claim.
            if group and not re.search(r":\d", group[1] or group[2]):
                break
        if not remaining or re.search(r":\d", remaining):
            return {}
    if cited != set(sources):
        return {}
    ranges = []
    for source in sources:
        match = CITATION.fullmatch(source)
        if not match:
            return {}
        path, start, end = match.groups()
        if (any(p in (".", "..") for p in path.split("/"))
                or not 1 <= int(start) <= int(end)):
            return {}
        ranges.append([path, int(start), int(end)])
    try:
        refs = cited_references(ranges, pages)
    except UnknownEvidenceReference:
        refs = []  # Carry the requested ranges into the private rejection receipt.
    return {"content": content, "applicability": scope, "evidence_refs": refs, "cited_ranges": ranges}
