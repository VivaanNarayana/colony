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
