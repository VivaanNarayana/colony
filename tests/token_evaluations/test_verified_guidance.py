"""Offline controls for explicit counts and narrow schedule intent."""
import json

import pytest

from scripts.token_evaluation import answer_diagnostics, native, reader_trace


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
