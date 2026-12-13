import hashlib
import json

import pytest
from test_evidence import trace as trace
from test_protocol import manifest

from scripts.token_evaluation import initial_trace, native, receipt
from scripts.token_evaluation.evidence import evaluate_mechanisms
from scripts.token_evaluation.report import activity


def record(question, value, *, identity='reader'):
    return {'kind': 'lookup', 'task_id': identity, 'question_sha256': hashlib.sha256(question.encode()).hexdigest(),
            'outcome': 'delivered', 'suffix': initial_trace.LOOKUP_FRAME + json.dumps(value, separators=(',', ':')) + '\n'}


@pytest.mark.parametrize('corruption', [None, 'question', 'attempt', 'input', 'omitted', 'disabled'])
def test_lookup_receipt_binds_retained_input(tmp_path, corruption):
    protocol = manifest(tmp_path)
    protocol['track'] = 'natural'
    protocol['target'].update(adapter='task', initial_lookup=True)
    task = {**protocol['workloads'][0]['tasks'][0], 'phase': 'reuse'}
    task.pop('host_intent', None)
    packet = record(task['question'], {'hit': False, 'reason': 'no_relevant_trail'})
    body = native._prompt(protocol, task, '') + packet['suffix']
    if corruption == 'input':
        body = body.replace('no_relevant_trail', 'changed')
    path = tmp_path / 'prompts' / 'reader.txt'
    path.parent.mkdir()
    path.write_bytes(body.encode())
    invocation = {'id': 'reader', 'initial_lookup': packet, 'guidance_sha256': hashlib.sha256(b'').hexdigest(),
                  'prompt_sha256': hashlib.sha256(body.encode()).hexdigest()}
    if corruption == 'question':
        packet['question_sha256'] = '0' * 64
    if corruption == 'attempt':
        packet['task_id'] = 'another-reader'
    if corruption == 'omitted':
        del invocation['initial_lookup']
    if corruption == 'disabled':
        del protocol['target']['initial_lookup']
    if corruption:
        with pytest.raises(ValueError):
            receipt._prompt(tmp_path, invocation, protocol, task, 'colony')
    else:
        receipt._prompt(tmp_path, invocation, protocol, task, 'colony')


@pytest.mark.parametrize('corruption', [None, 'wrong_id', 'wrong_hash', 'changed_content', 'withheld'])
def test_zero_worker_calls_need_verified_writer_and_current_lines(trace, corruption):
    root, protocol, events, answer, _, _ = trace
    question = 'For the same setup, what are alpha and beta?'
    task = protocol['workloads'][0]['tasks'][1]
    task.update(phase='reuse', question=question)
    if corruption == 'wrong_id':
        answer['id'] = 'different'
    if corruption == 'wrong_hash':
        answer['sources'] = [{'ref': 'a.py', 'content_hash': '0' * 64}]
    if corruption == 'changed_content':
        answer['current_repository_reads'][0]['content'] = 'forged'
    packet = record(question, answer)
    if corruption == 'withheld':
        packet.update(outcome='oversize', suffix='')
    rows = []
    for name in ('learn', 'reuse'):
        path = root / (name + '.jsonl')
        path.write_text('\n'.join(map(json.dumps, events['learn'])) if name == 'learn' else '', encoding='utf-8')
        rows.append({'id': name, 'task': name, 'arm': 'colony', 'workload': 'w', 'events_path': str(path)})
    rows[-1]['initial_lookup'] = packet
    proof = evaluate_mechanisms(root, protocol, rows)['reuse']
    assert proof['useful_reuse'] is (corruption is None)
    counts = activity(path, 'task', host_trace=packet)
    assert counts['first_mcp_action'] is None and counts['physical_mcp_calls'] == counts['research_calls'] == 0
    assert counts['host_lookup_attempts'] == 1 and counts['host_lookup_delivered'] == (corruption != 'withheld')
    path.write_text(json.dumps(events['reuse'][0]), encoding='utf-8')
    counts = activity(path, 'task', host_trace=packet)
    assert counts['physical_mcp_calls'] == counts['host_lookup_attempts'] == 1
