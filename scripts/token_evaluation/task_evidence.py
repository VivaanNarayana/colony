"""Verify task read pages against frozen bytes; handles never certify truth."""
import hashlib
import json
import re
from pathlib import Path

from .read_contract import arguments, split_reads, trace_batch
from .redaction import redacted_source_lines
from .research import Research


def _reuse_verified(value, pages, canonical, digest, lines, start, span, content):
    """Accept only exact references to already delivered lines of this pinned file."""
    from colony import source_coverage

    reused = value["reused_lines"]
    if (not pages or not isinstance(reused, list) or not 1 <= len(reused) <= 128
            or not all(isinstance(r, list) and len(r) == 2 and all(type(n) is int for n in r) for r in reused)
            or "[REDACTED]" in content):
        return False
    end = start + content.count("\n") - int(len(content) < len(span) and span[len(content)] != "\n")
    if (source_coverage.intersections(start, end, reused) != reused
            or source_coverage.render(content, start, reused) != value.get("content")):
        return False
    needed = {n for a, b in reused for n in range(a, b + 1)}
    for (path, sha, first, last), intervals in pages.items():
        if (path, sha) != (canonical, digest) or first > end or last < start:
            continue
        position = 0
        for n in range(first, min(last, end) + 1):
            length = len(lines[n - 1])
            if n in needed and any(a <= position and position + length <= b for a, b in intervals):
                needed.remove(n)
            position += length + 1
        if not needed:
            return True
    return False


def verified_page(item, value, root, files, task, *, pages=None, bounded_page=False, _sizes=None):
    """Credit fully delivered, unchanged lines only, never redacted or partial lines."""
    args = arguments(item)
    if args is None or args.batch is not None:
        return [], None
    path = args.path if args.path is not None else task.get('host_intent', {}).get('direct_path')
    if isinstance(path, str) and path.startswith('def:'):
        # Independently bind a combined operation to the frozen allowlist.
        name = path[4:]
        if not name.isidentifier() or bounded_page:
            return [], None
        try:
            matches = Research(Path(root), files=files).search(name)
            blocks = [json.loads(block.text) for block in matches]
            if sum(len(block['matches']) for block in blocks) >= 120:
                return [], None
            definitions = []
            for block in blocks:
                if not block['path'].endswith('.py'):
                    continue
                for line in block['matches']:
                    text = line.partition(': ')[2]
                    if re.match(r'(?:async\s+)?def\s+' + re.escape(name) + r'\b', text.lstrip()):
                        if text != text.lstrip():
                            return [], None
                        definitions.append(block['path'])
            if len(definitions) != 1:
                return [], None
            path = definitions[0]
        except (OSError, ValueError, UnicodeError):
            return [], None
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
        if "reused_lines" in value:
            if offset or value.get("complete_file") is not False:
                return [], None
            if bounded_page:
                length = value.get("end_offset", len(span))
                if type(length) is not int or not 0 < length <= len(content):
                    return [], None
                content = content[:length]
            if not _reuse_verified(value, pages, canonical, digest, lines, start, span, content):
                return [], None
        elif bounded_page:
            delivered = value.get('content')
            if (not isinstance(delivered, str) or not content.startswith(delivered)
                    or (content and not delivered) or len(delivered.encode('utf-8')) > 16000):
                return [], None
            content = delivered
        stop = offset + len(content)
        complete = start == 1 and end == len(lines) and offset == 0 and stop == len(span)
        if "reused_lines" in value:
            value = dict(value, content=content, complete_file=complete)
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
        if _sizes is not None:
            _sizes.append(len(content.encode("utf8")))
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
    if item.get('tool') == 'trace_read':
        bound = trace_batch(item, value)
        if bound is None:
            return []
        item, value = bound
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
    # A compressed batch must fit the original byte allowance before projection.
    compact = batch and any("reused_lines" in v for _, v in entries)
    tracked = (pages or {}).copy() if compact else pages
    sizes = []
    for child, result in entries:
        if 'error' in result:
            continue
        spans, source = verified_page(child, result, root, files, task,
                                      pages=tracked, bounded_page=batch, _sizes=sizes)
        if compact and not source:
            return []
        verified.append((spans, source, result))
    if compact:
        if sum(sizes) > 16000:
            return []
        if pages is not None:
            pages.update(tracked)
    return verified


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
