"""Incomplete metadata is observation, never abstention or a quality verdict."""
import hashlib
import json

import pytest
from test_protocol import manifest
from test_report import run as run

from scripts.token_evaluation.protocol import validate_contract
from scripts.token_evaluation.publication_diagnostics import observation, trace_hash, trace_path

EVENTS = [
    {'event': 'tool_catalog', 'publish_present': False, 'after_notification': False},
    {'event': 'tools_list_changed'},
    {'event': 'source_read', 'reference_returned': True},
    {'event': 'tool_catalog', 'publish_present': True, 'after_notification': True},
]


def observe(tmp_path, events, *, suffix=''):
    path = trace_path(tmp_path, 'attempt')
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = ('\n'.join(json.dumps(e) for e in events) + suffix).encode()
    path.write_bytes(raw)
    before = path.stat().st_mtime_ns
    result = observation(tmp_path, 'attempt', trace_hash(path))
    assert path.read_bytes() == raw and path.stat().st_mtime_ns == before
    return result


def test_abrupt_shutdown_retains_only_observed_facts(tmp_path):
    result = observe(tmp_path, EVENTS, suffix='\n')
    assert result['status'] == 'partial_metadata' and not result['summary_present']
    assert result['tool_publication_activity'] == 'no_attempt_observed'
    assert result['observed'] == {'referenced_read': True, 'refreshed_with_publish': True,
                                  'publication_attempts': 0, 'publication_outcomes': 0}
    assert result['model_visible_catalog'] == result['abstention_reason'] == 'unobserved'
    assert not {'eligible', 'pending_requests', 'quality', 'stored'} & result.keys()
    # Hash mismatch cannot turn captured metadata into trustworthy observations.
    assert observation(tmp_path, 'attempt', '0' * 64)['status'] == 'unavailable'


def test_wire_hashes_follow_observed_refresh_order(tmp_path):
    events = [dict(event='catalog_size', sha256=k * 64, bytes=42) for k in 'ab']
    assert observe(tmp_path, events)['wire_sha256'] == {'catalog': ['a' * 64, 'b' * 64]}
    events[0]['sha256'] = 'not a hash'
    assert 'wire_sha256' not in observe(tmp_path, events)


def test_only_ordered_hash_bound_catalog_refresh_can_show_research_only(tmp_path):
    # A completed last read can exhaust the allowance without a denied request.
    before = [dict(event='catalog_size', bytes=2774, sha256='a' * 64),
              dict(event='schema_size', bytes=1670, sha256='b' * 64), EVENTS[0]]
    after = [dict(event='catalog_size', bytes=288, sha256='c' * 64),
             dict(event='schema_size', bytes=97,
                  sha256='cc2d8b7c786f37dbaa0e87bf9c755767232ffd3a679973b90542492674a618dc'),
             dict(event='tool_catalog', publish_present=False, after_notification=True)]
    notice, read = EVENTS[1:3]
    events = before + [notice, read] + after
    result = observe(tmp_path, events)
    assert result['catalog_refresh'] == dict(schema_changed=True, research_only=True)
    assert result['model_visible_catalog'] == 'unobserved'
    assert observation(tmp_path, 'attempt', '0' * 64)['catalog_refresh'] is None
    for incomplete in (before + [read], before + after, events[:-1], events + [notice],
                       before + [notice] + after[::-1], [notice, read] + after):
        assert observe(tmp_path, incomplete)['catalog_refresh'] is None


def test_partial_attempts_do_not_invent_outcomes_or_preserve_stale_refresh(tmp_path):
    events = EVENTS + [{'event': 'publication_attempt'}, {'event': 'tools_list_changed'}]
    result = observe(tmp_path, events)
    assert result['tool_publication_activity'] == 'attempt_observed'
    assert result['observed']['publication_attempts'] == 1
    assert result['observed']['publication_outcomes'] == 0
    assert not result['observed']['refreshed_with_publish']
    result = observe(tmp_path, events + [
        {'event': 'publication_outcome', 'tool_error': False, 'stored': True, 'queued': False}])
    assert result['observed']['publication_outcomes'] == 1
    assert result['status'] == 'partial_metadata'  # Still not a complete task trace.


@pytest.mark.parametrize('extra', [
    {'event': 'source_read', 'reference_returned': 1},
    {'event': 'source_read', 'reference_returned': True, 'secret': 'PRIVATE'},
    {'event': 'abstained', 'reason': 'PRIVATE'},
    {'event': 'summary', 'status': 'PRIVATE'},
    {'event': ['source_read']}, None, 'PRIVATE',
])
def test_invalid_metadata_never_falls_back_to_an_abstention_or_echo(tmp_path, extra):
    result = observe(tmp_path, EVENTS + [extra])
    assert result['status'] == 'unavailable'
    assert 'PRIVATE' not in str(result) and result['abstention_reason'] == 'unobserved'


def test_event_order_bounds_and_truncation_fail_closed(tmp_path):
    for events in ([EVENTS[-1]], [
        {'event': 'publication_outcome', 'tool_error': False, 'stored': True, 'queued': False}],
        [EVENTS[0]] * 257):
        assert observe(tmp_path, events)['status'] == 'unavailable'
    assert observe(tmp_path, EVENTS, suffix='\n{"event":')['status'] == 'unavailable'
    path = trace_path(tmp_path, 'attempt')
    raw = b' ' * ((1 << 20) + 1)
    path.write_bytes(raw)
    assert observation(tmp_path, 'attempt', hashlib.sha256(raw).hexdigest())['status'] == 'unavailable'


def test_new_collector_does_not_reinterpret_historical_protocols(tmp_path):
    spec = manifest(tmp_path)
    assert spec['contract'] == 'colony.token-evaluation/51'
    for version in (15, 16, 19, 33):
        with pytest.raises(ValueError, match='original pinned collector'):
            validate_contract({**spec, 'contract': f'colony.token-evaluation/{version}'})


def test_partial_diagnostics_do_not_change_grades_usage_or_reviewer_packet(run, tmp_path, monkeypatch):
    from scripts.token_evaluation.report import mask, report

    root, _, _ = run
    original = report(root, root / 'quality.json', root / 'before.json')
    packet_before = (root / 'masked/answers.json').read_bytes()
    partial = observe(tmp_path / 'sidecar', EVENTS)
    monkeypatch.setattr('scripts.token_evaluation.publication_diagnostics.observation',
                        lambda *args: partial)
    current = report(root, root / 'quality.json', root / 'after.json')
    for result in (original, current):
        for attempt in result['attempts']:
            attempt.pop('publication_diagnostics')
    assert current == original
    mask(root, root / 'packet-after')
    def subjects(directory):
        identities = {entry['case']: entry['id'] for entry in json.loads(
            (directory / 'private-map.json').read_text())}
        return {identities[entry['case']]: {k: v for k, v in entry.items() if k != 'case'}
                for entry in json.loads((directory / 'answers.json').read_text())}
    assert subjects(root / 'packet-after') == subjects(root / 'masked')
    assert (root / 'masked/answers.json').read_bytes() == packet_before


@pytest.mark.parametrize('outcome,receipt', [
    ('stored', {'stored': True, 'id': 'gateway'}),
    ('rejected', {'stored': False, 'reason': 'invalid_evidence_selection'}),
])
def test_host_save_is_reported_separately_from_zero_model_calls(tmp_path, outcome, receipt):
    from scripts.token_evaluation.publication_diagnostics import host_publication

    result = observe(tmp_path, EVENTS)
    assert result['tool_publication_activity'] == 'no_attempt_observed'
    assert result['observed']['publication_attempts'] == 0
    host = host_publication({'decision': {'content': 'private'}, 'outcome': outcome, 'receipt': receipt})
    assert host == {'decision': 'save', 'outcome': outcome, 'reason': receipt.get('reason')}


def test_initial_catalog_is_distinct_from_later_visibility(tmp_path):
    assert observe(tmp_path, EVENTS)['initial_publish_listed'] is False
    assert observe(tmp_path, [dict(EVENTS[0], publish_present=True)])['initial_publish_listed'] is True
    assert observe(tmp_path, [EVENTS[2]])['initial_publish_listed'] is None


def test_decline_metadata_cannot_grant_a_listing_or_charge(tmp_path):
    from scripts.token_evaluation import startup

    files = startup.paths(tmp_path, "case")
    files["adapter"].parent.mkdir()
    journal = startup.StartupJournal(files["adapter"], ["file.py"])
    with pytest.raises(ValueError, match="invalid preview decline"):
        journal.initialize("Task paths: []", preview_decline="character_limit")
    journal.initialize("fallback", preview_decline="character_limit")
    entry = startup.inspect(tmp_path, "case", startup.hashes(files), ["file.py"], 6,
                            configured=True, completed=False)
    assert entry["preview_decline"] == "character_limit"
    assert entry["charged_units"] == 0
    path = files["adapter"]
    path.write_text(path.read_text().replace("character_limit", "unknown"))
    with pytest.raises(ValueError, match="invalid preview decline"):
        startup.inspect(tmp_path, "case", startup.hashes(files), ["file.py"], 6,
                        configured=True, completed=False)
