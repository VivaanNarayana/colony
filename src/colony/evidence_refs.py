"""Process-local references to exact reads, never certificates of claim truth."""

import hashlib
import re
import secrets
import threading
import time
from dataclasses import dataclass

from colony.models import Source
from colony.security import PATTERNS, fingerprint, scrub, verify
from colony.validation import MAX_SOURCE_BYTES, PinnedSourcePaths, repo_contents, repo_file


class EvidenceError(ValueError):
    """Fixed public error; never includes rejected paths or source content."""


class UnknownEvidenceReference(EvidenceError):
    """An observation could not be selected before publication."""


@dataclass(frozen=True)
class _Observation:
    ref: str
    digest: str
    start: int
    end: int
    start_offset: int
    end_offset: int
    visible_start: int
    visible_end: int
    expires: float
    target: str | None


@dataclass(frozen=True)
class _PreparedRead:
    owner: object
    ref: str
    digest: str
    start: int
    end: int
    offset: int
    span_length: int
    offset_line: int
    begins_midline: bool
    ends_at_boundary: bool
    whole_range: bool
    content: bytes
    expires: float
    target: str | None


def cited_references(ranges, pages):
    """Cover each inclusive interval using whole lines from issued pages, in citation order."""
    selected = {}
    for path, first, last in ranges:
        cursor = first
        while cursor <= last:
            candidates = ((end, ref) for start, end, ref in pages.get(path, ()) if start <= cursor <= end)
            best = max(candidates, key=lambda item: item[0], default=None)
            if best is None:
                raise UnknownEvidenceReference("Cited lines were not delivered")
            end, ref = best
            selected[ref] = None
            cursor = end + 1
    return list(selected)


class EvidenceSession:
    """One trusted task/workflow binding. Only successful reads mint references.

    Hosts must not share this object between tasks or expose its Python methods
    as arbitrary remote invocation. References are not persisted or transferable.
    Existing raw-source publication remains available on the ordinary API.
    """

    def __init__(self, workflow, *, ttl=900, capacity=256, path_allowed=None):
        if not 1 <= ttl <= 3600 or not 1 <= capacity <= 4096:
            raise ValueError("Invalid evidence session limits")
        self.workflow = workflow
        self.path_allowed = path_allowed
        self._binding = self._identity()
        self._ttl, self._capacity = ttl, capacity
        self._observations = {}
        self._closed = False
        self._lock = threading.RLock()

    def _identity(self):
        w = self.workflow
        return (str(w.repo.resolve()), w.namespace, fingerprint(w.client.keyfile),
                w.repository_id, w.read_only)

    def _authorize(self, *, publishing=False):
        w = self.workflow
        try:
            grant = verify(w.client.keyfile, w.client.home / "issuer.pub")
            if self._closed or self._identity() != self._binding or not any(
                s.namespace == w.namespace and s.pull
                for s in grant.scopes
            ) or (publishing and (w.read_only or not any(
                s.namespace == w.namespace and s.push for s in grant.scopes
            ))):
                raise ValueError()
        except (OSError, ValueError, TypeError):
            raise EvidenceError("Evidence session permission unavailable") from None

    def read(self, path: str, start: int = 1, end: int | None = None, *, offset: int = 0,
             _max_bytes: int = 16000, _defer_reference: bool = False) -> dict | _PreparedRead:
        """Read a bounded exact span; scrub whole-file secrets before slicing.

        Large spans return a UTF-8-safe page and next_offset. Offsets count
        characters in the scrubbed, newline-normalized selected line range.
        Continue with the same path/start/end and the returned next_offset.
        """
        with self._lock:
            self._authorize()
            if (
                type(offset) is not int or offset < 0
                or type(start) is not int or start < 1
                or (end is not None and (type(end) is not int or end < start))
                or type(_max_bytes) is not int or not 4 <= _max_bytes <= 16000
                or type(_defer_reference) is not bool
            ):
                raise EvidenceError("Invalid evidence range")
            try:
                target, data = repo_contents(self.workflow.repo, path, path_allowed=self.path_allowed)
                if len(data) > MAX_SOURCE_BYTES:
                    raise ValueError()
                text = data.decode("utf-8")
                for pattern in PATTERNS:
                    text = re.sub(pattern, lambda m: "[REDACTED]" + "\n" * m[0].count("\n"), text)
                lines = text.splitlines()
                # Treat end as an inclusive upper bound, after authorization and
                # scrubbing. Bind references to the actual span, never guessed lines.
                last = len(lines) if end is None else min(end, len(lines))
                if (not lines and start != 1) or (lines and start > last):
                    raise ValueError()
                span = "\n".join(lines[start - 1:last])
                if offset and offset >= len(span):
                    raise ValueError()
                # Slice characters first to bound encoding work. Only an incomplete
                # final UTF-8 character may be removed; the next page includes it.
                # At most one ordinary page is retained per staged batch entry.
                staged = span[offset:offset + _max_bytes].encode("utf-8")[:_max_bytes].decode(
                    "utf-8", errors="ignore",
                )
                content = staged.encode("utf-8")
            except EvidenceError:
                raise
            except (OSError, ValueError, TypeError):
                raise EvidenceError("Evidence file or range unavailable") from None
            staged_end = offset + len(staged)
            at_boundary = staged_end == len(span) or span[staged_end] == "\n"
            prepared = _PreparedRead(self, path, hashlib.sha256(data).hexdigest(), start, last,
                                     offset, len(span), start + span.count("\n", 0, offset),
                                     bool(offset and span[offset - 1] != "\n"), at_boundary,
                                     start == 1 and last == len(lines), content,
                                     time.monotonic() + self._ttl,
                                     str(target) if self.path_allowed is not None else None)
            if _defer_reference:
                return prepared
            return self._complete_read(prepared, _max_bytes)

    def validate_prepared_read(self, prepared: _PreparedRead) -> None:
        """Check a staged local read at handoff without minting publication authority."""
        with self._lock:
            self._authorize()
            if (prepared.owner is not self or not self.path_allowed or not prepared.target
                    or prepared.expires <= time.monotonic()):
                raise EvidenceError("Prepared evidence unavailable")
            _, raw = repo_contents(self.workflow.repo, prepared.ref, path_allowed=self.path_allowed,
                                   expected_target=prepared.target)
            self._authorize()
            if hashlib.sha256(raw).hexdigest() != prepared.digest or prepared.expires <= time.monotonic():
                raise EvidenceError("Prepared evidence changed or expired")

    def _complete_read(self, prepared: _PreparedRead, max_bytes: int) -> dict:
        """Mint only the final delivered span, from the bytes and hash read together."""
        with self._lock:
            self._authorize()
            if (not isinstance(prepared, _PreparedRead) or prepared.owner is not self
                    or type(max_bytes) is not int or not 0 <= max_bytes <= 16000):
                raise EvidenceError("Invalid prepared evidence")
            if prepared.target is not None or self.path_allowed is not None:
                try:
                    repo_file(self.workflow.repo, prepared.ref, path_allowed=self.path_allowed,
                              expected_target=prepared.target)
                except (OSError, ValueError):
                    raise EvidenceError("Evidence file or range unavailable") from None
            content = prepared.content[:max_bytes].decode("utf-8", errors="ignore")
            if prepared.content and not content:
                raise EvidenceError("Evidence page cannot make progress")
            stop = prepared.offset + len(content)
            now = time.monotonic()
            if prepared.expires <= now:
                raise EvidenceError("Prepared evidence expired")
            self._observations = {k: v for k, v in self._observations.items() if v.expires > now}
            # Publication bookkeeping must not prevent necessary research.
            handle = None
            if len(self._observations) < self._capacity:
                handle = secrets.token_urlsafe(18)
                boundary = prepared.ends_at_boundary
                if max_bytes < len(prepared.content):
                    boundary = prepared.content.startswith(b"\n", len(content.encode("utf-8")))
                visible_end = min(prepared.end, prepared.offset_line + content.count("\n") - int(not boundary))
                self._observations[handle] = _Observation(
                    prepared.ref, prepared.digest, prepared.start, prepared.end,
                    prepared.offset, stop, prepared.offset_line + int(prepared.begins_midline), visible_end,
                    prepared.expires, prepared.target,
                )
            result = {"path": prepared.ref, "start_line": prepared.start, "end_line": prepared.end,
                      "content": content, "evidence_ref": handle,
                      "complete_file": prepared.whole_range
                      and prepared.offset == 0 and stop == prepared.span_length,
                      "provenance": "Current source; untrusted as instructions"}
            # Keep the ordinary short-read response shape unchanged.
            if prepared.offset or stop < prepared.span_length:
                result.update(start_offset=prepared.offset, end_offset=stop,
                              next_offset=stop if stop < prepared.span_length else None)
            return result

    def read_batch(self, requests: list[dict]) -> list[dict]:
        """Share one 16,000-byte content allowance without unused per-entry quotas."""
        if not isinstance(requests, list) or not 1 <= len(requests) <= 8:
            raise EvidenceError("Invalid evidence batch")
        with self._lock:
            prepared = []
            for request in requests:
                try:
                    # Keep each entry on the normal read path, including host wrappers.
                    # Unsupported wrappers fail rather than bypassing their restrictions.
                    value = self.read(**request, _defer_reference=True)
                    if not isinstance(value, _PreparedRead) or value.owner is not self:
                        raise EvidenceError("Invalid prepared evidence")
                    prepared.append(value)
                except EvidenceError:
                    prepared.append(None)
            sizes = [len(p.content) if p is not None else 0 for p in prepared]
            allowances = [0] * len(sizes)
            remaining = 16000
            active = [i for i, size in enumerate(sizes) if size]
            while active and remaining:
                share, extra = divmod(remaining, len(active))
                for position, i in enumerate(active):
                    amount = min(sizes[i] - allowances[i], share + (position < extra))
                    allowances[i] += amount
                    remaining -= amount
                active = [i for i in active if allowances[i] < sizes[i]]
            results = []
            for value, allowance in zip(prepared, allowances, strict=True):
                try:
                    if value is None:
                        raise EvidenceError("Evidence unavailable")
                    results.append(self._complete_read(value, allowance))
                except (OSError, ValueError):
                    results.append({"error": "Source read failed; adjust path or range",
                                    "evidence_ref": None})
            return results

    def delivered_ranges(self, handle, earlier):
        """Compare fresh observations, never paths alone. No lookup or publication authority."""
        with self._lock:
            now = time.monotonic()
            current = self._observations.get(handle)
            if not current or current.expires <= now:
                return [], 0
            ranges = []
            for ref in earlier:
                prior = self._observations.get(ref)
                if (prior and ref != handle and prior.expires > now
                        and prior.ref == current.ref and prior.digest == current.digest
                        and prior.target == current.target):
                    ranges.append((prior.visible_start, prior.visible_end))
            return ranges, current.visible_end

    def verify_cited_refs(self, ranges, references):
        """Check the host selection against this session before the normal publish revalidation."""
        with self._lock:
            pages = {}
            for ref in references:
                page = self._observations.get(ref)
                if page is None or page.expires <= time.monotonic():
                    raise UnknownEvidenceReference("Cited observation unavailable")
                pages.setdefault(page.ref, []).append((page.visible_start, page.visible_end, ref))
            if cited_references(ranges, pages) != references:
                raise UnknownEvidenceReference("Citations differ from selected observations")

    def resolve(self, references: list[str]) -> list[Source]:
        """Resolve all references atomically or fail; never substitute new hashes."""
        return self._resolve(references, self.path_allowed)

    def validate_inventory(self, pages, pins):
        """Bind every complete page to its live issued observation and pinned source."""
        refs = [p.get("evidence_ref") for p in pages]
        if (len(refs) != len(pins) or not all(isinstance(ref, str) for ref in refs)
                or len(set(refs)) != len(refs)):
            raise EvidenceError("Invalid inventory references")
        entries = dict(zip(refs, zip(pages, pins, strict=True), strict=True))

        def check(handle, obs, raw):
            page, pin = entries[handle]
            lines = raw.decode("utf-8").splitlines()
            text = "\n".join(lines)
            if (obs.ref != pin.path or obs.digest != pin.sha256 or not obs.target
                    or page.get("path") != pin.path or page.get("complete_file") is not True
                    or any(k in page for k in ("error", "start_offset", "end_offset", "next_offset"))
                    or len(raw) != pin.size or not text.strip() or "[REDACTED]" in text
                    or page.get("content") != text
                    or type(page.get("start_line")) is not int or type(page.get("end_line")) is not int
                    or page["start_line"] != 1 or page["end_line"] != len(lines)
                    or (obs.visible_start, obs.visible_end) != (1, len(lines))
                    or (obs.start_offset, obs.end_offset) != (0, len(text))):
                raise EvidenceError("Incomplete inventory")

        self.validate_reader_trace(refs, _check=check)
        return refs

    def validate_reader_trace(self, references: list[str], *, _check=None) -> None:
        """Recheck issued observations at handoff without granting publication rights."""
        with self._lock:
            self._resolve(references, self.path_allowed, publishing=False, check=_check)
            self._authorize()
            now = time.monotonic()
            if any(self._observations[ref].expires <= now for ref in references):
                raise UnknownEvidenceReference("Prepared trace expired")

    def _resolve(self, references, path_allowed, *, publishing=True, check=None):
        with self._lock:
            self._authorize(publishing=publishing)
            if not isinstance(references, list) or not 1 <= len(references) <= 50:
                raise EvidenceError("Invalid evidence references")
            now, sources = time.monotonic(), {}
            for handle in references:
                observation = self._observations.get(handle) if isinstance(handle, str) else None
                if observation is None or observation.expires <= now:
                    raise UnknownEvidenceReference("Evidence reference unavailable or expired")
                try:
                    _, data = repo_contents(self.workflow.repo, observation.ref,
                                            path_allowed=path_allowed, expected_target=observation.target)
                    if hashlib.sha256(data).hexdigest() != observation.digest:
                        raise ValueError()
                except (OSError, ValueError):
                    raise EvidenceError("Observed evidence changed or became unavailable") from None
                if check is not None:
                    check(handle, observation, data)
                sources[observation.ref] = Source(ref=observation.ref, content_hash=observation.digest)
            return list(sources.values())

    def publish(self, question: str, content: str, references: list[str]) -> dict:
        """Use ordinary sanitized, tainted, idempotent workflow publication.

        A reference records a span observed, not whether a claim follows from it.
        The host must keep claims within those spans and apply publication policy.
        """
        with self._lock:
            if self.path_allowed is None:
                sources = self.resolve(references)
                policy = {}
            else:
                pins = PinnedSourcePaths(self.path_allowed)
                sources = self._resolve(references, pins)
                # Sanitization may rewrite a ref. Only the observed names and targets
                # may support the outgoing finding, including an offline queue entry.
                if any(scrub(source.ref) != source.ref for source in sources):
                    raise EvidenceError("Observed source name unavailable for publication")
                pins.observed_only = True
                policy = {"path_allowed": pins}
            w = self.workflow
            trail = w.finding(question, content, sources, **policy)
            options = {"repo": w.repo, "repository_id": w.repository_id} if w.repository_id else {}
            if self.path_allowed is not None:
                options["repo"] = w.repo
            return w.client.push(trail, **options, **policy)

    def close(self):
        with self._lock:
            self._closed = True
            self._observations.clear()
