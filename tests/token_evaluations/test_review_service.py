import hashlib
import json

import pytest
from pydantic import ValidationError

from scripts.token_evaluation import quality
from scripts.token_evaluation.review_service import CaseReview, Grade


def test_one_handle_binds_paging_and_validated_submission(tmp_path):
    row = {k: [] for k in ('current_sources', 'tool_receipts', 'observed_current_evidence')}
    row.update(case='a' * 32, answer='answer', question='question', oracle={}, rubric={},
               evidence_limit='', tool_receipt_limits={}, output_instruction='')
    rows = [row, {**row, 'case': 'b' * 32}]
    service = CaseReview(rows, quality.packet_digest(rows), tmp_path, quality)
    first = service.next_case()['handle']
    assert json.loads(service.page(first, 'answer')['json_fragment']) == 'answer'
    verdict = {'verdict': 'unresolved', 'rationale': 'Insufficient evidence.', 'findings': []}
    data = dict(uncertainty='Limited evidence', complete=verdict, correct=verdict, grounded=verdict)
    with pytest.raises(ValidationError):
        Grade.model_validate({**data, 'correct': {**verdict, 'verdict': 'probably'}})
    with pytest.raises(ValueError, match='correct: Resolved judgments'):
        service.submit(first, Grade.model_validate({**data, 'correct': {**verdict, 'verdict': 'passed'}}))
    assert service.next_case()['handle'] == first
    second = service.submit(first, Grade.model_validate(data))['handle']
    assert second != first and second != row['case']
    with pytest.raises(ValueError, match='handle'):
        service.page(first, 'answer')
    assert service.submit(second, Grade.model_validate(data))['finished']
    assert len(list(tmp_path.glob('*.grade.json'))) == 2


def test_ranges_presentation_preserves_gaps_receipts_and_lossless_paging(tmp_path):
    text = 'first\nsecond\nnot observed\nfourth\n'
    source = {'path': 'a.py', 'content': text, 'sha256': hashlib.sha256(text.encode()).hexdigest()}
    spans = [{'path': 'a.py', 'sha256': source['sha256'], 'start': n, 'end': n,
              'content': text.splitlines()[n-1]} for n in (2, 4, 1)]
    row = dict(case='a'*32, current_sources=[source], observed_current_evidence=spans,
               tool_receipts=[{'id': 'tool-1'}], question='Question', answer='Answer', oracle={},
               rubric={}, evidence_limit='', tool_receipt_limits={}, output_instruction='')
    packet = [row]
    service = CaseReview(packet, quality.packet_digest(packet), tmp_path, quality, presentation='ranges')
    delivered = service.next_case()
    assert delivered['observed_line_ranges'] == {'a.py': [[1, 2], [4, 4]]}
    assert 'observed_current_evidence' not in delivered and delivered['tool_receipts'] == row['tool_receipts']
    assert json.loads(service.page(delivered['handle'], 'observed_current_evidence')['json_fragment']) == spans
    assert json.loads(service.page(delivered['handle'], 'current_sources')['json_fragment']) == [source]
    assert 'task claims' in Grade.model_json_schema()['properties']['complete']['description']
