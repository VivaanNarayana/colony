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


def candidate(workflow, operations, history):
    if len(operations) != 1 or not history or len(history) > 256 or workflow.repository_id is not None:
        return None
    root = str(Path(workflow.repo).resolve())
    matches = [h for h in history if isinstance(h, Definition) and h.operation in operations
               and h.namespace == workflow.namespace and h.root == root and h.publication]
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


def select_definition(operation, pages, answer):
    """Accept one full-file citation from a frozen, public structured answer."""
    if (not operation or len(pages) != 1 or not isinstance(answer, dict)
            or not isinstance(answer.get("facts"), list) or not answer["facts"]
            or not all(isinstance(f, str) and f.strip() for f in answer["facts"])
            or not isinstance(answer.get("sources"), list) or len(answer["sources"]) != 1):
        return None
    page = pages[0]
    path = page["path"]
    citation = answer["sources"][0]
    if (not isinstance(citation, str) or not re.fullmatch(r"[\w./-]+\.py", path)
            or not page.get("complete_file") or page["start_line"] != 1
            or not standalone(page["content"], operation)):
        return None
    end = page["end_line"]
    pattern = re.escape(path) + r"(?:\s*:\s*|,?\s+lines?\s+)1\s*[-\u2013:]\s*" + str(end)
    if not re.fullmatch(pattern, citation.translate(str.maketrans("", "", "[]\x60")).strip(), re.I):
        return None
    fact = f"{operation} is defined in {path} (lines 1-{end})."
    selection = {"fact_indices": [0], "applicability": f"Definition of {operation}",
                 "evidence_refs": [page["evidence_ref"]], "cited_ranges": [[path, 1, end]]}
    return [fact], selection


def verified(hint, result, raw):
    pages = result.get("evidence", [])
    return (result.get("id") == hint.publication and len(pages) == 1 and pages[0]["ref"] == hint.path
            and hashlib.sha256(raw).hexdigest() == hint.digest
            and standalone(pages[0]["text"], hint.operation))
