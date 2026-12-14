"""Bounded source selection for saved findings and read-only follow-ups."""

import ast
import re

from pydantic_core import to_json

RECALL_PREFERENCE = "colony-recall-dependency"
CALLER_PREFERENCE = "colony-followup-caller"
MAX_RECALL_BYTES = 512
SAME_SETUP = re.compile(
    r"(?:(?:for|with|given|using|under|in) the same|as before|as previously discussed)\b", re.I,
)


def _called_import_paths(span):
    """Find direct calls to imported functions in a small, visible module prefix.

    Only flat modules and straight-line function bodies are supported. This is a
    navigation hint, so ambiguous syntax can be skipped without fetching bytes.
    """
    ref, text = span["ref"], span["text"]
    if (span["line"] != 1 or len(text) > 4096 or not ref.endswith(".py")
            or not ref.removesuffix(".py").isidentifier()):
        return set()
    try:
        body = ast.parse(text).body
    except (SyntaxError, ValueError, RecursionError):
        return set()

    imports = {}
    functions = []
    defined = set()
    for node in body:
        if isinstance(node, ast.ImportFrom) and not node.level and node.module.isidentifier():
            for alias in node.names:
                name = alias.asname or alias.name
                if name == "*" or name in defined:
                    return set()
                defined.add(name)
                imports[name] = node.module + ".py"
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name not in defined:
            defined.add(node.name)
            functions.append(node)
        else:
            return set()

    paths = set()
    for fn in functions:
        if not all(isinstance(stmt, (ast.Assign, ast.Expr, ast.Return)) for stmt in fn.body):
            continue
        # Function parameters and assignments can shadow a module-level import.
        local = {arg.arg for arg in ast.walk(fn.args) if isinstance(arg, ast.arg)}
        local.update(n.id for n in ast.walk(fn)
                     if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        for stmt in fn.body:
            call = stmt.value
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
                name = call.func.id
                if name in imports and name not in local:
                    paths.add(imports[name])
    return paths


def suggested_path(evidence, refs, validated):
    """Choose one missing attached file from direct calls in delivered evidence."""
    usable = {s["ref"] for s in evidence if s.get("complete_file") or s["text"].strip()}
    missing = (refs & validated) - usable
    if not missing:
        return None
    called = set()
    for span in evidence:
        if span["ref"] in validated:
            called.update(_called_import_paths(span))
    targets = called & missing
    if len(targets) != 1:
        return None
    path = targets.pop()
    hint = {"suggested_read": {"path": path}}
    if path.removesuffix(".py") + "/__init__.py" in refs or len(to_json(hint)) > 128:
        return None
    return path


def _module(text):
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


def _function(module, name):
    functions = [node for node in module.body
                 if isinstance(node, ast.FunctionDef) and node.name == name]
    if len(functions) == 1 and not functions[0].decorator_list:
        return functions[0]
    return None


def _uses_setup(module, resolver, setup):
    """Only accept a named configuration read by the resolver from its input."""
    if len(resolver.body) != 1 or not isinstance(resolver.body[0], ast.Return):
        return False
    params = {p.arg for p in (*resolver.args.posonlyargs, *resolver.args.args)}
    lookups = {call.func.value.id for call in ast.walk(resolver.body[0])
               if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
               and call.func.attr == "get" and isinstance(call.func.value, ast.Name)
               and call.args and isinstance(call.args[0], ast.Name) and call.args[0].id in params}
    for node in module.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in lookups - params and isinstance(node.value, ast.Dict)):
            continue
        if any(isinstance(key, ast.Constant) and key.value == setup and isinstance(value, ast.Dict)
               for key, value in zip(node.value.keys, node.value.values, strict=True)):
            return True
    return False


def _passes_config(module, consumer, config, consumer_path, config_path, setup=None):
    """Recognize a direct resolver assignment and a return call using its unmodified values."""
    imports = {}
    functions = []
    for node in module.body:
        if isinstance(node, ast.FunctionDef) and not node.decorator_list:
            functions.append(node)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                local = alias.asname or alias.name
                if local in imports or local == "*":
                    return False
                imports[local] = (node.module + ".py", alias.name)
        else:
            return False
    if len(functions) != 1 or len(functions[0].body) != 2:
        return False
    fn = functions[0]
    assign, ret = fn.body
    if (not isinstance(assign, ast.Assign) or len(assign.targets) != 1
            or not isinstance(assign.targets[0], ast.Name) or not isinstance(ret, ast.Return)):
        return False
    resolve, invoke = assign.value, ret.value
    if not all(isinstance(call, ast.Call) and isinstance(call.func, ast.Name) for call in (resolve, invoke)):
        return False
    var = assign.targets[0].id
    parameters = {arg.arg for arg in ast.walk(fn.args) if isinstance(arg, ast.arg)}
    shadowed = parameters | {fn.name, var}
    # A substituted literal or computed resolver input changes which configuration is selected.
    inputs = [arg.value if isinstance(arg, ast.Attribute) else arg for arg in resolve.args]
    if (resolve.keywords or not inputs or var in parameters
            or not all(isinstance(arg, ast.Name) and arg.id in parameters for arg in inputs)):
        return False
    if resolve.func.id in shadowed or invoke.func.id in shadowed:
        return False
    config_ref, resolver = imports.get(resolve.func.id, (None, None))
    loop_ref, loop = imports.get(invoke.func.id, (None, None))
    resolve_fn = _function(config, resolver)
    if (config_ref != config_path or loop_ref != consumer_path or resolve_fn is None
            or (setup is not None and not _uses_setup(config, resolve_fn, setup))):
        return False
    target = _function(consumer, loop)
    if target is None or target.args.vararg or target.args.kwarg or target.args.kwonlyargs:
        return False
    params = [a.arg for a in (*target.args.posonlyargs, *target.args.args)]
    if len(invoke.args) > len(params) or any(kw.arg is None for kw in invoke.keywords):
        return False
    arguments = list(zip(params[:len(invoke.args)], invoke.args, strict=True)) + [(kw.arg, kw.value) for kw in invoke.keywords]
    if (len(arguments) != len(params) or set(dict(arguments)) != set(params)
            or any(kw.arg in {a.arg for a in target.args.posonlyargs} for kw in invoke.keywords)):
        return False
    numeric_keys = {k.value for node in ast.walk(config) if isinstance(node, ast.Dict)
                    for k, v in zip(node.keys, node.values, strict=True) if isinstance(k, ast.Constant)
                    and isinstance(k.value, str) and isinstance(v, ast.Constant) and type(v.value) in (int, float)}
    required = numeric_keys.intersection(params)
    forwarded = set()
    for name, expr in arguments:
        if (isinstance(expr, ast.Subscript) and isinstance(expr.value, ast.Name)
                and expr.value.id == var and isinstance(expr.slice, ast.Constant) and expr.slice.value == name):
            forwarded.add(name)
        elif not (isinstance(expr, (ast.Name, ast.Constant))
                  or (isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name))):
            return False
    return bool(required) and required <= forwarded


def followup_caller(evidence, files, refs, *, setup=None):
    """Find one attached flat Python caller; all inspected text is already hash-checked and scrubbed."""
    if len(evidence) != 2 or any(span["line"] != 1 for span in evidence):
        return None
    loop, config = (span["ref"] for span in evidence)
    if loop == config or not all(ref.endswith(".py") and ref[:-3].isidentifier() for ref in (loop, config)):
        return None
    modules = [ref for ref in refs if ref.endswith(".py") and ref not in {loop, config}]
    if any(ref[:-3] + "/__init__.py" in refs for ref in (loop, config)):
        return None
    candidates = []
    for ref in modules:
        if ref not in files:
            return None  # An unexamined attachment could be another caller.
        module = _module(files[ref])
        if module is None:
            return None
        imported = {node.module + ".py" for node in ast.walk(module)
                    if isinstance(node, ast.ImportFrom) and node.module and not node.level}
        imported.update(alias.name + ".py" for node in ast.walk(module) if isinstance(node, ast.Import)
                        for alias in node.names)
        if {loop, config} <= imported:
            candidates.append((ref, module))
    if len(candidates) != 1:
        return None
    ref, module = candidates[0]
    consumed, resolved = (_module(span["text"]) for span in evidence)
    if (consumed and resolved and ref[:-3].isidentifier()
            and _passes_config(module, consumed, resolved, loop, config, setup)):
        return ref
    return None


def followup_setup(question):
    """Only a named setup can be reconstructed after an empty lookup."""
    prefix = SAME_SETUP.match(question)
    if prefix is None:
        return None
    match = re.match(r"\s+([a-z][\w-]*)(?:\s+(?:job|request))?\s+setup\s*,",
                     question[prefix.end():], re.I)
    return match[1] if match else None


def followup_trace_matches(question, pages):
    """Require an attached caller, its loop and configuration with the named key."""
    setup = followup_setup(question)
    if not setup or len(pages) != 3 or not all(p.get("complete_file") is True
                                             and isinstance(p.get("content"), str) for p in pages):
        return False
    caller, *deps = pages
    for loop, config in (deps, reversed(deps)):
        spans = [{"ref": p["path"], "line": 1, "text": p["content"]} for p in (loop, config)]
        path = caller["path"]
        if followup_caller(spans, {path: caller["content"]}, {path}, setup=setup) == path:
            return True
    return False
