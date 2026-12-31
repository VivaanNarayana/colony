"""Conservative routing for named Python calls. Never execute snippets or import modules."""

import ast
import re
import symtable
from pathlib import PurePosixPath

from . import module_spans

QUOTED = re.compile(
    r'`+[^`]*`+|"(?:[^"\\]|\\.)*"|“[^”]*”|'
    r"(?<!\w)(?i:br|rb|[bru])?'(?:[^'\\\n]|\\.)+'(?!\w)|‘[^’]*’"
)
_CALL = re.compile(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)[ \t]*\(")
_WRAPPERS = {"list", "tuple", "sorted", "dict", "set", "items", "keys", "values"}
_INTENT = re.compile(
    r"\b(explain|evaluate|compute|returns?|results?|outputs?|yields?|what does)\b", re.I
)
_MAINTENANCE = re.compile(
    r"\b(?:implement|add|fix|refactor|replace|rewrite|simplify|remove|diagnose|debug|trace|investigate|"
    r"discrepancy|regression|root cause|cross[- ]module)\b", re.I
)
_REFRESH = re.compile(
    r"\b(?:re-?(?:read|check|open)|refresh|verify|verification|again|changed|since|"
    r"after capture|progress|updates|interim|changes|latest|previously|"
    r"history|diff|recent|call sites|across the repository|repository[- ]wide)\b", re.I
)


def refresh_requested(prose):
    return bool(_REFRESH.search(prose))


def reverse_lookup(prose):
    return re.search(
        r"\b(?:who|what)\s+calls\b|\b(?:find|identify|locate|list|all)\s+(?:the\s+)?callers?\b"
        r"|\bcall sites\b", prose, re.I
    )


def maintenance(prose):
    """A local code proposal or forward trace still needs current source.

    Never use this exception to answer change-history or reverse-call questions.
    It applies to fresh reads only, not to a previously saved answer.
    """
    imperative = re.search(r"(?:^|[.,;]\s+)(?:please\s+)?(?:change|update)\s+", prose, re.I)
    if not (_MAINTENANCE.search(prose) or imperative) or _REFRESH.search(prose):
        return False
    # A request to explain a proposed change is distinct from a change check.
    stripped = re.sub(r"\b(?:explain|describe|justify|summarize)\s+(?:the|your|this)\s+change\b",
                      "", prose, flags=re.I)
    return not re.search(r"\b(?:check|detect|any|last|a|the|recent|for)\s+(?:code\s+)?change\b",
                         stripped, re.I)


def lean_target(question, prose, paths):
    result = target(question, prose, paths)
    if (result or not isinstance(question, str) or len(question) > 8192
            or not maintenance(prose) or not _CALL.search(prose)):
        return result
    # Markdown identifiers in surrounding prose are not additional calls.
    # Still reject malformed quotes, qualified names and executable snippets.
    cleaned = QUOTED.sub(
        lambda m: "…" if re.fullmatch(r"\x60[A-Za-z_]\w*\x60", m[0]) else m[0], question
    )
    return target(cleaned, prose, paths) if cleaned != question else None


def _module_path(module, paths):
    base = module.replace(".", "/")
    candidates = {
        prefix + base + suffix for prefix in ("", "src/") for suffix in (".py", "/__init__.py")
    }
    folded = {c.casefold() for c in candidates}
    matches = [p for p in paths if isinstance(p, str) and p.casefold() in folded]
    if len(matches) == 1 and matches[0] in candidates and matches[0].endswith(base + ".py"):
        return matches[0]


def _after_sentence(prefix):
    """A dot with surrounding spaces can be attribute access, as can pkg. fn()."""
    if not prefix[-1:].isspace():
        return False
    before = prefix.rstrip()[:-1]
    if not before or before[-1].isspace() or not _INTENT.search(before):
        return False
    # Accept clear prose boundaries, never strip an arbitrary module qualifier.
    return bool(
        re.search(
            r"(?<![\w.])(?:results?|outputs?|returns?|values?|expressions?|calls?|examples?|"
            r"lines?|sources?|citations?|order|implementation|behavior|following|explain|"
            r"evaluate|compute)$",
            before,
            re.I,
        )
    )


def target(question, prose, paths):
    """Return a bare name and optional mandatory path. Prose excludes quoted data."""
    # Only unmatched backticks survive the same quote masking used for call discovery.
    if not isinstance(question, str) or len(question) > 8192 or "`" in prose:
        return None
    names = set()
    for m in _CALL.finditer(prose):
        name = m[1]
        if name in _WRAPPERS:
            continue
        prefix = prose[: m.start()]
        if prefix.rstrip().endswith(".") and not _after_sentence(prefix):
            return None
        names.add(name)
    if "`" in question:
        for match in QUOTED.finditer(question):
            if not match[0].startswith("`"):
                continue  # Backticks inside quoted arguments are data.
            if "``" in match[0] or not _INTENT.search(prose):
                return None
            snippet = match[0][1:-1]
            if not snippet or len(snippet) > 512 or "\n" in snippet or "#" in snippet:
                return None
            try:
                expr = ast.parse(snippet.strip(), mode="eval").body
            except (SyntaxError, ValueError, RecursionError):
                return None
            if not isinstance(expr, ast.Call):
                return None
            # Only one direct call with data arguments, never arbitrary code or prose.
            if any(
                isinstance(n, (ast.Lambda, ast.NamedExpr, ast.comprehension, ast.JoinedStr))
                or (isinstance(n, ast.Call) and n is not expr)
                for n in ast.walk(expr)
            ):
                return None
            name = ast.get_source_segment(snippet.strip(), expr.func)
            if not name or not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", name):
                return None
            names.add(name)
    if len(names) != 1:
        return None
    (qualified,) = names
    module, _, name = qualified.rpartition(".")
    if len(name) > 64 or name in _WRAPPERS:
        return None
    path = _module_path(module, paths) if module else None
    if module and not path:
        return None
    return name, path


def trace_plan(raw, path, spans, paths):
    """Reserve a page for an unambiguous forward import, even in a busy module."""
    if len(spans) < 2:
        return spans
    link = dependency(raw, path, spans, paths, find_binding=True)
    if not link:
        return spans
    binding = link[2]
    lines = raw.decode().splitlines()
    selected = [spans[0], binding]
    if binding[1] - binding[0] >= 120:
        return spans
    size = sum(len(line.encode()) + 1 for a, b in selected for line in lines[a - 1:b])
    if size > 6400:
        return spans
    if binding in spans and len(spans) <= 3:
        return spans
    return selected


def dependency(raw, path, spans, paths, *, find_binding=False):
    """One visible, unconditional import binding and one direct global call."""
    if len(spans) < 2 or (len(spans) >= 4 and not find_binding) or not paths:
        return None
    text = raw.decode()
    try:
        tree = ast.parse(text)
        symbols = symtable.symtable(text, path, "exec")
    except (SyntaxError, ValueError, RecursionError):
        return None
    root = next(
        (
            n
            for n in tree.body
            if isinstance(n, ast.FunctionDef) and module_spans._span(n) == spans[0]
        ),
        None,
    )
    if root is None or any(
        isinstance(
            n, (ast.Lambda, ast.ClassDef, ast.AsyncFunctionDef, ast.comprehension, ast.FunctionDef)
        )
        and n is not root
        for n in ast.walk(root)
    ):
        return None
    scope = module_spans.function_scope(symbols, root)
    if scope is None:
        return None
    calls = {
        n.func.id
        for stmt in root.body
        for n in ast.walk(stmt)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    calls &= set(scope.get_globals())
    candidates = []
    if any(isinstance(n, ast.alias) and n.name == "*" for n in ast.walk(tree)):
        return None
    for node in tree.body:
        if (
            not isinstance(node, ast.ImportFrom)
            or not node.module
            or (not find_binding and module_spans._span(node) not in spans)
        ):
            continue
        for alias in node.names:
            local = alias.asname or alias.name
            if local not in calls:
                continue
            if sum(local in module_spans._bindings(n) for n in ast.walk(tree)) != 1:
                return None
            if symbols.lookup(local).is_assigned():
                return None
            if node.level:
                parts = PurePosixPath(path).parent.parts
                if node.level > len(parts) or (parts[0] == "src" and node.level >= len(parts)):
                    return None
                base = "/".join(
                    (*parts[: len(parts) - node.level + 1], node.module.replace(".", "/"))
                )
                matches = [
                    p
                    for p in paths
                    if isinstance(p, str)
                    and p.casefold()
                    in {(base + ".py").casefold(), (base + "/__init__.py").casefold()}
                ]
                resolved = base + ".py" if matches == [base + ".py"] else None
            else:
                resolved = _module_path(node.module, paths)
            if resolved and resolved != path:
                candidates.append((resolved, alias.name, module_spans._span(node)))
    return candidates[0] if len(candidates) == 1 else None


def helper_range(root, spans, helper, name):
    """Keep the combined 6,400-byte ceiling and one range for the helper."""
    plan = module_spans.plan(helper, name, 1)
    if plan:
        lines = root.decode().splitlines()
        size = sum(len(line.encode()) + 1 for a, b in spans for line in lines[a - 1 : b])
        a, b = plan[0]
        size += sum(len(line.encode()) + 1 for line in helper.decode().splitlines()[a - 1 : b])
        if size <= 6400:
            return a, b
