"""Bounded, static source planning for repository maintenance.

The live host and offline verifier run the same planner. Search and range
admission are injected, so discovering an unsuccessful candidate costs a unit
too. No project import, model-supplied path or cached source text is used.
"""

import ast
import re
from pathlib import PurePosixPath

from . import module_targets
from .validation import MAX_SOURCE_BYTES

_NAME = r"[A-Za-z_]\w{0,63}"
_API = re.compile(rf"\b{_NAME}(?:\.{_NAME}){{0,5}}\b", re.ASCII)
_DEF = re.compile(r"^\s*(?:async\s+)?(class|def)\s+([A-Za-z_]\w*)\s*(?:[:(\[])")
_CHANGE = re.compile(r"\b(add|allow|extend|support|implement|fix|change|modify|update|refactor|"
                     r"introduce|expose|preserve|handle|regression|accept|enable|prevent)\b", re.I)
_TEST = re.compile(r"\b(?:tests?|testing|coverage|unittest|pytest)\b", re.I)
_SKIP = {"True", "False", "None", "self", "cls", "int", "float", "str", "list", "dict",
         "tuple", "bytes", "bool", "set", "len", "print", "isinstance", "range", "sorted"}
_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_SYMBOL = (*_FUNCTION, ast.ClassDef)


def needs_context(question, prose):
    return bool(_TEST.search(prose) or re.search(r"\b\w+\.\w+\s*\(", question))


def identifiers(question, prose):
    """Rank explicit API references ahead of unqualified option names or examples."""
    if (len(question) > 8192 or not _CHANGE.search(prose) or chr(96) in prose
            or not module_targets.maintenance(prose) and not _TEST.search(prose)
            or module_targets.refresh_requested(prose) or module_targets.reverse_lookup(prose)
            or re.search(r"\b(?:history|saved finding|invoke|tools?)\b", prose, re.I)
            or "CODE=" in question):
        return ()
    ranked = {}

    def add(name, score, pos):
        if name.split(".")[-1] in _SKIP or name.endswith(("Error", "Exception", ".py")):
            return
        rank = (-score, pos)
        if name not in ranked or rank < ranked[name]:
            ranked[name] = rank

    for match in module_targets.QUOTED.finditer(question):
        token = match[0]
        if not token.startswith(chr(96)) or len(token) > 384:
            continue
        body = token.strip(chr(96)).strip()
        symbol, sep, _ = body.partition("(")
        if _API.fullmatch(symbol) and (not sep or body.endswith(")")):
            add(symbol, 3 + 5 * ("." in symbol) + 3 * bool(sep) + symbol[0].isupper(), match.start())
    for match in _API.finditer(prose):
        name = match[0]
        call = prose[match.end():].lstrip().startswith("(")
        if "." in name or call or "_" in name or (name[0].isupper() and any(c.isupper() for c in name[1:])):
            add(name, 2 + 5 * ("." in name) + 3 * call, match.start())
    return tuple(sorted(ranked, key=ranked.get)[:8])


def _test(path):
    p = PurePosixPath(path)
    return (p.stem.startswith("test_") or p.stem.endswith("_test")
            or any(x in ("test", "tests", "testing") for x in p.parts[:-1]))


def _module(path):
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[0] == "src":
        parts.pop(0)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _qualified(path, prefix):
    module = _module(path)
    return not prefix or module == prefix or module.endswith("." + prefix) or module.startswith(prefix + ".")


def _definitions(tree):
    for node in tree.body:
        if isinstance(node, _SYMBOL):
            yield node.name, node
            if isinstance(node, ast.ClassDef):
                for child in node.body:
                    if isinstance(child, _FUNCTION):
                        yield node.name + "." + child.name, child


def _resolve(tree, path, api):
    matches = []
    for name, node in _definitions(tree):
        if (api == name or (api.endswith("." + name) and _qualified(path, api[:-len(name) - 1]))
                or "." not in api and name.endswith("." + api)):
            matches.append(node)
    return matches[0] if len(matches) == 1 else None


def _locations(blocks, symbol, paths):
    """A truncated literal search cannot establish an unambiguous definition."""
    defs, tests = set(), []
    if sum(len(lines) for _, lines in blocks) >= 120:
        return defs, tests
    for path, lines in blocks:
        if path not in paths or not re.fullmatch(r"[\w./-]+\.py", path):
            continue
        for line in lines:
            number, _, text = line.partition(": ")
            if _test(path):
                if number.isdecimal() and re.search(rf"\b{re.escape(symbol)}\s*\(", text):
                    tests.append((path, int(number)))
                continue
            header = _DEF.match(text)
            if header and header[2] == symbol:
                defs.add(path)
    return defs, tests


def _span(node):
    first = min([node.lineno] + [d.lineno for d in node.decorator_list])
    return first, node.end_lineno


def _read_tree(raw):
    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError("Oversized module")
    text = raw.decode("utf8")
    try:
        return ast.parse(text), text.splitlines()
    except (SyntaxError, RecursionError, OverflowError) as exc:
        raise ValueError("Unsupported Python source") from exc


def _imports(tree, node, path, paths):
    """Find direct imports used by the selected implementation, never execute imports."""
    loaded = {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    here = _module(path).split(".")
    if not path.endswith("/__init__.py"):
        here = here[:-1]
    for stmt in tree.body:
        if not isinstance(stmt, ast.ImportFrom) or not stmt.module or stmt.level > len(here):
            continue
        package = here[:len(here) - stmt.level + 1] if stmt.level else []
        module = ".".join([*package, stmt.module])
        for alias in stmt.names:
            if (alias.asname or alias.name) not in loaded:
                continue
            candidates = [f for f in paths if f != path and not _test(f) and f.endswith(".py")
                          and _module(f) == module]
            if len(candidates) == 1:
                yield candidates[0], alias.name, stmt


def edit_window(lines, node):
    """Prefer an intact small module. Otherwise keep the definition and nearby code."""
    start, end = _span(node)
    sizes = [len(line.encode()) + 1 for line in lines]
    if sum(sizes) <= 7800:
        return 1, len(lines)
    # Grow out from the definition only if its body fits. Never let preceding
    # context displace a signature or the end of a short function.
    room = 7800 - sum(sizes[start - 1:end])
    for _ in range(24):
        if start > 1 and sizes[start - 2] <= room:
            start -= 1
            room -= sizes[start - 1]
        if end < len(lines) and sizes[end] <= room:
            room -= sizes[end]
            end += 1
    return start, end


def edit_info(page, raw):
    """Verify the exact supplied text, including whitespace and overlapping matches."""
    lines = raw.decode("utf8").splitlines()
    start, end, text = page["start_line"], page["end_line"], page["content"]
    if (not 1 <= start <= end <= len(lines) or not text or "[REDACTED]" in text
            or text != "\n".join(lines[start - 1:end])):
        raise ValueError("Invalid edit context")
    source = raw.decode("utf8").replace("\r\n", "\n").replace("\r", "\n")
    if text not in source:
        raise ValueError("Non-literal edit context")
    return {"file_lines": len(lines), "unique_block": source.find(text) == source.rfind(text)}


def plan(names, paths, budget, search, read, *, hint=None, editing=False):
    """Keep the old plan for replay. Editing reserves half the budget for verification."""
    remaining = min(6, budget // 2) if editing else min(7, budget - 2)
    excerpts = []
    room = 11200 if editing else 7200
    cache = {}

    def load(path):
        nonlocal remaining
        if path not in cache:
            remaining -= 1
            cache[path] = _read_tree(read(path))
        return cache[path]

    def include(path, start, end, limit):
        nonlocal remaining, room
        extra = any(p == path for p, _, _ in excerpts)
        if extra and (remaining < 1 or any(p == path and a <= end and b >= start for p, a, b in excerpts)):
            return False
        lines = cache[path][1]
        used = 0
        last = start - 1
        for line in lines[start-1:min(end, start + limit - 1)]:
            cost = len(line.encode()) + 1
            if cost + used > min(7800 if editing and not excerpts else 4600, room):
                break
            last += 1
            used += cost
        if last < start or (last < end and last - start < 3):
            return False
        if extra:
            read(path)
            remaining -= 1
        excerpts.append((path, start, last))
        room -= used
        return True

    for api in names[:1 if hint else 3]:
        if remaining < 2:
            break
        symbol = api.split(".")[-1]
        if hint and hint.operation == api:
            path = hint.path
            tests = []
        else:
            remaining -= 1
            blocks = search(symbol)
            candidates, tests = _locations(blocks, symbol, paths)
            if sum(len(lines) for _, lines in blocks) >= 120 and remaining > 2:
                # A common method can exhaust a broad search before its definition.
                remaining -= 1
                prefix = "class " if symbol[0].isupper() else "def "
                candidates, _ = _locations(search(prefix + symbol), symbol, paths)
            if len(candidates) > 1 and "." in api:
                prefix = api.rsplit(".", 1)[0]
                owner = prefix.split(".")[-1]
                if owner[0].isupper() and remaining > 1:
                    remaining -= 1
                    owners, _ = _locations(search("class " + owner), owner, paths)
                    candidates &= owners
                else:
                    candidates = {p for p in candidates if _qualified(p, prefix)}
            if len(candidates) != 1:
                continue
            path, = candidates
        if path not in paths or _test(path):
            continue
        tree, lines = load(path)
        node = _resolve(tree, path, api)
        if node is None:
            continue
        start, end = edit_window(lines, node) if editing else _span(node)
        if not include(path, start, end, len(lines) if editing else 100):
            continue
        if node.lineno > excerpts[0][2]:
            # A very long decorator alone cannot establish the definition.
            return None, []
        # Include explicitly related public entry points and local callees first.
        called = {x.func.id for x in ast.walk(node) if isinstance(x, ast.Call) and isinstance(x.func, ast.Name)}
        siblings = [n for n in tree.body if isinstance(n, _SYMBOL) and n.name in called]
        for other in [*(_resolve(tree, path, n) for n in names if n != api), *siblings]:
            if len(excerpts) >= 3 or remaining < 2:
                break
            if other and other != node:
                include(path, *_span(other), 52)
        if remaining >= (1 if editing else 2) and room > 500:
            for dep, name, stmt in _imports(tree, node, path, paths):
                if editing and remaining < 2 and not (start <= stmt.lineno <= stmt.end_lineno <= excerpts[0][2]):
                    break
                try:
                    helper = _resolve(load(dep)[0], dep, name)
                except (ValueError, OSError):
                    break
                if helper:
                    include(path, stmt.lineno, stmt.end_lineno, 8)
                    include(dep, *_span(helper), 56)
                break
        if remaining >= 2 + bool(tests) and room > 600:
            # A second explicitly named API may live in a different module.
            for other in names:
                if "." not in other or other == api or _resolve(tree, path, other):
                    continue
                symbol = other.split(".")[-1]
                remaining -= 1
                candidates, _ = _locations(search(symbol), symbol, paths)
                if len(candidates) == 1:
                    dep, = candidates
                    try:
                        sibling = _resolve(load(dep)[0], dep, other)
                    except (ValueError, OSError):
                        break
                    if sibling:
                        include(dep, *_span(sibling), 48)
                break
        if remaining and room > 350 and tests:
            # A nearby test is a convention example, not a claim about coverage.
            test, line = tests[0]
            try:
                test_tree, _ = load(test)
            except (ValueError, OSError):
                return api, excerpts
            functions = [n for n in ast.walk(test_tree) if isinstance(n, _FUNCTION)
                         and n.name.startswith("test") and n.lineno <= line <= n.end_lineno]
            if functions:
                start, end = _span(functions[0])
                if line < start + 28:
                    include(test, start, end, 28)
        return api, excerpts
    return None, []
