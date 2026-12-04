"""Verify task read pages against frozen bytes; handles never certify truth."""
import hashlib
import re
from pathlib import Path

from .read_contract import arguments, split_reads
from .redaction import redacted_source_lines
from .research import Research


def verified_page(item, value, root, files, task, *, pages=None, bounded_page=False):
    """Credit fully delivered, unchanged lines only, never redacted or partial lines."""
    args = arguments(item)
    if args is None or args.batch is not None:
        return [], None
    path = args.path if args.path is not None else task.get('host_intent', {}).get('direct_path')
    start, end, offset = args.start, args.end, args.offset
    if (value.get('path') != path or type(start) is not int or start < 1
            or type(offset) is not int or offset < 0 or (end is not None and type(end) is not int)):
        return [], None
    try:
        research = Research(Path(root), files=files)
        source = research._path(path)
        canonical = source.relative_to(research.root).as_posix()
        raw = source.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != files[canonical]:
            return [], None
        rendered = redacted_source_lines(raw.decode('utf-8'))
        if rendered is None:
            return [], None
        lines, redacted = rendered
        if end is not None and end < start:
            return [], None
        end = len(lines) if end is None else min(end, len(lines))
        if (end < start and lines) or (not lines and start != 1):
            return [], None
        span = '\n'.join(lines[start - 1:end])
        if offset and offset >= len(span):
            return [], None
        content = span[offset:offset + 16000].encode('utf-8')[:16000].decode('utf-8', errors='ignore')
        if bounded_page:
            delivered = value.get('content')
            if (not isinstance(delivered, str) or not content.startswith(delivered)
                    or (content and not delivered) or len(delivered.encode('utf-8')) > 16000):
                return [], None
            content = delivered
        stop = offset + len(content)
        complete = start == 1 and end == len(lines) and offset == 0 and stop == len(span)
        if (value.get('content') != content or type(value.get('start_line')) is not int
                or value['start_line'] != start or type(value.get('end_line')) is not int
                or value['end_line'] != end or value.get('complete_file') is not complete):
            return [], None
        if offset or stop < len(span):
            if (type(value.get('start_offset')) is not int or value['start_offset'] != offset
                    or type(value.get('end_offset')) is not int or value['end_offset'] != stop
                    or value.get('next_offset') != (stop if stop < len(span) else None)
                    or isinstance(value.get('next_offset'), bool)):
                return [], None
        elif any(k in value for k in ('start_offset', 'end_offset', 'next_offset')):
            return [], None
        intervals = [(offset, stop)]
        if pages is not None:
            key = (canonical, digest, start, end)
            intervals = [*pages.get(key, []), (offset, stop)]
            merged = []
            for begin, finish in sorted(intervals):
                if merged and begin <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], finish))
                else:
                    merged.append((begin, finish))
            pages[key] = intervals = merged
        spans, position = [], 0
        for n in range(start, end + 1):
            length = len(lines[n - 1])
            if (any(begin <= position and position + length <= finish for begin, finish in intervals)
                    and n - 1 not in redacted):
                spans.append({'path': canonical, 'start': n, 'end': n})
            position += length + 1
        return spans, {'ref': canonical, 'content_hash': digest}
    except (OSError, ValueError, TypeError, KeyError, UnicodeError):
        return [], None


def verified_reads(item, value, root, files, task, *, pages=None):
    """Verify each batch span and the aggregate cap before granting any evidence."""
    args = arguments(item)
    entries = split_reads(item, value)
    if args is None or not entries:
        return []
    batch = args.batch is not None
    if batch:
        size, handles = 0, set()
        for _, result in entries:
            if 'error' in result:
                if (set(result) != {'error', 'evidence_ref'} or result['evidence_ref'] is not None
                        or not isinstance(result['error'], str)):
                    return []
                continue
            if not isinstance(result.get('content'), str):
                return []
            try:
                size += len(result['content'].encode('utf-8'))
            except UnicodeError:
                return []
            ref = handle(result)
            if ref and ref in handles:
                return []
            if ref:
                handles.add(ref)
        if size > 16000:
            return []
    verified = []
    for child, result in entries:
        if 'error' in result:
            continue
        spans, source = verified_page(child, result, root, files, task,
                                      pages=pages, bounded_page=batch)
        verified.append((spans, source, result))
    return verified


def single_copy_evidence(value):
    """Recognize the delivered task wire without importing the target's renderer."""
    if (value.get("hit") is not True or value.get("status") != "validated" or value.get("match_kind") != "evidence"
            or any(key in value for key in ("content", "content_truncated", "current_repository_reads"))):
        return False
    sources, evidence = value.get("sources"), value.get("evidence")
    if not isinstance(sources, list) or not isinstance(evidence, list) or not evidence:
        return False
    hashes = {}
    for source in sources:
        if not isinstance(source, dict):
            return False
        ref, digest = source.get("ref"), source.get("content_hash")
        if (not isinstance(ref, str) or not ref or not isinstance(digest, str)
                or not re.fullmatch(r"[a-f0-9]{64}", digest) or hashes.setdefault(ref, digest) != digest):
            return False

    seen, lines, whole_ends, last_cited = set(), {}, {}, {}
    usable = False
    for span in evidence:
        # The renderer consumes upstream aliases and private blank-line annotations.
        if not isinstance(span, dict) or span.keys() & {"path", "start_line", "content", "sha256", "trailing_blank_line"}:
            return False
        ref, start, text = span.get("ref"), span.get("line"), span.get("text")
        whole = span.get("complete_file", False)
        if (not isinstance(ref, str) or ref not in hashes or type(start) is not int or start < 1
                or not isinstance(text, str) or type(whole) is not bool or (whole and start != 1)):
            return False
        text = text.replace("\r\n", "\n")
        key = (ref, start, text)
        if key in seen:
            return False
        seen.add(key)
        parts = text.split("\n")
        last = start + len(parts) - 1
        last_cited[ref] = max(last_cited.get(ref, 0), last)
        if whole and whole_ends.setdefault(ref, last) != last:
            return False
        clipped = text.endswith("\n") and not whole
        end = span.get("end_line", last - int(clipped))
        if type(end) is not int or not last - int(clipped) <= end <= last:
            return False
        for number, prefix in enumerate(parts, start):
            # A separator encodes a proved line ending. An empty last prefix
            # only proves a blank line if the displayed coordinate includes it.
            if number < last or whole or (clipped and end == last):
                prefix += "\n"
            location = (ref, number)
            prior = lines.get(location, "")
            if prefix.startswith(prior):
                lines[location] = prefix
            elif not prior.startswith(prefix):
                return False
        usable = usable or whole or bool(text.strip())
    return usable and all(last_cited[ref] == last for ref, last in whole_ends.items())


def lookup_value(value):
    """Normalize legacy task lookup evidence without trusting saved answer text."""
    if 'current_repository_reads' in value or value.get('status') != 'validated':
        return value
    sources = value.get('sources', [])
    if not isinstance(sources, list) or not isinstance(value.get('evidence'), list):
        return value
    hashes = {s.get('ref'): s.get('content_hash') for s in sources if isinstance(s, dict) and isinstance(s.get('ref'), str)}
    reads = [{'path': e.get('ref'), 'sha256': hashes.get(e.get('ref')),
              'start_line': e.get('line'), 'content': e.get('text'),
              'complete_file': e.get('complete_file', False)}
             for e in value['evidence'] if isinstance(e, dict) and isinstance(e.get('ref'), str)]
    return {**value, 'current_repository_reads': reads}


def handle(value):
    ref = value.get('evidence_ref')
    return ref if isinstance(ref, str) and re.fullmatch(r'[A-Za-z0-9_-]{24}', ref) else None
