"""Validate Git-aware receipts against the caller's files, without local inference."""

import hashlib
import heapq
import re
from pathlib import Path
from typing import Literal, NamedTuple

from colony.git_context import capture, compare
from colony.models import ContextBudget, GitContext, Source
from colony.security import PATTERNS, scrub
from colony.validation import PinnedSourcePaths, repo_contents, repo_file, validate

_MAX_LOOKUP_HINTS = 8
_MAX_EXCERPT_CHARS = 2400
_MAX_FOCUSED_READS = 2


def _source_lines(root: Path, source: Source, *, path_allowed=None) -> list[str] | None:
    # Keep the caller path independent of the server's native retrieval stack.
    # Scrub the whole file before excerpting, preserving original line numbers.
    if source.kind != "file":
        return None
    try:
        _, data = repo_contents(root, source.ref, path_allowed=path_allowed)
        if hashlib.sha256(data).hexdigest() != source.content_hash:
            raise ValueError("Current source changed")
        text = data.decode("utf-8")
    except (OSError, ValueError, UnicodeError):
        if path_allowed is not None:
            raise ValueError("Current source unavailable") from None
        return None
    for pattern in PATTERNS:
        text = re.sub(pattern, lambda m: "[REDACTED]" + "\n" * m[0].count("\n"), text)
    return text.splitlines()


def checked_sources(repo: Path, sources: list[Source], *, path_allowed=None) -> None:
    if validate(repo, sources, path_allowed=path_allowed)[0] != "validated":
        raise ValueError("Git-aware publication requires matching current local file evidence")


def compact_receipt(context: GitContext, reason: str, origin: GitContext | None = None):
    result = {"compatibility": reason, "state": context.state}
    if context.state == "git":
        result.update(
            branch=scrub(context.branch) if context.branch else None,
            commit=context.commit,
            dirty=context.dirty,
        )
    if origin is not None and reason not in {"matched", "not_applicable"}:
        result.update(
            origin_branch=scrub(origin.branch) if origin.branch else None,
            origin_commit=origin.commit,
        )
    return result


class _LookupHint(NamedTuple):
    kind: Literal["whole", "excerpt", "prefix"]
    position: int
    slot: tuple[str, int]
    line: int
    length: int


class _UnbudgetedHints:
    """Keep verification slots bounded and retain the wire order of their alternatives."""

    def __init__(self, evidence, reads, sources):
        from colony.compact import bound_lookup_spans

        self.marker_positions = {}
        self.prefixes = {}
        self.slots = set()
        self.first_positions = {}
        self.excerpts = {}
        borrowed_lines = {}
        spans = bound_lookup_spans(evidence, reads, sources, inert_legacy_tail=_MAX_LOOKUP_HINTS)
        for position, span in enumerate(spans):
            ref, line, length = span["ref"], span["line"], len(span["text"])
            if not span.get("complete_file") and not 0 < length <= _MAX_EXCERPT_CHARS:
                continue
            # Widths starting on the same line always overlap and can supply only one read.
            key = (ref, line)
            if len(self.slots) < _MAX_LOOKUP_HINTS:
                self.slots.add(key)
                self.first_positions.setdefault(ref, position)
            if span.get("complete_file"):
                if ref in self.first_positions:
                    self.marker_positions.setdefault(ref, position)
                if key in self.slots:
                    widths = self.prefixes.setdefault(ref, {})
                    if length <= _MAX_EXCERPT_CHARS:
                        widths.setdefault(length, position)
                continue
            if key not in self.slots:
                if (ref, 1) not in self.slots:
                    continue
                # Only distinct lines outside the window count against this marker's alternatives.
                lines = borrowed_lines.setdefault(ref, set())
                if line not in lines and len(lines) >= _MAX_LOOKUP_HINTS:
                    continue
                lines.add(line)
            self.excerpts.setdefault(ref, {}).setdefault((line, length), position)

    def starts(self):
        starts = {}
        for ref, line in self.slots:
            starts.setdefault(ref, set()).add(line)
        for ref in self.marker_positions:
            starts[ref].update(line for line, _ in self.excerpts.get(ref, ()))
        return starts

    def candidates(self, ref, whole_files, local):
        # Once local bytes are known, a later, wider excerpt of the same usability
        # cannot fit a smaller budget or avoid an overlap that rejected the earlier one.
        minima = {}
        useful_width = {}

        def dominated(kind, line, length):
            if local is None:
                return True
            tail = local[1].get(line, "")
            key = line
            if key not in useful_width:
                useful_width[key] = len(tail) - len(tail.lstrip()) + 1
            width = min(length, len(tail))
            usable = width >= useful_width[key]
            reaches_eof = kind == "prefix" and width == local[2]
            category = kind, line, usable, reaches_eof
            earlier = minima.get(category)
            if earlier is not None and width >= earlier:
                return True
            minima[category] = width
            return False

        candidates = []
        marker = (ref, 1)
        for (line, length), position in self.excerpts.get(ref, {}).items():
            slot = (ref, line)
            if slot not in self.slots:
                if ref not in self.marker_positions:
                    continue
                slot = marker
            if not dominated("excerpt", line, length):
                candidates.append(_LookupHint("excerpt", position, slot, line, length))
        if marker in self.slots and ref in self.marker_positions:
            if whole_files:
                candidates.append(_LookupHint("whole", self.marker_positions[ref], marker, 1, 0))
            candidates.extend(_LookupHint("prefix", pos, marker, 1, n)
                              for n, pos in self.prefixes[ref].items() if not dominated("prefix", 1, n))
        # At the marker itself, try the whole file before using its prefix.
        # Focused research exhausts explicit excerpts before using spare prefix slots.
        return sorted(
            candidates, key=lambda hint: (not whole_files and hint.kind == "prefix", hint.position)
        )


def _occupied_end(start, text):
    """A terminating newline occupies its own line, up to the next line's start."""
    return start + text.count("\n") - text.endswith("\n")


def _overlaps(occupied, ref, start, end):
    return any(r == ref and start <= last and end >= first for r, first, last in occupied)


def _verified_hint_text(repo, source, starts, whole_file_limit, options):
    # Keep one character of lookahead to distinguish a clipped separator from a blank line.
    lines = _source_lines(repo, source, **options)
    if lines is None:
        return None
    file_text = "\n".join(lines)
    tails, offset = {}, 0
    for number, line in enumerate(lines, 1):
        if number in starts:
            tails[number] = file_text[offset : offset + _MAX_EXCERPT_CHARS + 1]
            if len(tails) == len(starts):
                break
        offset += len(line) + 1
    whole = file_text if whole_file_limit is not None and len(file_text) <= whole_file_limit else None
    return whole, tails, len(file_text)


def _fitting_read(hint, verified, budget):
    if verified is None:
        return None
    whole, tails, file_length = verified
    if hint.line not in tails:
        # A verified zero-byte file has no line to slice. Only its marker can cite it.
        if file_length == 0 and hint.kind != "excerpt":
            return 1, "", True
        return None
    tail = tails[hint.line]
    if min(hint.length, len(tail)) > budget:
        return None
    excerpt = tail[:hint.length]
    if (
        whole is not None and len(whole) <= budget
        and (hint.kind == "whole" or (hint.kind == "excerpt" and excerpt.strip()))
    ):
        return 1, whole, True
    if hint.kind == "whole":
        return None
    if hint.kind == "prefix" and not excerpt.strip():
        # Only reaching the verified EOF makes a whitespace-only marker usable.
        if len(excerpt) == file_length:
            return 1, excerpt, True
        return None
    return hint.line, excerpt, False


def _has_available_excerpt(excerpts, verified, budget, used, occupied):
    for hint in excerpts:
        if hint.slot in used:
            continue
        read = _fitting_read(hint, verified, budget)
        if read is not None:
            start, text, _ = read
            if text.strip() and not _overlaps(occupied, hint.slot[0], start, _occupied_end(start, text)):
                return True
    return False


def _unbudgeted_reads(repo, by_ref, hints, options, whole_files, recall_bounds):
    starts = hints.starts()
    verified, by_source, explicit = {}, {}, {}

    def options_for(ref):
        # Yield a cheap lower bound first. Later files are opened only if their
        # wire rank is actually reached. All selection passes reuse the verified bytes.
        yield (False, hints.first_positions[ref]), None
        if ref not in by_source:
            verified[ref] = _verified_hint_text(
                repo, by_ref[ref], starts[ref], 16000 if whole_files and ref in hints.marker_positions else None, options,
            )
            by_source[ref] = hints.candidates(ref, whole_files, verified[ref])
            explicit[ref] = [hint for hint in by_source[ref] if hint.kind == "excerpt"]
        for hint in by_source[ref]:
            yield (not whole_files and hint.kind == "prefix", hint.position), hint

    used, occupied, selected = set(), [], []
    complete_refs = set()
    budget, limit = (24000, 4) if whole_files else (4800, _MAX_FOCUSED_READS)
    # Reconsider citation order at the current budget for each of the two/four
    # delivery slots. A blank may fill a spare slot after all usable reads.
    for _ in range(limit):
        first_blank = None
        defer_prefix = {}
        ranked = heapq.merge(*(options_for(ref) for ref in starts if ref not in complete_refs), key=lambda item: item[0])
        for _, hint in ranked:
            if hint is None:
                continue
            ref = hint.slot[0]
            if hint.slot in used or ref in complete_refs:
                continue
            read = _fitting_read(hint, verified[ref], budget)
            if read is None:
                continue
            start, text, complete = read
            end = _occupied_end(start, text)
            if _overlaps(occupied, ref, start, end):
                continue
            if whole_files and hint.kind == "prefix":
                if ref not in defer_prefix:
                    defer_prefix[ref] = _has_available_excerpt(explicit.get(ref, ()), verified[ref],
                                                               budget, used, occupied)
                if defer_prefix[ref]:
                    continue
            if text.strip() or (whole_files and complete):
                break
            if first_blank is None or (complete and not first_blank[-1]):
                first_blank = hint, start, end, text, complete
        else:
            if first_blank is None:
                break
            hint, start, end, text, complete = first_blank
            ref = hint.slot[0]
        # Focused lookups display the first explicit excerpt at its earlier marker.
        # This affects presentation only, after admission at the excerpt's own rank.
        position = hint.position
        if not whole_files and hint.kind == "excerpt" and not any(r == ref for r, _, _ in occupied):
            position = min(position, hints.marker_positions.get(ref, position))
        read = {"ref": ref, "line": start, "text": text, "complete_file": complete}
        if recall_bounds:
            read["end_line"] = end
            if text.endswith("\n"):
                if complete:
                    read["end_line"] += 1
                else:
                    _, tails, _ = verified[ref]
                    following = tails[start][len(text) : len(text) + 1]
                    if following in ("", "\n"):
                        read["end_line"] += 1
                        read["trailing_blank_line"] = True
        selected.append(((not whole_files and hint.kind == "prefix", position), read))
        occupied.append((ref, start, end))
        used.add(hint.slot)
        if complete:
            complete_refs.add(ref)
        budget -= len(text)
    return [read for _, read in sorted(selected, key=lambda entry: entry[0])]


def _local_reads(
    repo, sources, remote_evidence, whole_files, *, adaptive=False,
    compact_bundle=False, path_allowed=None, recall_bounds=False,
):
    by_ref = {source.ref: source for source in sources}
    options = {"path_allowed": path_allowed} if path_allowed is not None else {}
    if isinstance(remote_evidence, _UnbudgetedHints):
        return _unbudgeted_reads(repo, by_ref, remote_evidence, options, whole_files, recall_bounds)
    hints = remote_evidence if isinstance(remote_evidence, list) else []
    selected, occupied, budget = [], [], 24000 if whole_files else 4800
    # Compact adaptive responses can require all eight bounded source cores.
    # Legacy focused/whole-file requests retain their two/four-read limits.
    limit = 8 if adaptive and compact_bundle else (4 if whole_files else _MAX_FOCUSED_READS)
    for item in hints[:_MAX_LOOKUP_HINTS]:
        if not isinstance(item, dict):
            continue
        ref, line = item.get("ref"), item.get("line")
        if not isinstance(ref, str) or ref not in by_ref:
            continue
        if type(line) is not int or line < 1:
            continue
        lines = _source_lines(repo, by_ref[ref], **options)
        if not lines or line > len(lines):
            continue
        text = "\n".join(lines)
        file_limit = 16000 if adaptive else min(16000, budget)
        complete = whole_files and item.get("complete_file") is True and len(text) <= file_limit
        start = 1 if complete else line
        if not complete:
            hint = item.get("text")
            if not isinstance(hint, str) or not hint or (not adaptive and len(hint) > _MAX_EXCERPT_CHARS):
                continue
            # A short Markdown section may exceed 32 lines. Preserve its selected
            # span, using only the bounded hint length and verified local text.
            if adaptive:
                # Budgeted source units are indivisible. A remote character count
                # must never turn a verified local command into a partial command.
                # Excerpts use canonical '\n' separators. splitlines() would
                # discard a represented trailing empty source line.
                last_line = line + len(hint.split("\n")) - 1
                if last_line > len(lines):
                    continue
                text = "\n".join(lines[line - 1 : last_line])
            else:
                text = "\n".join(lines[line - 1 :])[:len(hint)]
        end = start + text.count("\n")
        if (not adaptive and len(text) > budget) or _overlaps(occupied, ref, start, end):
            continue
        read = {"ref": ref, "line": start, "text": text, "complete_file": complete}
        if adaptive:
            first, last = item.get("selected_line"), item.get("selected_end_line")
            if first is not None or last is not None:
                if not (type(first) is int and type(last) is int and start <= first <= last <= end):
                    continue
                read.update(selected_line=first, selected_end_line=last)
        selected.append(read)
        occupied.append((ref, start, end))
        budget -= len(text)
        if len(selected) >= limit:
            break
    return selected


def verify_lookup(
    result,
    repo: Path,
    context: GitContext,
    *,
    whole_files=False,
    context_budget: ContextBudget | None = None,
    path_allowed=None,
    recall_bounds=False,
):
    """A server's checkout or receipt alone cannot certify the caller's working tree."""
    if not isinstance(result, dict):
        return {"hit": False, "reason": "git_invalid_receipt"}
    if not result.get("hit"):
        reason = result.get("reason")
        if reason not in {
            "no_pull_scope",
            "no_relevant_trail",
            "below_threshold",
            "no_active_trails",
            "git_context_mismatch",
        } and not (context_budget is not None and reason == "budget_limited"):
            reason = "git_no_verified_hit"
        return {"hit": False, "reason": reason, "git": compact_receipt(context, "unavailable")}
    # Client.ask owns the final delivery check when it supplies its operation's
    # pins. Direct Python callers get the same protection at this return boundary.
    check_on_return = path_allowed is not None and not isinstance(path_allowed, PinnedSourcePaths)
    if check_on_return:
        path_allowed = PinnedSourcePaths(path_allowed)
    try:
        receipt = result["git"]
        if GitContext.model_validate(receipt["request"]) != context:
            raise ValueError()
        origin = GitContext.model_validate(receipt["origin"]) if receipt.get("origin") else None
        reason = compare(origin, context)
        if reason == "repository_mismatch" or result.get("status") != "validated":
            raise ValueError()
        from colony.compact import PROFILE, legacy_evidence

        profile = result.get("response_profile")
        if profile is not None and (profile != PROFILE or context_budget is None):
            raise ValueError()
        compact = profile == PROFILE
        if compact:
            result = legacy_evidence(result)
        raw_sources = result["sources"]
        if not isinstance(raw_sources, list) or not 1 <= len(raw_sources) <= 50:
            raise ValueError()
        sources = [Source.model_validate(source) for source in raw_sources]
        checked_sources(repo, sources, path_allowed=path_allowed)
        hints = result.get("evidence")
        if context_budget is None:
            hints = _UnbudgetedHints(hints, result.get("current_repository_reads"), raw_sources)
        evidence = _local_reads(
            repo,
            sources,
            hints,
            whole_files or compact,
            **({"recall_bounds": True} if recall_bounds and reason == "matched"
               and result.get("match_kind") == "answer" and context_budget is None else {}),
            **({"compact_bundle": True} if compact else {}),
            **({"adaptive": True} if context_budget is not None else {}),
            **({"path_allowed": path_allowed} if path_allowed is not None else {}),
        )
        if context_budget is not None and (
            not isinstance(hints, list) or len(evidence) != len(hints)
        ):
            # Every advertised adaptive core is required; a partial saved-answer
            # hit must not survive one failed local span or source check.
            raise ValueError()
        if (context_budget is None and result.get("match_kind") != "evidence"
                and not any(item["complete_file"] or item["text"].strip() for item in evidence)):
            # A second wire representation of a blank prefix may be an explicit
            # partial excerpt. It cannot by itself release a saved Git answer.
            raise ValueError()
        if not evidence or capture(repo, context.repository_id) != context:
            raise ValueError()
    except (KeyError, TypeError, ValueError, OSError):
        return {"hit": False, "reason": "git_local_evidence_not_verified"}
    answer = dict(result)
    if context_budget is None:
        # Only locally rebuilt spans may accompany the caller-worktree verification receipt.
        answer.pop("current_repository_reads", None)
    answer["git"] = compact_receipt(context, reason, origin)
    answer["evidence"] = evidence
    answer["complete_files"] = [item["ref"] for item in evidence if item["complete_file"]]
    if context_budget is None and "evidence_scope" in answer:
        cited = {source.ref for source in sources}
        answer["evidence_scope"] = "cited_files" if set(answer["complete_files"]) == cited else "partial"
    answer["provenance"] = "Caller worktree file hashes verified. Git origin is producer-reported."
    if reason not in {"matched", "not_applicable"} or result.get("match_kind") == "evidence":
        answer["match_kind"] = "evidence"
        answer["content"] = "\n\n".join(
            f"{item['ref']}:{item['line']}\n{item['text']}" for item in evidence
        )
        answer["recommendation"] = "Use only current local file evidence; saved answer withheld."
    if context_budget is not None:
        from colony.context_budget import fit_response

        answer = fit_response(answer, context_budget)
    if check_on_return and answer.get("hit"):
        try:
            for ref in path_allowed.targets:
                repo_file(repo, ref, path_allowed=path_allowed)
        except (ValueError, OSError):
            return {"hit": False, "reason": "git_local_evidence_not_verified"}
    return answer
