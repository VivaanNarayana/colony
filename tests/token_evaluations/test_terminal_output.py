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


@pytest.mark.parametrize('indices', [[], [True], [-1], [3], ['1'], [1, 1], 1])
def test_indexed_writer_rejects_ambiguous_or_missing_facts(indices):
    raw = answer({'fact_indices': indices, 'applicability': 'scope', 'evidence_refs': ['batch:a.py']})
    assert terminal.split(raw['text'], indexed=True) is None


def test_indexed_writer_saves_only_explicit_ordered_subset_and_binds_raw_selection():
    decision = {'fact_indices': [2, 0], 'applicability': 'scope', 'evidence_refs': ['batch:a.py']}
    facts = ['First (a.py:1)', 'Unselected (a.py:2)', 'Third (a.py:3)']
    raw = json.dumps({'facts': facts, 'sources': ['a.py:1-3'], 'publication': decision})
    envelope = {'text': raw, 'answer_sha256': hashlib.sha256(raw.encode()).hexdigest()}
    projected = terminal.bind(envelope, {'stored': True, 'id': '1'}, indexed=True)
    record = projected['terminal_publication']
    assert record['authored_selection'] == decision
    assert record['raw_answer_sha256'] == envelope['answer_sha256']
    assert json.loads(projected['text'])['facts'] == facts
    submitted = terminal.publication_events(projected)[0]['item']['arguments']
    assert submitted == {**{k: decision[k] for k in ('applicability', 'evidence_refs')},
                         'content': facts[2] + '\n' + facts[0]}
    assert terminal.split(raw) is None
    assert terminal.split(answer(None)['text'], indexed=True)[1:] == (None, None)
