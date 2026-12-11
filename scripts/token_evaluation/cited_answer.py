"""Materialize an explicitly authorized answer from one complete, issued caller batch."""
import json
import re

from colony.security import scrub

from .research_budget import source_blocks

INSTRUCTION = (
    "Return facts and sources. End each fact with [path:start-end] citations (separate multiple "
    "citations with '; '). List those exact path:start-end ranges in sources. The scoped store was "
    "empty. To save a reusable rule for later tasks, choose publication.mode=cited_answer and give "
    "its applicability; this saves every cited fact verbatim. Choose null for mixed, sensitive, "
    "unsupported, unrequested standalone values or already published answers. After more reads use "
    "the explicit content and exact current evidence_refs form. Do not claim storage."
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
            bounds[path] = end
        if payload.get("evidence_refs") == ["batch:" + path for path in bounds]:
            return bounds
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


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
    paths = {}
    for source in sources:
        match = CITATION.fullmatch(source)
        if not match:
            return {}
        path, start, end = match.groups()
        if (any(p in (".", "..") for p in path.split("/"))
                or path not in pages or not 1 <= int(start) <= int(end) <= pages[path]):
            return {}
        paths[path] = None
    return {"content": content, "applicability": scope, "evidence_refs": ["batch:" + path for path in paths]}
