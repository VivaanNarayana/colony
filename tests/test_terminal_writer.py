import asyncio
import json

import pytest
from test_workflow import identity as identity

from colony.task_mcp import TaskMCP
from colony.workflow import Workflow


def call(server, name, **args):
    return json.loads(asyncio.run(server.call_tool(name, args))[0].text)


@pytest.mark.parametrize('scenario,expected', [
    ('skip', 'writer_skipped'), ('foreign', 'invalid_evidence_selection'), ('changed', 'evidence_rejected'),
    ('unknown', 'publication_failed_or_outcome_unknown'), ('queued', None), ('readonly', 'publication_not_eligible'),
    ('oversize', 'finding_too_large'),
])
def test_terminal_decision_fences_ordinary_and_host_writes(identity, monkeypatch, scenario, expected):
    client, repo, _ = identity
    server = TaskMCP(Workflow(client, 'team', repo, read_only=scenario == 'readonly'), 'Explain this behavior.')
    ref = call(server, 'read', path='settings.py')['evidence_ref']
    decision = {'content': 'A scoped behavior.', 'applicability': 'Default configuration', 'evidence_refs': [ref]}
    # The transport tests activate this state through the real prepare/initialize path.
    server._terminal_writer = scenario != 'readonly'
    calls = []

    def push(trail, **kwargs):
        calls.append(trail.id)
        if scenario == 'unknown':
            raise OSError('lost acknowledgment')
        return {'stored': False, 'queued': True, 'id': trail.id}

    monkeypatch.setattr(client, 'push', push)
    if scenario == 'changed':
        (repo / 'settings.py').write_text('changed')
    if scenario == 'oversize':
        decision['content'] = 'x' * 4000
    if scenario == 'foreign':
        decision['evidence_refs'] = ['unissued']
    receipt = server.finish_terminal_writer(None if scenario == 'skip' else decision)
    assert receipt.get('reason') == expected
    assert bool(receipt.get('queued')) is (scenario == 'queued')
    assert not server.finish_terminal_writer(decision)['stored']
    assert not call(server, 'publish', **decision)['stored']
    assert len(calls) == int(scenario in ('unknown', 'queued'))


@pytest.mark.parametrize('question,pages,cap,expected', [
    ('Explain how this works.', ['settings.py'], 1, True),
    ('Recall the saved finding.', ['settings.py'], 1, False),
    ('Explain how this works.', ['settings.py', 'missing.py'], 2, False),
    ('Explain how this works.', ['settings.py', 'README.md'], 1, False),
])
def test_independent_readonly_trace_cue_requires_complete_pages(identity, question, pages, cap, expected):
    client, repo, _ = identity
    server = TaskMCP(Workflow(client, 'team', repo, read_only=True), question,
                     trace_reads=True, trace_answer_guidance=True)
    trace = call(server, 'trace_read', paths=pages, max_files=cap)
    assert ('answer_guidance' in trace) is expected
    assert 'research' in {tool.name for tool in asyncio.run(server.list_tools())}


@pytest.mark.parametrize('selection', ['subset', 'expired', 'replacements', 'altered'])
def test_inline_terminal_selectors_bind_only_selected_sources(identity, monkeypatch, selection):
    client, repo, _ = identity
    server = TaskMCP(Workflow(client, 'team', repo), 'Explain this behavior.')
    server._terminal_writer = server._inline_terminal_trace = True
    paths = ['settings.py', 'other.py']
    (repo / 'other.py').write_text('LIMIT = 5')
    first = call(server, 'read', batch=[{'path': path} for path in paths])
    chosen = [first['evidence_refs'][0]]
    assert chosen == ['batch:settings.py']
    if selection == 'altered':
        # Reproduce the observed extra prefix, including an otherwise valid selected ref.
        chosen = [first['results'][0]['evidence_ref'], 'e-' + first['results'][1]['evidence_ref']]
    if selection in ('expired', 'replacements'):
        next_page = call(server, 'read', path='other.py')
        assert next_page['prior_evidence_refs'] == {p['path']: p['evidence_ref'] for p in first['results']}
        if selection == 'replacements':
            chosen = [next_page['prior_evidence_refs']['settings.py'], next_page['evidence_ref']]
    writes = []

    def push(trail, **kwargs):
        writes.append([s.ref for s in trail.sources])
        return {'stored': True, 'id': trail.id}

    monkeypatch.setattr(client, 'push', push)
    decision = {'content': 'One scoped result.', 'applicability': 'Defaults', 'evidence_refs': chosen}
    result = server.finish_terminal_writer(decision)
    if selection in ('altered', 'expired'):
        assert result['reason'] == 'invalid_evidence_selection' and writes == []
    else:
        expected = paths if selection == 'replacements' else paths[:1]
        assert result['stored'] and len(writes) == 1
        assert sorted(writes[0]) == sorted(expected)
    assert not server.finish_terminal_writer(decision)['stored']


@pytest.mark.parametrize('question,outer', [
    ('For the same priority job setup, summarize the maximum backend submissions and intervening wait schedule.', True),
    ('For the same priority job setup, how many wire attempts occur using RetryingBackend when send raises?', False),
])
def test_empty_followup_read_scopes_only_the_requested_interface(identity, question, outer):
    client, repo, _ = identity
    server = TaskMCP(Workflow(client, 'team', repo, read_only=True), question)
    server._followup_source_ready = True
    first = call(server, 'read', batch=[{'path': 'settings.py'}])
    assert ('which dependency the caller receives' in first['count_guidance']) is outer
    assert 'count_guidance' not in call(server, 'read', path='settings.py')


def test_failed_inline_followup_read_returns_prior_refs(identity):
    from mcp.server.fastmcp.exceptions import ToolError

    client, repo, _ = identity
    server = TaskMCP(Workflow(client, 'team', repo), 'Explain the settings.')
    server._terminal_writer = server._inline_terminal_trace = True
    first = call(server, 'read', batch=[{'path': 'settings.py'}])
    with pytest.raises(ToolError) as exc:
        call(server, 'read', path='missing.py')
    assert 'prior_evidence_refs' in str(exc.value) and first['results'][0]['evidence_ref'] in str(exc.value)
    assert 'prior_evidence_refs' not in call(server, 'read', path='settings.py')


@pytest.mark.parametrize('extra_read', [False, True])
def test_explicit_cited_fallback_requires_expiration_of_inline_batch(identity, monkeypatch, extra_read):
    client, repo, _ = identity
    server = TaskMCP(Workflow(client, 'team', repo), 'Explain this behavior.')
    server._terminal_writer = server._inline_terminal_trace = True
    refs = call(server, 'read', batch=[{'path': 'settings.py'}])['evidence_refs']
    if extra_read:
        refs = [call(server, 'read', path='settings.py')['evidence_ref']]
    decision = {'content': 'A scoped result.', 'applicability': 'scope', 'evidence_refs': refs}
    monkeypatch.setattr(client, 'push', lambda trail, **kwargs: {'stored': True, 'id': trail.id})
    receipt = server.finish_terminal_writer(decision, after_read=True)
    assert receipt['stored'] is extra_read
    if not extra_read:
        assert receipt['reason'] == 'additional_read_required'
    assert not server.finish_terminal_writer(decision)['stored']


@pytest.mark.parametrize('case', ['first_line', 'cut_line', 'continuation', 'gap', 'expired', 'changed', 'foreign'])
def test_reserved_writer_checks_later_citations_against_issued_pages(identity, monkeypatch, case):
    from dataclasses import replace

    client, repo, _ = identity
    server = TaskMCP(Workflow(client, 'team', repo), 'Explain this behavior.')
    server._terminal_writer = server._inline_terminal_trace = True
    call(server, 'read', batch=[{'path': 'settings.py'}])
    assert server.reserve_terminal_publication()
    source = repo / 'later.py'
    source.write_text('first\n' + 'a' * 16000 + '\nlast', encoding='utf8')
    first = call(server, 'read', path='later.py')
    page = first
    start = end = 1
    if case in ('cut_line', 'gap'):
        end = 2
    if case == 'continuation':
        page = call(server, 'read', path='later.py', offset=first['next_offset'])
        start = end = 3
    ref = page['evidence_ref']
    if case == 'expired':
        server.evidence._observations[ref] = replace(server.evidence._observations[ref], expires=0)
    if case == 'changed':
        source.write_text('changed\n')
    if case == 'foreign':
        ref = 'unissued'
    decision = {'content': 'A scoped result.', 'applicability': 'scope', 'evidence_refs': [ref],
                'cited_ranges': [['later.py', start, end]]}
    if case == 'gap':
        decision['cited_ranges'][0] = ['settings.py', 1, 1]
    writes = []
    def push(trail, **kwargs):
        writes.append(trail.id)
        return {'stored': True, 'id': trail.id}

    monkeypatch.setattr(client, 'push', push)
    receipt = server.finish_terminal_writer(decision)
    success = case in ('first_line', 'continuation')
    assert receipt['stored'] is success and len(writes) == int(success)
    if not success:
        assert receipt['reason'] == ('evidence_rejected' if case == 'changed' else 'invalid_evidence_selection')
    assert not server.finish_terminal_writer(decision)['stored']


def test_citation_format_rejection_consumes_reserved_decision(identity, monkeypatch):
    client, repo, _ = identity
    server = TaskMCP(Workflow(client, 'team', repo), 'Explain this behavior.')
    server._terminal_writer = server._inline_terminal_trace = True
    call(server, 'read', batch=[{'path': 'settings.py'}])
    assert server.reserve_terminal_publication()
    monkeypatch.setattr(client, 'push', lambda *args, **kwargs: pytest.fail('Rejected citation was published'))
    decision = {'rejection': 'invalid_citation_format'}
    assert server.finish_terminal_writer(decision) == {'stored': False, 'reason': 'invalid_citation_format'}
    assert server.finish_terminal_writer(decision)['reason'] == 'publication_not_eligible'
