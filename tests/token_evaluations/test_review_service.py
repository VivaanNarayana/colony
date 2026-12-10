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
