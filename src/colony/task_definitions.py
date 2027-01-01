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
    helper: str | None = None
    helper_digest: str | None = None


class DefinitionHistory:
    """Trusted host state. Allocate one per authorized workspace and comparison arm."""

    def __init__(self):
        self._entries = ()

    def __iter__(self):
        return iter(self._entries)

    def __len__(self):
        return len(self._entries)

    def record(self, hint):
        if not isinstance(hint, Definition) or not hint.publication:
            raise ValueError("Expected a stored definition")
        if len(self._entries) > 256:  # Preserve overflow so matching continues to fail closed.
            return
        self._entries = tuple(h for h in self._entries if h != hint) + (hint,)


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
    return definition_span(text, operation) is not None


def definition_span(text, operation):
    """Narrow by design. Never execute source, include literals or infer behavior."""
    if not operation or len(text) > 16000 or "[REDACTED]" in text:
        return None
    try:
        tree = ast.parse(text)
    except (ValueError, SyntaxError, RecursionError):
        return None
    names = set()
    allowed = {"min", "max", "len", "divmod", "str", "int", "abs", "sum", "round",
               "sorted", "dict", "list", "tuple", "set", "zip", "range", "enumerate"}
    target = None
    for fn in tree.body:
        if (not isinstance(fn, ast.FunctionDef) or fn.name in names | allowed
                or fn.decorator_list or fn.returns or getattr(fn, "type_params", ())
                or any(isinstance(n, ast.arg) and n.annotation for n in ast.walk(fn))
                or any(v is not None and not isinstance(v, ast.Constant)
                       for v in fn.args.defaults + fn.args.kw_defaults)
                or not _independent(fn, allowed)):
            return None
        names.add(fn.name)
        if fn.name == operation:
            target = fn.lineno, fn.end_lineno
    return target


def _independent(fn, allowed):
    local = {n.arg for n in ast.walk(fn) if isinstance(n, ast.arg)}
    local.update(n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    for node in ast.walk(fn):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef,
                             ast.AsyncFunctionDef)) or (isinstance(node, ast.FunctionDef) and node is not fn):
            return False
        if isinstance(node, ast.Name) and node.id not in local | allowed:
            return False
    return True


def imported_root(text, operation):
    """Recognize a small entry point, never an independently publishable definition."""
    if not operation or len(text) > 2048 or "[REDACTED]" in text:
        return False
    try:
        *imports, fn = ast.parse(text).body
    except (ValueError, SyntaxError, RecursionError):
        return False
    return (1 <= len(imports) <= 2 and isinstance(fn, ast.FunctionDef) and fn.name == operation
            and not fn.decorator_list and all(
                isinstance(node, ast.ImportFrom) and not node.level and node.module.isidentifier()
                and all(alias.name != "*" for alias in node.names) for node in imports))


def direct_imports(page, operation, paths):
    """Map unshadowed direct calls to flat modules in the host's bounded scope."""
    from .task_startup import _disclosable_name

    if (not paths or "/" in page["path"] or not imported_root(page["content"], operation)
            or len({path.casefold() for path in paths}) != len(paths)):
        return {}
    *imports, fn = ast.parse(page["content"]).body
    if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                          ast.Global, ast.Nonlocal, ast.Import, ast.ImportFrom)) and n is not fn
           for n in ast.walk(fn)):
        return {}
    calls = {n.func.id for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    bound = {n.arg for n in ast.walk(fn) if isinstance(n, ast.arg)} | {fn.name}
    bound.update(n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load))
    result = {}
    for node in imports:
        path = node.module + ".py"
        if (path == page["path"] or path not in paths or not _disclosable_name(path)
                or node.module + "/__init__.py" in paths):
            return {}
        for alias in node.names:
            local = alias.asname or alias.name
            if local in bound or local not in calls:
                return {}
            bound.add(local)
            result.setdefault(path, []).append(alias.name)
    return result


def next_import(root, pages, expected, paths):
    """A one-file first hop can spend the unused slot on one distinct helper."""
    if not pages or len(expected) != 1 or len(pages) != 1:
        return {}
    symbols, = expected.values()
    if len(symbols) != 1:
        return {}
    targets = direct_imports(pages[0], symbols[0], paths)
    if len(targets) != 1 or root["path"] in targets or targets.keys() & expected.keys():
        return {}
    return targets


def import_pages_valid(pages, expected):
    """Accept complete, bounded definitions only. A helper may itself need another read."""
    if not isinstance(pages, list) or len(pages) != len(expected):
        return False
    for page, (path, symbols) in zip(pages, expected.items(), strict=True):
        if (not isinstance(page, dict) or page.get("path") != path or not page.get("evidence_ref")
                or page.get("complete_file") is not True or page.get("start_line") != 1
                or not isinstance(page.get("content"), str) or len(page["content"].encode()) > 2048
                or not all(standalone(page["content"], name) or imported_root(page["content"], name)
                           for name in symbols)):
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


def _full_citation(citation, path, end, start=1):
    """Parse one exact citation. Never use the optional annotation as evidence."""
    if not isinstance(citation, str) or len(citation) > 1024 or len(citation.splitlines()) != 1:
        return False
    name = re.escape(path)
    location = rf"(?:{name}|`{name}`)(?:\s*:\s*|,?\s+(?i:lines?)\s+){start}\s*[-–:]\s*{end}"
    match = re.fullmatch(
        rf"(?:{location}|\[{location}\]|`{location}`)(?:\.|(?:[.:]|\s+—)\s+(?P<note>.{{1,384}})|\s+\((?P<annotation>[^()]+)\)\.?)?",
        citation.strip(),
    )
    if not match:
        return False
    note = match["note"] or match["annotation"]
    if note and len(note) > 384:
        return False
    if not note:
        return True
    # Allow a literal list of identifiers in inline code, never paths or ranges.
    note = re.sub(r"`\[[A-Za-z_]\w*(?:, +[A-Za-z_]\w*)+\]`", "list", note)
    # Reject additional source references, ranges and malformed markup.
    return (note.count("`") % 2 == 0 and not re.search(
        r"[\[\]\\]|\w+\.\w+|\b(?:lines?|L)\s*\d|\d\s*[-–:]\s*\d|:\s*\d", note, re.I
    ))


def unique_pages(operation, pages):
    """Ignore unrelated reads, never competing definitions or conflicting versions."""
    if not operation or len(pages) <= 1:
        return pages
    candidates = {}
    for page in pages:
        if not page.get("complete_file") or page.get("start_line") != 1:
            return pages
        if not page["path"].endswith(".py"):
            continue
        try:
            tree = ast.parse(page["content"])
        except (SyntaxError, ValueError, RecursionError):
            return pages
        if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
               and n.name == operation for n in ast.walk(tree)):
            candidates[page["path"], page["content"]] = page
    if len(candidates) != 1:
        return pages
    chosen, = candidates.values()
    if any(p["path"] == chosen["path"] and p["content"] != chosen["content"] for p in pages):
        return pages
    return [chosen]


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
    start, end = definition_span(page["content"], operation)
    if not _full_citation(answer["sources"][0], page["path"], end, start):
        return "citation_format"
    return None


def select_definition(operation, pages, answer):
    """Accept one full-file citation from a frozen, public structured answer."""
    if selection_reason(operation, pages, answer):
        return None
    page = pages[0]
    path = page["path"]
    start, end = definition_span(page["content"], operation)
    fact = f"{operation} is defined in {path} (lines {start}-{end})."
    selection = {"fact_indices": [0], "applicability": f"Definition of {operation}",
                 "evidence_refs": [page["evidence_ref"]], "cited_ranges": [[path, start, end]]}
    return [fact], selection


def verified(hint, result, raw):
    pages = result.get("evidence", [])
    return (result.get("id") == hint.publication and len(pages) == 1 and pages[0]["ref"] == hint.path
            and hashlib.sha256(raw).hexdigest() == hint.digest
            and standalone(pages[0]["text"], hint.operation))
