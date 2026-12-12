"""Validate charged, read-only source traces and project their evidence into the first prompt."""
import json

from .protocol import digest, require
from .research_budget import receipt
from .task_evidence import verified_reads


def event(record):
    require(set(record) == {'kind', 'task_id', 'question_sha256', 'snapshot_sha256', 'arguments', 'result'}
            and record['kind'] == 'reader_trace', 'Malformed reader trace')
    args, result = record['arguments'], record['result']
    require(isinstance(args, dict) and set(args) == {'paths'} and isinstance(args['paths'], list)
            and 1 <= len(args['paths']) <= 2 and all(isinstance(path, str) for path in args['paths'])
            and isinstance(result, dict) and set(result) == {'content'}
            and isinstance(result['content'], list) and len(result['content']) == 2,
            'Invalid reader trace envelope')
    return {'type': 'item.completed', 'origin': 'host_reader_trace', 'item': {
        'id': 'host-reader-trace', 'type': 'mcp_tool_call', 'server': 'colony',
        'tool': 'trace_read', 'status': 'completed', 'arguments': args, 'result': result}}


def _blocks(item):
    source, accounting = item['result']['content']
    budget = receipt(accounting)
    require(budget and isinstance(source, dict) and source.get('type') == 'text'
            and isinstance(source.get('text'), str), 'Missing reader trace budget or source')
    data = json.loads(source['text'])
    require(isinstance(data, dict) and isinstance(data.get('results'), list)
            and all(isinstance(page, dict) for page in data['results'])
            and isinstance(data.get('coverage'), str), 'Missing reader trace pages')
    return data, budget


def projection(record):
    data, budget = _blocks(event(record)['item'])
    visible = {key: data[key] for key in ('coverage', 'count_guidance', 'pending_paths', 'pending_truncated',
                                          'unresolved_paths', 'unresolved_truncated') if key in data}
    visible['research_budget'] = budget
    visible['pages'] = [{key: page[key] for key in ('path', 'start_line', 'end_line', 'content', 'next_offset', 'error')
                         if key in page} for page in data['results']]
    return visible


def verify_sources(record, root, files, question, maximum):
    from colony.task_mcp import _outer_count_request, _question_prose
    from colony.task_startup import StartupFiles

    item = event(record)['item']
    require(record['snapshot_sha256'] == digest(files), 'Reader trace snapshot changed')
    startup = StartupFiles(list(files), maximum, None, None)
    roots = startup.reader_roots(question, _outer_count_request(_question_prose(question)))
    require(roots == item['arguments']['paths'] and len(files) < maximum, 'Reader trace roots changed')
    data, budget = _blocks(item)
    paths = data.get('observed_trace_paths')
    require(isinstance(paths, list) and paths[:len(roots)] == roots and all(isinstance(p, str) and p in files for p in paths)
            and len(set(paths)) == len(paths) == budget['admitted']
            and budget['admitted'] + budget['remaining'] == maximum - 1 and not budget['denied']
            and data.get('read_accounting') == {k: budget[k] for k in ('admitted', 'denied', 'succeeded')},
            'Reader trace accounting changed')
    pages = data['results']
    # Failed or withheld dependencies can consume allowance without returning a page.
    delivered = [p.get('path') for p in pages]
    require(delivered == [path for path in paths if path in delivered]
            and all('content' not in p and p.get('evidence_ref') is None for p in pages if 'error' in p),
            'Invalid reader trace pages')
    checked = verified_reads(item, data, root, files, {})
    require(len(checked) == budget['succeeded'] == sum('error' not in p for p in pages)
            and all(source for _, source, _ in checked), 'Reader trace differs from current source')
