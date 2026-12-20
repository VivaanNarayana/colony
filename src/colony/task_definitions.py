"""Trusted host handoff for single-definition, cited Python answers.

Only a structural fact leaves the session. The host keeps successful receipts
per authorized workspace and supplies them to later tasks, never via MCP.
"""
import ast
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Definition:
    namespace: str
    root: str
    operation: str
    path: str
    digest: str
    publication: str


def matching_history(workflow, operations, history):
    if len(operations) != 1 or not history or len(history) > 256 or workflow.repository_id is not None:
        return []
    root = str(Path(workflow.repo).resolve())
    return [h for h in history if isinstance(h, Definition) and h.operation in operations
            and h.namespace == workflow.namespace and h.root == root and h.publication]


def candidate(workflow, operations, history):
    matches = matching_history(workflow, operations, history)
    if len({h.path for h in matches}) != 1:
        return None
    return matches[-1]


def standalone(text, operation):
    """Narrow by design. Never execute source, include literals or infer behavior."""
    if not operation or len(text) > 16000 or "[REDACTED]" in text:
        return False
    try:
        tree = ast.parse(text)
    except (ValueError, SyntaxError, RecursionError):
        return False
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return False
    fn = tree.body[0]
    if fn.name != operation or fn.decorator_list or fn.lineno != 1:
        return False
    local = {n.arg for n in ast.walk(fn) if isinstance(n, ast.arg)}
    local.update(n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    for node in ast.walk(fn):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef,
                             ast.AsyncFunctionDef)) or (isinstance(node, ast.FunctionDef) and node is not fn):
            return False
        if isinstance(node, ast.Name) and node.id not in local | {"min", "max", "len", "divmod", "str", "int"}:
            return False
    return True


def locator(result):
    """Recognize the generated structural finding. Its text cannot establish relevance."""
    content = result.get("content")
    return isinstance(content, str) and bool(re.match(
        r"(?:Definition of \w+(?:\n|$)|\w+ is defined in )", content
    ))


def matches_operation(operations, evidence):
    return (len(operations) == len(evidence) == 1
            and evidence[0].get("ref", "").endswith(".py")
            and standalone(evidence[0].get("text", ""), next(iter(operations))))


def _full_citation(citation, path, end):
    """Parse one exact citation. Never use the optional annotation as evidence."""
    if not isinstance(citation, str) or len(citation) > 1024 or len(citation.splitlines()) != 1:
        return False
    name = re.escape(path)
    location = rf"(?:{name}|`{name}`)(?:\s*:\s*|,?\s+(?i:lines?)\s+)1\s*[-–:]\s*{end}"
    match = re.fullmatch(
        rf"(?:{location}|\[{location}\]|`{location}`)(?:\.|:\s+(?P<note>.{{1,384}}))?",
        citation.strip(),
    )
    if not match:
        return False
    note = match["note"]
    if not note:
        return True
    # Reject additional source references, ranges and malformed markup.
    return (note.count("`") % 2 == 0 and not re.search(
        r"[\[\]\\]|\w+\.\w+|\b(?:lines?|L)\s*\d|\d\s*[-–:]\s*\d|:\s*\d", note, re.I
    ))


def selection_reason(operation, pages, answer):
    if not operation:
        return "ambiguous_operation"
    if len(pages) != 1:
        return "multiple_pages" if pages else "no_page"
    if (not isinstance(answer, dict) or not isinstance(answer.get("sources"), list)
            or not isinstance(answer.get("facts"), list) or not answer["facts"]
            or not all(isinstance(f, str) and f.strip() for f in answer["facts"])):
        return "invalid_answer"
    if len(answer["sources"]) != 1:
        return "citation_count"
    page = pages[0]
    if (not re.fullmatch(r"[\w./-]+\.py", page["path"]) or not page.get("complete_file")
            or page["start_line"] != 1 or not standalone(page["content"], operation)):
        return "unsupported_evidence"
    if not _full_citation(answer["sources"][0], page["path"], page["end_line"]):
        return "citation_format"
    return None


def select_definition(operation, pages, answer):
    """Accept one full-file citation from a frozen, public structured answer."""
    if selection_reason(operation, pages, answer):
        return None
    page = pages[0]
    path, end = page["path"], page["end_line"]
    fact = f"{operation} is defined in {path} (lines 1-{end})."
    selection = {"fact_indices": [0], "applicability": f"Definition of {operation}",
                 "evidence_refs": [page["evidence_ref"]], "cited_ranges": [[path, 1, end]]}
    return [fact], selection


def verified(hint, result, raw):
    pages = result.get("evidence", [])
    return (result.get("id") == hint.publication and len(pages) == 1 and pages[0]["ref"] == hint.path
            and hashlib.sha256(raw).hexdigest() == hint.digest
            and standalone(pages[0]["text"], hint.operation))
