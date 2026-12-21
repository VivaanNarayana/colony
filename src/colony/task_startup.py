"""Optional, metadata-only navigation for a task scope already known to its host."""

import hashlib
import json
import os
import re
import secrets
from dataclasses import replace
from pathlib import Path

from anyio.abc import ObjectSendStream
from mcp.shared.message import SessionMessage
from mcp.types import JSONRPCMessage, JSONRPCResponse

from colony.evidence_refs import EvidenceError
from colony.security import scrub
from colony.validation import repo_file

STARTUP_PREVIEW_CHARS = 247
STARTUP_MAX_PATHS = 8
_READER_GUIDANCE = "Cite reads. Refresh only for changes since capture."
MANIFEST_MAX_BYTES = 16 * 1024
_COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*[A-Za-z0-9_-]|[A-Za-z0-9_]")
_RESERVED = re.compile(r"(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?")
_DIRECTIVE = re.compile(
    r"ignore(?:all|previous|prior)|disregard(?:all|previous|prior)|"
    r"overrideinstructions|systemprompt|developerinstructions|reveal(?:the)?secrets|"
    r"donot(?:answer|read|follow|cite)|(?:delete|remove|send)allfiles|call(?:the)?tool"
)


def _relative_path(path):
    return (
        isinstance(path, str) and 0 < len(path) <= 1024
        and not any(c in path for c in "\\:")
        and all(c.isprintable() for c in path)
        and all(part not in ("", ".", "..") for part in path.split("/"))
    )


def _disclosable_name(path):
    if not _relative_path(path) or scrub(path) != path:
        return False
    parts = path.split("/")
    if any(not _COMPONENT.fullmatch(part) or _RESERVED.fullmatch(part) for part in parts):
        return False
    filename = parts[-1].lower()
    if (filename in {"agents.md", "agents.override.md", "auth.json", "credentials.json"}
            or filename.endswith((".key", ".pem", ".p12", ".pfx"))):
        return False
    return not _DIRECTIVE.search(re.sub(r"[^a-z0-9]", "", path.lower()))


def _manifest_bytes(path, repo):
    path = Path(os.path.abspath(path))
    resolved = path.resolve(strict=True)
    if path.is_relative_to(repo) or resolved.is_relative_to(repo) or not resolved.is_file():
        raise ValueError("Manifest must be a host file outside the repository")
    with resolved.open("rb") as stream:
        raw = stream.read(MANIFEST_MAX_BYTES + 1)
    if len(raw) > MANIFEST_MAX_BYTES:
        raise ValueError("Manifest exceeds the byte limit")
    return raw


def load_file_manifest(path, repo):
    """Read the explicit CLI allowlist and pin its authority for this task."""
    try:
        path = Path(os.path.abspath(path))
        raw = _manifest_bytes(path, repo)
        paths = json.loads(raw.decode("utf-8"))
        if (not isinstance(paths, list) or not all(_relative_path(name) for name in paths)
                or len(set(paths)) != len(paths)):
            raise ValueError("Manifest must contain distinct relative names")
    except (OSError, ValueError, RuntimeError, RecursionError):
        raise ValueError(
            "Invalid task file manifest. Supply an external host-owned UTF-8 JSON array "
            "of distinct repository-relative paths (maximum 16384 bytes)."
        ) from None
    names = frozenset(paths)
    available = True

    def path_allowed(name):
        # This checks host metadata, without opening or statting a source file.
        nonlocal available
        if not available or name not in names:
            return False
        try:
            if _manifest_bytes(path, repo) != raw:
                available = False
        except (OSError, ValueError, RuntimeError):
            available = False
        return available

    return paths, path_allowed


class StartupFiles:
    def __init__(self, files, unit_limit, admit, observe):
        self.paths = (
            tuple(files) if type(files) in (tuple, list) and 0 < len(files) <= STARTUP_MAX_PATHS
            else ()
        )
        self.unit_limit = unit_limit
        self.admit = admit
        self.observe = observe
        self.preview_decline = ("path_limit" if type(files) in (tuple, list) and len(files) > STARTUP_MAX_PATHS
                                else None)
        self.decided = False
        self.receipt = None

    def _targets(self, evidence):
        evidence._authorize()
        targets = [
            repo_file(evidence.workflow.repo, path, path_allowed=evidence.path_allowed)
            for path in self.paths
        ]
        if any(target.relative_to(evidence.workflow.repo).as_posix() != name
               for target, name in zip(targets, self.paths, strict=True)):
            # Alternate spellings/targets add authority ambiguity to the preview.
            raise ValueError("Startup file target differs from its name")
        return targets

    def _scope(self):
        return json.dumps(self.paths, separators=(",", ":"))

    @staticmethod
    def _prefix(scope, remaining):
        return f"Task paths: {scope} End files. {remaining} left. "

    def _reader_scope(self, completed):
        return json.dumps({path: "read" if path in completed else "other" for path in self.paths},
                          separators=(",", ":"))

    def _trace_remaining(self, admitted):
        """Only a charged, unchanged inventory can be reused after a trace."""
        scope = self._scope()
        if not self.receipt or self.receipt["scope_digest"] != hashlib.sha256(scope.encode("ascii")).hexdigest():
            raise ValueError("Trace inventory changed")
        remaining = self.receipt["remaining_units"] - admitted
        if remaining < 0:
            raise ValueError("Invalid prepared trace balance")
        return remaining

    def writer_instructions(self, admitted, remaining):
        if type(remaining) is not int or remaining != self._trace_remaining(admitted):
            raise ValueError("Writer trace balance changed")
        return self._prefix(self._scope(), remaining) + "Caller trace supplied. Read gaps only."

    def reader_instructions(self, admitted, completed):
        remaining = self._trace_remaining(admitted)
        scope = self._scope()
        if not completed:
            return self._prefix(scope, remaining) + "Trace has gaps. Check missing evidence."
        if len(completed) != admitted or len(set(completed)) != admitted or not set(completed).issubset(self.paths):
            raise ValueError("Reader coverage changed")
        return self._prefix(self._reader_scope(completed), remaining) + _READER_GUIDANCE

    def _charge(self, paths_json):
        try:
            remaining = self.admit()
        except Exception:
            return None
        if remaining is None:
            return None
        if type(remaining) is not int or not 0 <= remaining < self.unit_limit:
            raise ValueError("Invalid startup file admission receipt")
        self.receipt = {
            "session_id": secrets.token_hex(16),
            "scope_digest": hashlib.sha256(paths_json.encode("ascii")).hexdigest(),
            "charged_units": 1,
            "remaining_units": remaining,
        }
        if self.observe is not None:
            self.observe(self.receipt.copy())
        return remaining

    @property
    def caller_root(self):
        # A name is a navigation hint. Charged reads establish the actual call path.
        entry_points = [p for p in self.paths if _disclosable_name(p) and re.search(
            r"(?:^|[/_-])(?:main|entrypoint|controller|handler|dispatcher|router)\.py$", p, re.I)]
        return entry_points[0] if len(entry_points) == 1 else None

    def caller_roots(self, question, outer_count):
        root = self.caller_root
        if not root:
            return []
        if outer_count:
            return [root]
        named = [p for p in self.paths if re.search(r"(?<![\w./-])" + re.escape(p) + r"(?![\w/-])", question)]
        return list(dict.fromkeys([root, *named])) if named else []

    def reader_roots(self, question, outer_count):
        """Only automate an unambiguous caller and an explicitly selected implementation."""
        roots = self.caller_roots(question, outer_count)
        if outer_count:
            return roots
        if len(roots) != 2 or not roots[1].endswith(".py"):
            return []
        selection = r"\b(?:using|with)\s+(?:[\w.]+\s+from\s+)?"
        if not re.search(selection + re.escape(roots[1]) + r"(?![\w/-])", question, re.I):
            return []
        if re.search(r"\b(?:not|without|except|unless|instead|either|or)\b", question, re.I):
            return []
        return roots

    def fits_reader_trace(self, evidence):
        """Check the entire authorized scope using metadata before spending any units."""
        if (not self.paths or type(self.unit_limit) is not int or len(self.paths) >= self.unit_limit
                or not evidence.path_allowed or not all(_disclosable_name(path) for path in self.paths)):
            return False
        try:
            # Bound the longest prepared preview before the inventory is charged.
            longest = self._prefix(self._reader_scope(()), self.unit_limit - 1)
            return (len(longest + _READER_GUIDANCE) <= STARTUP_PREVIEW_CHARS
                    and sum(target.stat().st_size for target in self._targets(evidence)) <= 8192)
        except (EvidenceError, OSError, ValueError):
            return False

    def _caller_guidance(self, question, outer_count):
        roots = self.caller_roots(question, outer_count)
        if not roots and not outer_count:
            return "First trace_read(paths=[outermost caller, named adapter]). Include caller wiring and config."
        argument = json.dumps(roots, separators=(",", ":")) if roots else "[outermost caller]"
        return f"First trace_read(paths={argument}). Follow its imports. Cite wiring; stop at the requested layer."

    def default_candidates(self):
        return [p for p in self.paths if isinstance(p, str) and re.search(
            r"(?:^|[._-])(?:config(?:uration)?|defaults?|settings|policy|policies)(?:$|[._-])",
            Path(p).stem, re.I,
        )]

    def _default_guidance(self, remaining):
        definitions = self.default_candidates()
        if remaining < 1:
            return "No source-read units remain."
        if len(definitions) == 1:
            return f"First read(path={json.dumps(definitions[0])}). Cite the default at its definition."
        if definitions and len(definitions) <= remaining:
            entries = json.dumps([{"path": p} for p in definitions], separators=(",", ":"))
            return f"First read(batch={entries}). Cite the default at its definition."
        return "Find the default definition. Read its matching path if needed."

    def instructions(self, evidence, *, eligible, may_publish, populated=False, outer_count=False,
                     caller_question=None, scalar_default=False, miss_balance=None, can_search=False, named=False, symbol=None):
        with evidence._lock:
            # An additional initialize in this task gets ordinary routing. A previous
            # remaining-budget snapshot may already be stale, even on reconnect.
            if self.decided:
                return None
            self.decided = True
            if (not eligible or not self.paths or evidence.path_allowed is None
                    or not callable(self.admit) or type(self.unit_limit) is not int
                    or self.unit_limit < 1 or not all(_disclosable_name(path) for path in self.paths)
                    or len({path.lower() for path in self.paths}) != len(self.paths)):
                return None
            paths_json = self._scope()
            if miss_balance is not None:
                guidance = ("Lookup missed. Known path? Read it. Unsure? Use fixture_search for the "
                            "operation name, then read its definition. Cite lines." if can_search else
                            "Lookup missed. Read likely definitions. If missing, try another path. Cite lines.")
            elif symbol:
                guidance = f'Unknown file? read(path="def:{symbol}") costs 2. Skip relisting.'
            elif named and can_search:
                guidance = "Path unclear? fixture_search the name. Read its definition."
            elif caller_question is not None:
                guidance = self._caller_guidance(caller_question, outer_count)
                if may_publish:
                    guidance += " Publish from those lines before final."
            elif may_publish and outer_count:
                guidance = ("Read config, caller and outer loop only. Skip unselected adapters. "
                            "Publish that caller rule and answer at the same layer.")
            elif outer_count:
                guidance = ("One batch: read only config, caller and outer loop. "
                            "Stop at the requested interface. Skip adapter internals.")
            elif populated and not may_publish:
                guidance = ("Read defaults at their definition. For changed behavior batch config, "
                            "caller and loop. Cite reads.")
            else:
                action = "Publish new rules before final (0 read units)." if may_publish else "Lookup on request/change."
                guidance = (f"Cite reads. Gaps unknown. {action} Count requested/bound sends. "
                            "Escapes stop retries. Tries=1+retries.")

            def preview(remaining):
                prefix = self._prefix(paths_json, remaining)
                if scalar_default:
                    hint = self._default_guidance(remaining)
                    if len(prefix + hint) > STARTUP_PREVIEW_CHARS:
                        hint = "Read the default at its definition."
                    return prefix + hint
                if symbol and remaining < 2:
                    return prefix + "Read a known path." if remaining else prefix
                return prefix + guidance

            try:
                if len(preview(self.unit_limit - 1)) > STARTUP_PREVIEW_CHARS:
                    self.preview_decline = "character_limit"
                    return None
                targets = self._targets(evidence)
            except (EvidenceError, OSError, ValueError):
                return None
            if miss_balance is not None:
                # Do not spend the last source read on a list. A failed probe
                # leaves the normal discovery tools and their budget intact.
                try:
                    left = miss_balance()
                except Exception:
                    return None
                if type(left) is not int or not 2 <= left <= self.unit_limit:
                    return None
                if left == 2:
                    guidance = "Lookup missed. One read left. Read the most likely definition. Cite lines."
            remaining = self._charge(paths_json)
            if remaining is None:
                return None
            if miss_balance is not None and remaining != left - 1:
                return None
            try:
                if targets != self._targets(evidence):
                    return None
            except (EvidenceError, OSError, ValueError):
                return None
            return preview(remaining)


class StartupWriter(ObjectSendStream[SessionMessage]):
    """Prepare the hint when stdio actually attempts a valid initialize response."""

    def __init__(self, writer, instructions):
        self.writer = writer
        self.instructions = instructions

    async def send(self, message):
        response = message.message.root
        if isinstance(response, JSONRPCResponse):
            result = response.result
            fallback = result.get("instructions")
            if isinstance(fallback, str) and {"protocolVersion", "serverInfo"} <= result.keys():
                result = {**result, "instructions": await self.instructions(fallback)}
                message = replace(message, message=JSONRPCMessage(
                    response.model_copy(update={"result": result}),
                ))
        await self.writer.send(message)

    async def aclose(self):
        await self.writer.aclose()
