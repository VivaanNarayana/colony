"""Private overlap accounting for host evidence and subsequent task reads."""
import re

from . import initial_trace
from .evidence import _objects, verify_current_reads
from .task_evidence import lookup_value, verified_reads


def _lookup_lines(trace, root, files):
    if not initial_trace.verified_reader(trace):
        return set()
    # Attestation adds only source hashes to the exact visible compact projection.
    event, = initial_trace.events(trace, attest_sources=True)
    value, = _objects(event['item'])
    reads = lookup_value(value)['current_repository_reads']
    spans = verify_current_reads(reads, root, files)
    return {(span['path'], files[span['path']], n)
            for span in spans for n in range(span['start'], span['end'] + 1)}


def _refresh_request(question):
    # A path or a question about current behavior does not establish refresh intent.
    # Record only an explicit instruction, never infer intent from a model call.
    from colony.task_mcp import _question_prose
    if re.search(r'(?:^|[.!?]\s+)(?:please\s+)?(?:refresh|re-?read|recheck)\b',
                 _question_prose(question).strip(), re.I):
        return True
    return None


def read_counts(events, root, files, task, *, host_trace=None):
    """Count each verified line once per delivery. Preserve the read-only legacy counters."""
    host = initial_trace.events(host_trace)
    if host and events[:len(host)] != host:
        raise ValueError('Host evidence prefix changed')
    supplied = _lookup_lines(host_trace, root, files)
    seen, lines = set(), set()
    delivered = {}
    counts = dict(repeated_source_pages=0, new_read_lines=0, repeated_read_lines=0)
    overlap = dict(lookup_lines=len(supplied), new_lines=0, repeated_lines=0,
                   fully_repeated_calls=0, partially_repeated_calls=0, new_calls=0,
                   explicit_refresh_requested=_refresh_request(task.get('question', '')))
    for index, event in enumerate(events):
        item = event.get('item', {})
        if (event.get('type') != 'item.completed' or item.get('type') != 'mcp_tool_call'
                or item.get('server') != 'colony' or item.get('tool') not in {'read', 'trace_read'}
                or item.get('status') != 'completed'):
            continue
        repeated = new = 0
        for value in _objects(item):
            for spans, source, page in verified_reads(item, value, root, files, task, pages=delivered):
                if not source or not spans:
                    continue
                if "reused_lines" in page:
                    spans = [s for s in spans if not any(a <= s["start"] <= b for a, b in page["reused_lines"])]
                    if not spans:
                        continue
                key = (source['ref'], source['content_hash'], page['start_line'], page['end_line'],
                       page.get('start_offset'), page.get('end_offset'))
                counts['repeated_source_pages'] += key in seen
                seen.add(key)
                for span in spans:
                    line = (source['ref'], source['content_hash'], span['start'])
                    counts['repeated_read_lines' if line in lines else 'new_read_lines'] += 1
                    if line in supplied or line in lines:
                        repeated += 1
                    else:
                        new += 1
                    lines.add(line)
        if index < len(host) or not (new or repeated):
            continue
        overlap['new_lines'] += new
        overlap['repeated_lines'] += repeated
        if not repeated:
            overlap['new_calls'] += 1
        elif new:
            overlap['partially_repeated_calls'] += 1
        else:
            overlap['fully_repeated_calls'] += 1
    return counts, overlap
