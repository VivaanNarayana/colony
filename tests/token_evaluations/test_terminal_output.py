import hashlib
import json

import pytest

from scripts.token_evaluation import terminal


def answer(publication):
    text = json.dumps({'facts': ['fact'], 'sources': ['file:1'], 'publication': publication})
    return {'text': text, 'answer_sha256': hashlib.sha256(text.encode()).hexdigest()}


def test_projection_preserves_raw_binding_and_records_only_acknowledged_saves():
    decision = {'applicability': 'scope', 'content': 'finding', 'evidence_refs': ['ref']}
    raw = answer(decision)
    for receipt, outcome in [
        ({'stored': True, 'id': 'one'}, 'stored'),
        ({'stored': False, 'queued': True, 'id': 'one'}, 'queued'),
        ({'stored': False, 'reason': 'publication_outcome_unknown'}, 'unknown'),
        ({'stored': False, 'reason': 'evidence_rejected'}, 'rejected'),
    ]:
        projected = terminal.bind(raw, receipt)
        assert projected['terminal_publication']['outcome'] == outcome
        assert projected['terminal_publication']['raw_answer_sha256'] == raw['answer_sha256']
        assert json.loads(projected['text']) == {'facts': ['fact'], 'sources': ['file:1']}
        assert bool(terminal.publication_events(projected)) is (outcome == 'stored')
    with pytest.raises(ValueError, match='Unbound'):
        terminal.bind(answer(None), {'stored': True, 'id': 'invented'})


@pytest.mark.parametrize('raw', ['{', '{"facts":[],"sources":[]}', '{"facts":[],"sources":[],"publication":null,"publication":{}}'])
def test_partial_or_ambiguous_envelope_cannot_publish_or_pass_format(raw):
    assert terminal.split(raw) is None
    projected = terminal.bind({'text': raw, 'answer_sha256': 'raw'}, {'stored': False, 'reason': 'invalid_envelope'})
    assert not projected['text']
    assert not terminal.publication_events(projected)
