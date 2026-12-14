"""Evidence eligibility for the prepared read-only prompt, without inference."""
import hashlib
import json

import pytest

from scripts.token_evaluation import reader_trace
from scripts.token_evaluation.protocol import digest

QUESTION = 'How many requests are made?'


def record_for(root, *, source=b'attempts = 3\n', page_changes=None, trace_changes=None):
    (root / 'handler.py').write_bytes(source)
    files = {'handler.py': hashlib.sha256(source).hexdigest()}
    page = dict(path='handler.py', content='attempts = 3', start_line=1, end_line=1,
                complete_file=True, evidence_ref='x' * 24)
    page.update(page_changes or {})
    counts = dict(admitted=1, succeeded=1, denied=0)
    data = dict(results=[page], observed_trace_paths=['handler.py'], pending_paths=[],
                pending_truncated=False, coverage='Static imports only.', read_accounting=counts)
    data.update(trace_changes or {})
    blocks = [{'type': 'text', 'text': json.dumps(value)} for value in
              (data, {'research_budget': dict(counts, remaining=4)})]
    return dict(kind='reader_trace', task_id='reader', question_sha256=hashlib.sha256(QUESTION.encode()).hexdigest(),
                snapshot_sha256=digest(files), arguments={'paths': ['handler.py']},
                result={'content': blocks}), files


@pytest.mark.parametrize('change', [
    {'pending_paths': ['other.py']}, {'pending_truncated': True},
    {'unresolved_paths': ['other.py']}, {'unresolved_truncated': True},
])
def test_unresolved_trace_never_promises_complete_files(tmp_path, change):
    record, files = record_for(tmp_path, trace_changes=change)
    reader_trace.verify_sources(record, tmp_path, files, QUESTION, 6)
    assert 'trace has gaps' in reader_trace.instructions(record, 6)
    assert reader_trace.budget_for(record)['completed_paths'] == []
    assert reader_trace.projection(record)['pages'][0]['content'] == 'attempts = 3'


def test_partial_and_redacted_files_require_gap_guidance(tmp_path):
    record, files = record_for(tmp_path, page_changes=dict(
        content='attempts', complete_file=False, start_offset=0, end_offset=8, next_offset=8))
    reader_trace.verify_sources(record, tmp_path, files, QUESTION, 6)
    assert 'trace has gaps' in reader_trace.instructions(record, 6)
    assert reader_trace.budget_for(record)['completed_paths'] == []
    assert reader_trace.projection(record)['pages'][0]['next_offset'] == 8
    record, files = record_for(tmp_path, source=b'password = "example"\n', page_changes=dict(content='[REDACTED]'))
    reader_trace.verify_sources(record, tmp_path, files, QUESTION, 6)
    assert 'trace has gaps' in reader_trace.instructions(record, 6)
    assert reader_trace.budget_for(record)['completed_paths'] == []


def test_compact_ranges_keep_final_blank_lines_and_reject_repeated_paths(tmp_path):
    trace, files = record_for(tmp_path, source=b'attempts = 3\n\n',
                              page_changes=dict(content='attempts = 3\n', end_line=2))
    trace['version'] = 3
    reader_trace.verify_sources(trace, tmp_path, files, QUESTION, 6)
    visible = reader_trace.projection(trace)
    assert reader_trace.cited_projection(visible)['pages'] == [
        dict(cite='handler.py:1-2', content='attempts = 3\n', complete_file=True)]
    visible['pages'].append(visible['pages'][0])
    with pytest.raises(ValueError, match='citation bounds'):
        reader_trace.cited_projection(visible)


def test_reject_false_completeness_or_stale_source_before_delivery(tmp_path):
    record, files = record_for(tmp_path, page_changes={'content': 'attempts'})
    with pytest.raises(ValueError, match='current source'):
        reader_trace.verify_sources(record, tmp_path, files, QUESTION, 6)
    record, files = record_for(tmp_path)
    reader_trace.verify_sources(record, tmp_path, files, QUESTION, 6)
    assert 'read in full' in reader_trace.instructions(record, 6)
    assert reader_trace.budget_for(record)['completed_paths'] == ['handler.py']
    (tmp_path / 'handler.py').write_text('attempts = 9\n')
    with pytest.raises(ValueError, match='current source'):
        reader_trace.verify_sources(record, tmp_path, files, QUESTION, 6)
    with pytest.raises(ValueError, match='balance'):
        reader_trace.instructions(record, 7)
