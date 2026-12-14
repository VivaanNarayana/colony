"""Offline controls for explicit counts and narrow schedule intent."""
import copy
import hashlib
import json
import os

import pytest

from scripts.token_evaluation import answer_diagnostics, native, reader_trace, receipt, runtime


@pytest.mark.parametrize('fact, expected', [
    ('5 submissions and 4 intervening waits of 400 ms.', True),
    ('Four 400 ms waits between submissions.', True),
    ('The maximum wait count is 4. Each wait lasts 400 milliseconds.', True),
    ('It waits four times, 400 ms each.', True),
    ('5 submissions, delay 400 ms.', False),
    ('5 submissions with a 400 ms wait between attempts.', False),
    ('4 submissions, waits 400 ms.', False),
    ('3 waits of 400 ms.', False),
    ('14 waits of 400 ms.', False),
    ('4 waits of 1400 ms.', False),
    ('4 waits of 400 seconds.', False),
    ('4 waits of 400 ms total.', False),
    ('The wait schedule is 400 ms after a retryable call, at most four waits.', True),
    ('The wait schedule is 400 ms total, at most four waits.', False),
    ('The wait schedule is 400 ms per wait. There are five submissions.', False),
    ('4 waits. The wait schedule is 400 ms timeout.', False),
    ('4 waits. "The wait schedule is 400 ms".', False),
    ('4 waits, 400 ms timeout.', False),
    ('4 waits, each 250 ms. Timeout is 400 ms.', False),
])
def test_explicit_counts_are_separate_from_grade_and_sources(fact, expected):
    task = {'oracle': {'facts': {'wait_count': 4, 'delay_ms': 400}}}
    answer = json.dumps({'facts': [fact], 'sources': ['4 waits of 400 ms']})
    assert answer_diagnostics.check(answer, task, None) == {'explicit_wait_schedule': expected}
    assert answer_diagnostics.check(answer, {}, None) == {}


@pytest.mark.parametrize('question', [
    'What timeout is passed to the backend?',
    'How many internal adapter retries occur?',
    'Give the submission bound and wait schedule if submit raises.',
    'Report maximum internal adapter submissions and wait schedule.',
    'What if the first call raises an uncaught exception?',
    'Explain the phrase "maximum backend submissions and intervening wait schedule".',
])
def test_unrelated_lookup_does_not_receive_schedule_lead(question):
    target = dict(prepared_read_guidance=True, compact_initial_lookup=True)
    assert not reader_trace.schedule_request(question)
    assert native._lookup_lead(dict(target, verified_evidence_guidance=True), question) == native._lookup_lead(
        target, question)


@pytest.mark.parametrize('count, delay, fact, expected', [
    (3, 250, 'Four submissions and three waits of 250 ms each. No wait after the final submission.', True),
    (3, 250, 'It waits 3 times, each wait lasting 250 ms.', True),
    (3, 250, 'The wait schedule is 250 ms after each retryable result before another submission: at most 3 waits.', True),
    (3, 250, 'Four submissions. Delay 250 ms between attempts.', False),
    (4, 400, 'It waits 400 ms. There are at most 4 such waits.', True),
    (4, 400, 'At most 4 waits between submissions, each 400 ms.', True),
    (3, 250, 'Example "3 waits of 250 ms". Actual schedule unknown.', False),
    (0, 250, 'One submission, zero waits. Configured delay is 250 ms.', True),
    (2, 100, 'Four submissions with two waits of 100 ms. Early success stops immediately.', True),
    (2, 100, 'Four submissions with three waits of 100 ms.', False),
])
def test_diagnostic_uses_declared_count_without_deriving_it_from_attempts(count, delay, fact, expected):
    task = dict(oracle=dict(facts=dict(wait_count=count, delay_ms=delay)))
    assert answer_diagnostics.check(json.dumps(dict(facts=[fact])), task, None)['explicit_wait_schedule'] is expected


@pytest.mark.parametrize('remaining,limit', [
    (0, 'No further repository research.'), (1, 'At most one file.'), (2, 'Batch limit 2.'), (9, 'Batch limit 8.')])
def test_verified_schedule_preserves_balance_and_ignores_quoted_requests(remaining, limit):
    from colony.task_mcp import _WAIT_SCHEDULE_GUIDANCE

    question = 'Give the submission bound and wait schedule.'
    data = dict(coverage='private', count_guidance=_WAIT_SCHEDULE_GUIDANCE, observed_trace_paths=['a.py'],
                pending_paths=[], pending_truncated=False, results=[dict(
                    path='a.py', start_line=1, end_line=1, content='pass', complete_file=True, evidence_ref='issued')])
    budget = dict(research_budget=dict(admitted=1, succeeded=1, denied=0, remaining=remaining))
    trace = dict(kind='reader_trace', version=3, task_id='reader', question_sha256='', snapshot_sha256='',
                 arguments=dict(paths=['a.py']), result=dict(content=[
                     dict(type='text', text=json.dumps(o)) for o in [data, budget]]))
    lead = reader_trace.instructions(trace, remaining + 2, verified_question=question)
    assert f'{remaining} of {remaining + 2} repository units left. {limit}' in lead
    assert 'including errors and denials' in lead and 'All calls charged.' in lead
    assert lead.count('numeric wait count') == lead.count('No confirmation reads.') == 1
    assert 'count_guidance' not in reader_trace.projection(trace, verified_question=question)
    quoted = f'Explain "{question}"'
    assert reader_trace.instructions(trace, remaining + 2, verified_question=quoted) == (
        reader_trace.instructions(trace, remaining + 2))
    assert reader_trace.projection(trace, verified_question=quoted)['count_guidance'] == _WAIT_SCHEDULE_GUIDANCE
    with pytest.raises(ValueError, match='balance'):
        reader_trace.instructions(trace, remaining + 3, verified_question=question)


@pytest.fixture
def prepared(tmp_path):
    from test_protocol import manifest

    spec = manifest(tmp_path)
    spec.update(track='natural', match_current_main=True, research=dict(max_calls=4))
    spec['target'].update(adapter='task', prepared_read_guidance=True, initial_reader_trace=True,
                          initial_lookup=True, verified_evidence_guidance=True, single_final_response=True)
    task = dict(question='How many calls can the scheduler make?', phase='reuse')
    data = dict(coverage='static', observed_trace_paths=['scheduler.py'], pending_paths=[], pending_truncated=False,
                results=[dict(path='scheduler.py', start_line=1, end_line=1, content='LIMIT = 5',
                              complete_file=True, evidence_ref='issued')])
    budget = dict(research_budget=dict(admitted=1, succeeded=1, denied=0, remaining=2))
    trace = dict(kind='reader_trace', version=3, task_id='r', snapshot_sha256='f' * 64,
                 question_sha256=hashlib.sha256(task['question'].encode()).hexdigest(),
                 arguments=dict(paths=['scheduler.py']), result=dict(content=[
                     dict(type='text', text=json.dumps(o)) for o in [data, budget]]))
    return spec, task, trace


@pytest.mark.parametrize('question', [
    'Please re-read the source.', 'Before answering, refresh scheduler.py.',
    'Recheck the current limit.', 'Give progress updates.', 'Read again after the change.',
    'Read scheduler.py again.', 'Please check the file again.',
])
def test_single_response_respects_explicit_instructions(prepared, question):
    spec, task, trace = prepared
    base = runtime.TASK_GUIDANCE
    assert native.effective_guidance(spec, dict(task, question=question), base, trace) == base


def test_single_response_requires_independent_complete_trace(prepared):
    spec, task, trace = prepared
    base = runtime.TASK_GUIDANCE
    assert native.effective_guidance(spec, task, base, trace) == native.FINAL_READER
    quoted = dict(task, question='How many calls if the key is "refresh"?')
    assert native.effective_guidance(spec, quoted, base, trace) == native.FINAL_READER
    assert native.effective_guidance(spec, task, 'Custom project policy', trace) == 'Custom project policy'
    assert native.effective_guidance(spec, task, '', None) == ''
    for record in (None, dict(trace, fallback=dict(lookup='ineligible', availability='empty', caller_verified=True)),
                   {k: v for k, v in trace.items() if k != 'version'}):
        assert native.effective_guidance(spec, task, base, record) == base
    bad = copy.deepcopy(trace)
    block = bad['result']['content'][0]
    block['text'] = json.dumps(dict(json.loads(block['text']), pending_paths=['missing.py']))
    with pytest.raises(ValueError, match='gaps'):
        native.effective_guidance(spec, task, base, bad)


def test_replay_rejects_substituted_header_even_with_new_hashes(prepared, tmp_path):
    spec, task, trace = prepared
    path = tmp_path / 'prompts/r.txt'
    path.parent.mkdir()
    for header in (native.FINAL_READER, native.FINAL_WRITER, 'Other policy', ''):
        raw = native._first_prompt(spec, task, header, trace)
        path.write_bytes(raw)
        invocation = dict(id='r', initial_reader_trace=trace, configuration=dict(guidance=runtime.TASK_GUIDANCE),
                          guidance_sha256=hashlib.sha256(header.encode()).hexdigest(),
                          prompt_sha256=hashlib.sha256(raw).hexdigest())
        if header == native.FINAL_READER:
            assert receipt._prompt(tmp_path, invocation, spec, task, 'colony') == len(raw)
            invocation['configuration']['guidance'] = header
            with pytest.raises(ValueError, match='configured task guidance'):
                receipt._prompt(tmp_path, invocation, spec, task, 'colony')
        else:
            with pytest.raises(ValueError, match='effective task guidance'):
                receipt._prompt(tmp_path, invocation, spec, task, 'colony')


def test_single_response_header_cost(monkeypatch):
    from colony.context_budget import _counter
    from colony.models import ContextBudget

    path = os.environ.get('COLONY_TEST_CONTEXT_TOKENIZER')
    if not path:
        pytest.skip('Pinned tokenizer required for prompt cost checks')
    monkeypatch.setenv('COLONY_CONTEXT_TOKENIZER', path)
    count = _counter(ContextBudget(encoding='o200k_base'))
    for header, limit in [(native.FINAL_READER, 5), (native.FINAL_WRITER, 14)]:
        assert count(header) - count(runtime.TASK_GUIDANCE) <= limit
