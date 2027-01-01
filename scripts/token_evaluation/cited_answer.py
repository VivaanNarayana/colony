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
_SAVE = (
    "Save reusable behavior with "
    "cited_answer and scope, including derived counts or timings. Otherwise select a skip reason. "
    "Do not claim storage."
)
INSTRUCTION = "Give each fact plain text and its supporting path:start-end refs. " + _SAVE
COPY_INSTRUCTION = ("Give each fact plain text. Copy supporting cite strings into refs. "
                    "Use path:start-end for narrower spans. " + _SAVE)
CITATION = re.compile(r"([\w.-]+(?:/[\w.-]+)*):([1-9][0-9]{0,8})-([1-9][0-9]{0,8})")
# The parenthesized form also accepts the inline citations in historical public answers.
CITATION_GROUP = re.compile(r"\[([^\[\]]+)\]|\(([^()]+)\)")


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
        if target.get("verified_evidence_guidance") and (
                payload.get("unresolved_truncated")
                or len({p["evidence_ref"] for p in pages}) != len(pages)
                or any(type(p["start_line"]) is not int or "[REDACTED]" in p["content"]
                       or "start_offset" in p or "end_offset" in p for p in pages)):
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


def copyable(bounds):
    """Only complete, singly issued pages can replace the individual range fields."""
    return bool(bounds) and all(
        len(spans) == 1 and spans[0][0] == 1 and spans[0][2]
        and CITATION.fullmatch(f"{path}:1-{spans[0][1]}")
        and not {".", ".."}.intersection(path.split("/"))
        for path, spans in bounds.items())


def delivered_pages(initial, record, log, source_root, files, task):
    """Verify later native read results against the same snapshot during collection and replay."""
    if initial is None:
        return None
    pages = {}
    answered = {}
    delivered = {}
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
                for lines, source, page in verified_reads(item, value, source_root, files, task, pages=delivered):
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


def _fact_citations(fact):
    """Recognize a cited claim followed by more citations, a new sentence, or the end."""
    cited = set()
    end = 0
    for group in CITATION_GROUP.finditer(fact):
        refs = group[1] or group[2]
        if not re.search(r":\d", refs):
            continue  # Ordinary brackets or parentheses remain part of the claim.
        before = fact[end:group.start()]
        if not cited or before.strip() not in ("", ",", ";"):
            if cited:
                if not re.match(r"\.\s+", before):
                    return None
                before = before[1:]
            if not re.search(r"[^\s.,;]", before) or re.search(r":\d", before):
                return None
        for ref in re.split(r"\s*;\s*", refs):
            if ref.startswith('`') and ref.endswith('`'):
                ref = ref[1:-1]
            cited.add(ref)
        end = group.end()
    if not cited or fact[end:].rstrip() not in ("", "."):
        return None
    return cited


SINGLE_LINE = re.compile(r"([\w.-]+(?:/[\w.-]+)*):([1-9][0-9]{0,8})")


def _normalize_binding(text, refs):
    """Only structured refs carry authority. Never extract new refs from prose."""
    ranges = []
    for ref in refs:
        single = SINGLE_LINE.fullmatch(ref)
        canonical = ref + "-" + single[2] if single else ref
        match = CITATION.fullmatch(canonical)
        if (not match or any(part in (".", "..") for part in match[1].split("/"))
                or int(match[2]) > int(match[3])):
            return text, refs
        ranges.append(canonical)
    if not ranges or len(set(ranges)) != len(ranges):
        return text, refs

    # Strip exactly one matching trailing list. Other embedded citations still
    # fail the ordinary plain-text check below, even if a suffix also matched.
    for left, right in (("[", "]"), ("(", ")")):
        grouped = left + "; ".join(refs) + right
        separate = " ".join(left + ref + right for ref in refs)
        for suffix in (grouped, separate):
            if text.endswith(" " + suffix):
                return text[:-(len(suffix) + 1)], ranges
    return text, ranges


def project_facts(facts, *, normalize=False):
    """Render only authored bindings. Keep the public answer even on a rejected save."""
    if not isinstance(facts, list):
        raise ValueError("Invalid facts")
    rendered, sources = [], {}
    valid = bool(facts)
    for fact in facts:
        if (not isinstance(fact, dict) or set(fact) != {"text", "refs"}
                or not isinstance(fact["text"], str) or not isinstance(fact["refs"], list)
                or not all(isinstance(ref, str) for ref in fact["refs"])):
            raise ValueError("Invalid fact binding")
        text, refs = fact["text"], fact["refs"]
        if normalize:
            text, refs = _normalize_binding(text, refs)
        if (not text.strip() or not refs or len(set(refs)) != len(refs)
                or re.search(r"(?:[\[(][\x60]?[\w./-]+|[\w/-]+\.[\w.-]+):\d", text) or CITATION.search(text) or any(not CITATION.fullmatch(ref) for ref in refs)):
            valid = False
        rendered.append(text + "".join(f" [{ref}]" for ref in refs))
        sources.update(dict.fromkeys(refs))
    return {"facts": rendered, "sources": list(sources)}, valid


def materialize(public, decision, pages, *, bindings_valid=None):
    """Preserve the public facts and resolve their citations for one-shot publication."""
    if (not isinstance(decision, dict) or set(decision) != {"mode", "applicability"}
            or decision["mode"] != "cited_answer" or not isinstance(decision["applicability"], str)):
        return {}
    scope = decision["applicability"]
    facts, sources = public["facts"], public["sources"]
    content = "\n".join(facts)
    if not scope.strip() or not facts or scrub(scope + "\n" + content) != scope + "\n" + content:
        return {}
    if not sources or len(set(sources)) != len(sources):
        return {"rejection": "invalid_citation_format"}
    if bindings_valid is None:
        # Historical string facts have no explicit per-fact range bindings.
        cited = set()
        for fact in facts:
            refs = _fact_citations(fact)
            if refs is None:
                return {"rejection": "invalid_citation_format"}
            cited.update(refs)
        bindings_valid = cited == set(sources)
    if not bindings_valid:
        return {"rejection": "invalid_citation_format"}
    ranges = []
    for source in sources:
        match = CITATION.fullmatch(source)
        if not match:
            return {"rejection": "invalid_citation_format"}
        path, start, end = match.groups()
        if (any(p in (".", "..") for p in path.split("/"))
                or not 1 <= int(start) <= int(end)):
            return {"rejection": "invalid_citation_format"}
        ranges.append([path, int(start), int(end)])
    try:
        refs = cited_references(ranges, pages)
    except UnknownEvidenceReference:
        refs = []  # Carry the requested ranges into the private rejection receipt.
    return {"content": content, "applicability": scope, "evidence_refs": refs, "cited_ranges": ranges}
