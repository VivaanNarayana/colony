"""Bounded source selection for explicit saved-finding recall."""

import ast
import hashlib
import os
import stat
from importlib.machinery import EXTENSION_SUFFIXES, BuiltinImporter, FrozenImporter, all_suffixes
from typing import NamedTuple

from pydantic_core import to_json

from colony.validation import repo_contents, repo_file

RECALL_PREFERENCE = "colony-recall-dependency"
RECALL_BOUNDS_PREFERENCE = "colony-recall-bounds"
RECALL_ATTACHMENT_HEADER = "Colony-Recall-Attachment"
MAX_RECALL_BYTES = 512
MAX_RECALL_SELECTOR_BYTES = 4096


class RecallDependency(NamedTuple):
    path: str
    selectors: tuple[str, ...]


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


def _can_rule_out_file(root, ref, path_allowed):
    if path_allowed is not None and path_allowed(ref) is not True:
        return False
    try:
        entry = (root / ref).lstat()
    except FileNotFoundError:
        return True
    # A plain directory cannot load as a file. A link or reparse point is ambiguous.
    return stat.S_ISDIR(entry.st_mode) and not (
        getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def flat_module_available(root, path, path_allowed=None):
    """Check this candidate without reading code or following package-directory links."""
    if root is None:
        return False
    package = path.removesuffix(".py")
    # These standard finders precede filesystem modules and do not load code.
    try:
        if BuiltinImporter.find_spec(package) or FrozenImporter.find_spec(package):
            return False
        if path_allowed is not None and (
            path_allowed(path) is not True or path_allowed(package) is not True
        ):
            return False
        if not stat.S_ISREG((root / path).lstat().st_mode):
            return False
        # FileFinder tries extension loaders before the source loader.
        if not all(_can_rule_out_file(root, package + suffix, path_allowed) for suffix in EXTENSION_SUFFIXES):
            return False
        try:
            directory = (root / package).lstat()
        except FileNotFoundError:
            return True
        if stat.S_ISLNK(directory.st_mode) or (
            getattr(directory, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            return False
        if stat.S_ISDIR(directory.st_mode):
            return all(_can_rule_out_file(root, f"{package}/__init__{suffix}", path_allowed)
                       for suffix in all_suffixes())
        return True
    except Exception:
        # Filesystem and host-policy failures only disable optional enrichment.
        return False


def _recall_path_policy(path, path_allowed, attachment_allowed):
    def source_only(ref):
        return (
            ref == path
            and (path_allowed is None or path_allowed(ref) is True)
            and (attachment_allowed is None or attachment_allowed(ref) is True)
        )

    return source_only


def recall_source_matches(
    root, path, content_hash, path_allowed=None, *, attachment_allowed=None, max_bytes=MAX_RECALL_BYTES,
):
    """Match a bounded read of exactly one authorized caller source."""
    if root is None:
        return False
    try:
        allowed = _recall_path_policy(path, path_allowed, attachment_allowed)
        _, data = repo_contents(root, path, path_allowed=allowed, max_bytes=max_bytes)
    except (OSError, ValueError):
        return False
    return hashlib.sha256(data).hexdigest() == content_hash


def recall_read_hint(path):
    hint = {"path": path}
    return hint if len(to_json({"suggested_read": hint})) <= 128 else None


def selector_recheck_allowed(root, ref, path_allowed=None, *, attachment_allowed=None):
    """Suggest only an existing source admitted by the caller's path policy."""
    if root is None:
        return False
    try:
        allowed = _recall_path_policy(ref, path_allowed, attachment_allowed)
        path = repo_file(root, ref, path_allowed=allowed)
    except (OSError, ValueError):
        return False
    return os.access(path, os.R_OK)


def suggested_dependency(evidence, refs, validated):
    """Choose one missing attached file and the citations that select it."""
    usable = {s["ref"] for s in evidence if s.get("complete_file") or s["text"].strip()}
    missing = (refs & validated) - usable
    if not missing:
        return None
    selectors = {}
    for span in evidence:
        if span["ref"] in validated:
            for candidate in _called_import_paths(span) & missing:
                selectors.setdefault(candidate, []).append(span["ref"])
    if len(selectors) != 1:
        return None
    path, selecting_refs = next(iter(selectors.items()))
    if path.removesuffix(".py") + "/__init__.py" in refs or recall_read_hint(path) is None:
        return None
    return RecallDependency(path, tuple(dict.fromkeys(selecting_refs)))


def suggested_path(evidence, refs, validated):
    dependency = suggested_dependency(evidence, refs, validated)
    return dependency.path if dependency is not None else None
