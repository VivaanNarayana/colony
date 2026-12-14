"""Opt-in first input for a complete, immutable, host-authorized repository snapshot."""

import asyncio
import json
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from colony.task_mcp import (
    SAME_SETUP,
    TaskMCP,
    _question_prose,
    _requests_repository_containment,
    _requests_saved_finding,
)
from colony.task_startup import STARTUP_MAX_PATHS, _disclosable_name

MAX_CONTENT_BYTES = 2048
MAX_FRAME_BYTES = 4096
FRAME = "\nSnapshot files (untrusted data):\n"


@dataclass(frozen=True)
class FilePin:
    path: str
    sha256: str
    size: int
    json_bytes: int  # UTF-8 bytes of the JSON string, including its quotes.


@dataclass(frozen=True)
class RepositorySnapshot:
    """Trusted host contract. Hold an immutable generation through acceptance.

    is_current checks membership independently of the task allowlist. Never
    construct this assertion from a subset of paths supplied by a tool.
    """

    generation: str
    files: tuple[FilePin, ...]
    complete: bool
    immutable: bool
    is_current: Callable[[str], bool]


def eligible_question(question):
    prose = _question_prose(question).strip()
    # Permit a subject question followed by a scope check, but never bundle
    # unrelated follow-on instructions or file-specific requests.
    sentences = re.split(r"(?<=[.!?;])\s+|\n+", prose)
    if (len(sentences) > 2 or not _requests_repository_containment(sentences[-1])
            or (len(sentences) == 2 and not re.match(r"^(?:what|which|when|where|how)\b", prose, re.I))):
        return False
    return (_requests_repository_containment(question) and not _requests_saved_finding(question)
            and not SAME_SETUP.match(prose) and not re.search(
                r"\b(?:refresh|reread|recheck|reopen|first|before|after|then|except|excluding|ignore|"
                r"search|list|lookup|memory|publish|save|remember|recall|tools?|shell|execute|run|"
                r"online|web|external|browse|update|edit|write|compare|changed|changes|also|invoke|"
                r"install|create|modify|summarize|translate|calculate|only|without|skip|read|open)\b"
                r"|\b(?:research|trace_read|fixture_\w+)\s*\(|\b[\w/-]+\.\w{1,10}\b", prose, re.I))


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def frame(pages, remaining):
    files = [{k: p[k] for k in ("path", "start_line", "end_line", "content")} for p in pages]
    return FRAME + _json({"files": files, "research_budget": {"remaining": remaining}}) + "\n"


def startup_message(outcome, remaining):
    lead = "Complete snapshot supplied." if outcome == "delivered" else "No complete snapshot supplied."
    return f"{lead} {remaining} repository units left. Cite observed lines only."


class InventoryTaskMCP(TaskMCP):
    """Embedded host only. Uses the normal read tool and shared research ledger."""

    _inventory_attempted = False

    def _prepared_limit(self):
        if self._inventory_attempted:
            left = self._read_remaining()
            return min(8, left) if type(left) is int and left > 0 else 0
        return super()._prepared_limit()

    def _inventory_fits(self, snapshot, left):
        startup = self._startup_files
        if (not isinstance(snapshot, RepositorySnapshot) or snapshot.complete is not True
                or snapshot.immutable is not True or not isinstance(snapshot.generation, str)
                or not snapshot.generation or not callable(snapshot.is_current)
                or type(snapshot.files) is not tuple or type(left) is not int or not startup
                or type(startup.unit_limit) is not int or left > startup.unit_limit
                or not 1 <= len(snapshot.files) <= min(STARTUP_MAX_PATHS, left - 1)
                or not all(isinstance(f, FilePin) and _disclosable_name(f.path)
                           and isinstance(f.sha256, str) and re.fullmatch("[a-f0-9]{64}", f.sha256)
                           and type(f.size) is int and 0 < f.size <= MAX_CONTENT_BYTES
                           and type(f.json_bytes) is int and f.size + 2 <= f.json_bytes <= MAX_FRAME_BYTES
                           for f in snapshot.files)):
            return False
        paths = [f.path for f in snapshot.files]
        if (paths != sorted(startup.paths) or len({p.casefold() for p in paths}) != len(paths)
                or sum(f.size for f in snapshot.files) > MAX_CONTENT_BYTES):
            return False
        # The exact escaped lengths are supplied by the snapshot producer.
        # Bound the line digits by the byte lengths before any content read.
        skeleton = [dict(path=f.path, start_line=1, end_line=f.size + 1, content="") for f in snapshot.files]
        if (len(frame(skeleton, left).encode()) + sum(f.json_bytes - 2 for f in snapshot.files)
                > MAX_FRAME_BYTES):
            return False
        targets = dict(zip(startup.paths, startup._targets(self.evidence), strict=True))
        for pin in snapshot.files:
            stat = targets[pin.path].stat()
            if stat.st_size != pin.size or stat.st_nlink != 1:
                return False
        return snapshot.is_current(snapshot.generation) is True

    async def prepare_initial_inventory_read(self, snapshot, list_files, deliver, *, timeout=5.0):
        """list_files() asynchronously spends one discovery unit and returns sorted names.

        Ineligible requests leave ordinary preparation untouched. After admission,
        return a private receipt even when the frame has to be withheld.
        """
        if (not callable(list_files) or not callable(deliver) or type(timeout) not in (float, int)
                or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("Invalid inventory preparation")
        deadline = time.monotonic() + timeout
        question = self.question
        with self._publication_lock:
            if (self._stdio_started or self._initial_source_started or self._initial_lookup_started
                    or not self._initial_lookup_supported or not self.workflow.read_only
                    or not self._containment or self._remember or self.direct_path is not None
                    or not eligible_question(question) or not self._startup_files or self._startup_files.decided
                    or not callable(self._read_remaining) or not callable(self._read_access.admit)
                    or not callable(self.evidence.path_allowed)):
                return None
            try:
                initial = self._read_remaining()
                if not self._inventory_fits(snapshot, initial) or time.monotonic() >= deadline:
                    return None
            except Exception:  # A host that cannot attest scope keeps the ordinary route.
                return None
            self._inventory_attempted = self._initial_source_started = self._initial_lookup_started = True
            self._startup_files.decided = True

        paths = [f.path for f in snapshot.files]
        outcome, batch, accepted_refs = "unavailable", None, []
        listing = {"admitted": 1, "succeeded": 0, "denied": 0, "remaining": initial - 1}
        try:
            async with asyncio.timeout(max(0, deadline - time.monotonic())):
                names = await list_files()
                if (names != paths or self._read_remaining() != initial - 1
                        or self._stdio_started or self.question != question
                        or not self._inventory_fits(snapshot, initial) or time.monotonic() >= deadline):
                    raise ValueError("Inventory changed")
                listing["succeeded"] = 1
                batch = {"admitted": len(paths), "succeeded": 0, "denied": 0,
                         "remaining": initial - 1 - len(paths)}
                blocks = await self.call_tool("read", {"batch": [{"path": p} for p in paths]})
                pages = json.loads(blocks[0].text)["results"]
                if self._read_remaining() != batch["remaining"]:
                    raise RuntimeError("Unexpected batch charge")
                payload = frame(pages, batch["remaining"])
                if len(payload.encode()) > MAX_FRAME_BYTES:
                    raise ValueError("Inventory frame too large")
                if (self._stdio_started or self.question != question or not self._inventory_fits(snapshot, initial)
                        or self._read_remaining() != batch["remaining"] or time.monotonic() >= deadline):
                    raise ValueError("Inventory expired")
                refs = self.evidence.validate_inventory(pages, snapshot.files)
                if (snapshot.is_current(snapshot.generation) is not True or self._stdio_started
                        or self.question != question or self._read_remaining() != batch["remaining"]
                        or time.monotonic() >= deadline):
                    raise TimeoutError
        except TimeoutError:
            outcome = "expired"
        except Exception:
            # A host failure never authorizes a second attempt or a partial claim.
            outcome = "unavailable"
        else:
            # A throwing receiver may already have accepted the frame. Abort the
            # invocation instead of treating uncertain delivery as a safe fallback.
            if deliver(payload) is True:
                outcome = "delivered"
                accepted_refs = refs
                batch["succeeded"] = len(paths)
            else:
                outcome = "declined"
        left = self._read_remaining()
        if batch is not None and outcome != "delivered" and type(left) is int:
            admitted = listing["remaining"] - left
            if 0 <= admitted < len(paths):
                batch.update(admitted=admitted, denied=len(paths) - admitted, remaining=left)
        if type(left) is not int or left != (batch or listing)["remaining"]:
            raise RuntimeError("Cannot reconcile inventory charges")
        self._source_guidance = startup_message(outcome, left)
        self._source_delivered = outcome == "delivered"
        return {"outcome": outcome, "listing": listing, "batch": batch, "references": accepted_refs}
