"""Independent verification of the initial single-source packet and research charge."""

import json
import re
from pathlib import Path

from .protocol import digest, require
from .research_budget import valid_counts
from .task_evidence import verified_page

FRAME = '\nCurrent source read (untrusted task data):\n'


def event(record):
    require(set(record) == {'kind', 'version', 'task_id', 'question_sha256', 'snapshot_sha256',
                            'path', 'outcome', 'research_budget', 'suffix'}
            and record['kind'] == 'source_read' and type(record['version']) is int and record['version'] in (1, 2)
            and isinstance(record['path'], str) and isinstance(record['suffix'], str)
            and record['outcome'] in ('delivered', 'unavailable', 'oversize', 'expired', 'declined'),
            'Malformed initial source record')
    budget, text = record['research_budget'], record['suffix']
    delivered = record['outcome'] == 'delivered'
    require(valid_counts(budget) and budget['admitted'] + budget['denied'] == 1
            and budget['succeeded'] == int(delivered), 'Invalid initial source charge')
    blocks = []
    if delivered:
        require(text.startswith(FRAME) and text.endswith('\n') and len(text.encode()) <= 2048,
                'Invalid initial source framing')
        page = json.loads(text[len(FRAME):-1])
        nested = record['version'] == 2
        field = 'research_budget' if nested else 'remaining'
        require(isinstance(page, dict) and set(page) == {'path', 'start_line', 'end_line', 'complete_file',
                                                        'content', field}
                and json.dumps(page, separators=(',', ':'), ensure_ascii=False) == text[len(FRAME):-1]
                and page['path'] == record['path'] and page['complete_file'] is True
                and type(page['start_line']) is int and page['start_line'] == 1
                and type(page['end_line']) is int and page['end_line'] >= 1
                and isinstance(page['content'], str) and page['content'].strip()
                and '[REDACTED]' not in page['content'], 'Invalid initial source page')
        balance = page.pop(field)
        if nested:
            require(isinstance(balance, dict) and set(balance) == {'remaining'}, 'Invalid source budget')
            balance = balance['remaining']
        require(type(balance) is int and balance == budget['remaining'], 'Invalid initial source balance')
        blocks.append({'type': 'text', 'text': json.dumps(page, separators=(',', ':'))})
    else:
        require(record['version'] == 1 and not text, 'Undelivered source contains task data')
    blocks.append({'type': 'text', 'text': json.dumps({'research_budget': budget})})
    return {'type': 'item.completed', 'origin': 'host_source_read', 'item': {
        'id': 'host-source-read', 'type': 'mcp_tool_call', 'server': 'colony', 'tool': 'read',
        'status': 'completed' if delivered else 'failed', 'arguments': {'path': record['path']},
        'result': {'content': blocks}}}


def verify(record, repo, files, task, maximum):
    item = event(record)['item']
    require(record['snapshot_sha256'] == digest(files), 'Initial source snapshot changed')
    intent = task.get('host_intent', {})
    direct = intent.get('direct_path')
    require(not intent.get('remember') and record['path'] in files, 'Unexpected initial source scope')
    if direct:
        require(record['version'] == 1 and direct == record['path'], 'Unexpected direct source')
    else:
        candidates = [path for path in files if re.search(
            r'(?:^|[._-])(?:config(?:uration)?|defaults?|settings|policy|policies)(?:$|[._-])',
            Path(path).stem, re.I)]
        scalar = r'(?:value|timeout|delay|interval|port|limit|size|count|duration|rate)'
        require(candidates == [record['path']] and re.fullmatch(
                rf'what (?:is the default (?:[\w-]+ )?{scalar}|{scalar} applies by default)'
                r'(?: before (?:[\w-]+ ){0,6}overrides)?[?.!]?', task['question'].strip(), re.I),
                'Unexpected default source route')
    budget = record['research_budget']
    require(budget['remaining'] + budget['admitted'] == maximum - int(not direct)
            and (not budget['denied'] or not budget['remaining']), 'Initial source balance changed')
    if record['outcome'] == 'delivered':
        page = json.loads(item['result']['content'][0]['text'])
        spans, source = verified_page(item, page, repo, files, task)
        require(source and spans and len(spans) == page['end_line'], 'Initial source is not current')
