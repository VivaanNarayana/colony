"""Conservative, static Python locations for the trusted definition host."""

import ast
import hashlib
import re
import symtable

from .task_definitions import _full_citation
from .validation import MAX_SOURCE_BYTES


def operation(question):
    names = set(re.findall(r"\b([a-zA-Z_]\w*)\(", question))
    # Materializing an iterator or viewing mapping items does not identify a second target.
    names -= {"list", "tuple", "sorted", "dict", "set", "items", "keys", "values"}
    if len(names) == 1:
        name, = names
        if len(name) <= 64:
            return name


def discover(search, name, *, legacy=False):
    """Find a unique candidate in one charged literal search. plan() verifies the AST."""
    prefix = "def " + name
    # Old receipts must replay the narrower query, including its truncation boundary.
    query = prefix + "(" if legacy else prefix
    blocks = search(query)
    if sum(len(lines) for _, lines in blocks) >= 120:
        return None
    # Check the delimiter locally so a longer name, method or call cannot win.
    header = re.compile(re.escape(prefix) + (r"\(" if legacy else r"[ \t]*[(\[]"))
    paths = {path for path, lines in blocks if re.fullmatch(r"[\w./-]+\.py", path)
             and any(header.match(line.partition(": ")[2]) for line in lines)}
    return next(iter(paths)) if len(paths) == 1 else None


def active(client, hint, *, retry_read=False):
    """Require the original unchanged publication and its authorized source binding."""
    from .client import MemoryUnavailable

    try:
        try:
            record = client.memory_inspect(hint.publication, hint.namespace)
        except MemoryUnavailable as error:
            if not retry_read or not error.transport:
                return False
            # Repeat only the idempotent metadata read. A second miss falls
            # back to charged source discovery. Never retry a publication.
            record = client.memory_inspect(hint.publication, hint.namespace)
        sources = record["sources"]
        expected = {hint.path: hint.digest}
        if hint.helper:
            if not hint.helper_digest or hint.helper == hint.path:
                return False
            expected[hint.helper] = hint.helper_digest
        return (record["id"] == hint.publication and record["namespace"] == hint.namespace
                and record["memory"]["state"] == "active" and record["memory"]["revision"] == 0
                and len(sources) == len(expected)
                and {s["ref"]: s["content_hash"] for s in sources} == expected)
    except Exception:
        # Memory is optional. Missing pull permission, expired data or transport errors are misses.
        return False


def _bindings(node):
    if isinstance(node, (ast.ImportFrom, ast.Import)):
        return {a.asname or a.name.split(".")[0] for a in node.names}
    if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
        return {node.name}
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    return set()


def _span(node):
    decorators = getattr(node, "decorator_list", ())
    return (decorators[0].lineno if decorators else node.lineno), node.end_lineno


def function_scope(symbols, node):
    """Locate the function body, descending through PEP 695's type parameter scope."""
    def match(parent):
        matches = [s for s in parent.get_children()
                   if s.get_name() == node.name and s.get_lineno() == node.lineno]
        return matches[0] if len(matches) == 1 else None

    scope = match(symbols)
    if scope is not None and getattr(node, "type_params", ()) and not isinstance(scope, symtable.Function):
        scope = match(scope)
    return scope if isinstance(scope, symtable.Function) else None


def _scope_globals(text, node):
    # Nested scopes and comprehensions can capture other globals. Keep the broad
    # plan in those cases rather than subtracting names from the wrong scope.
    try:
        scope = function_scope(symtable.symtable(text, "<source>", "exec"), node)
        if scope is not None and not scope.get_children():
            return set(scope.get_globals())
    except (SyntaxError, ValueError, RecursionError):
        pass
    return None


def plan(raw, name, limit, *, scoped=False):
    """Anchor first, then bounded module dependencies. Never certify behavioral completeness."""
    if len(raw) > MAX_SOURCE_BYTES or not 1 <= limit <= 4:
        return []
    try:
        text = raw.decode("utf-8")
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return []
    roots = [n for n in tree.body if name in _bindings(n)]
    # Stub-only overloads preceding a single concrete body do not implement the call.
    while len(roots) > 1 and isinstance(roots[0], ast.FunctionDef):
        stub = roots[0]
        if not (len(stub.decorator_list) == 1 and isinstance(stub.decorator_list[0], ast.Name)
                and stub.decorator_list[0].id == "overload" and len(stub.body) == 1
                and isinstance(stub.body[0], ast.Expr) and isinstance(stub.body[0].value, ast.Constant)
                and stub.body[0].value.value is Ellipsis):
            break
        roots.pop(0)
    if len(roots) != 1 or not isinstance(roots[0], ast.FunctionDef):
        return []
    lines = text.splitlines()
    selected = [roots[0]]
    total = 0
    spans = []
    # Bound expansion even in modules with many shadowed assignments.
    for node in selected:
        a, b = _span(node)
        size = sum(len(line.encode()) + 1 for line in lines[a-1:b])
        if b - a >= 120 or total + size > 6400:
            if node is roots[0]:
                return []
            continue
        total += size
        spans.append((a, b))
        if len(spans) == limit:
            break
        # Exclude type annotations and focus on globals used by executable expressions.
        body = node.body if isinstance(node, ast.FunctionDef) else [node]
        loaded = {n.id for stmt in body for n in ast.walk(stmt)
                  if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        if isinstance(node, ast.FunctionDef):
            defaults = node.args.defaults + node.args.kw_defaults
            if scoped:
                global_names = _scope_globals(text, node)
                if global_names is not None:
                    loaded &= global_names
                # Defaults and decorators run in the defining scope.
                defaults = defaults + node.decorator_list
            loaded.update(n.id for expr in defaults if expr
                          for n in ast.walk(expr) if isinstance(n, ast.Name))
            if not scoped:
                loaded -= {n.arg for n in ast.walk(node.args) if isinstance(n, ast.arg)}
        for dep in tree.body:
            if len(selected) >= 16:
                break
            if dep not in selected and loaded & _bindings(dep):
                selected.append(dep)
    return spans


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def selection(name, page, answer, dependency=None):
    if not (isinstance(answer, dict) and isinstance(answer.get("facts"), list) and answer["facts"]
            and all(isinstance(f, str) and f.strip() for f in answer["facts"])
            and isinstance(answer.get("sources"), list)):
        return None
    path, a, b = page["path"], page["start_line"], page["end_line"]
    if not any(_full_citation(c, path, b, a) for c in answer["sources"]):
        return None
    fact = f"{name} is defined in {path} (lines {a}-{b})."
    refs, ranges = [page["evidence_ref"]], [[path, a, b]]
    if dependency:
        binding, helper = dependency
        for item in (binding, helper):
            ref, start, end = item["path"], item["start_line"], item["end_line"]
            if not any(_full_citation(c, ref, end, start) for c in answer["sources"]):
                return None
            ranges.append([ref, start, end])
            refs.append(item["evidence_ref"])
        fact += f" Imported definition in {ref} (lines {start}-{end}), bound at {path}:{binding['start_line']}."
    return [fact], {
        "fact_indices": [0], "applicability": f"Definition of {name}",
        "evidence_refs": refs, "cited_ranges": ranges,
    }
