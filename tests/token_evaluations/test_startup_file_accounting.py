"""Prospective startup receipts and real local MCP transports, without workers."""
import asyncio
import copy
import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_integration import running_team as running_team
from test_protocol import manifest
from test_task_adapter import bench_team as bench_team

from scripts.token_evaluation import native, report, startup, task_preflight
from scripts.token_evaluation.protocol import validate_manifest
from scripts.token_evaluation.receipt import _settings


def startup_record(root, *, charge=True, hint=True, forwarded=True):
    files = ['a.py', 'nested/b.py']
    instructions = (f'read(batch): {startup.scope_json(files)} End files. 5 left. Cite reads.'
                    if hint else 'Read current evidence.')
    paths = startup.paths(root, 'candidate')
    paths['adapter'].parent.mkdir(exist_ok=True)
    journal = startup.StartupJournal(paths['adapter'], files)
    if charge:
        journal.charge({'session_id': 'a' * 32, 'scope_digest': startup.sha256(startup.scope_json(files)),
                        'charged_units': 1, 'remaining_units': 5})
    journal.initialize(instructions)
    if forwarded:
        paths['wire'].write_text(json.dumps({'attempt_id': 'candidate',
            'instructions_sha256': startup.sha256(instructions)}), encoding='utf-8')
    return files, paths


@pytest.mark.parametrize('charge,hint,forwarded,status', [
    (True, True, True, 'forwarded'),
    (True, False, True, 'charged_withheld'),
    (True, True, False, 'charged_delivery_unknown'),
    (False, False, True, 'ineligible'),
])
def test_startup_charges_an_attempt_without_fabricating_worker_activity(
        tmp_path, charge, hint, forwarded, status):
    files, paths = startup_record(tmp_path, charge=charge, hint=hint, forwarded=forwarded)
    result = startup.inspect(tmp_path, 'candidate', startup.hashes(paths), files, 6,
                             configured=True, completed=forwarded)
    assert result['status'] == status
    assert result['transport_forwarded'] == (hint and forwarded)
    assert result['charged_units'] == int(charge)
    events = tmp_path / 'empty.events.jsonl'
    events.write_text('', encoding='utf-8')
    activity = report.activity(events, 'task', startup_observation=result, maximum=6)
    assert activity['research_calls'] == activity['research_admitted'] == int(charge)
    assert activity['research_failed'] == int(charge and not (hint and forwarded))
    for field in ('physical_mcp_calls', 'research_tool_calls', 'research_receipt_calls',
                  'task_read_attempts', 'task_reference_results'):
        assert activity[field] == 0


@pytest.mark.parametrize('problem', ['missing_adapter', 'missing_wire', 'missing_charge', 'wrong_scope',
                                    'wrong_wire', 'duplicated_charge', 'wrong_attempt', 'wrong_wire_attempt',
                                    'disabled_sidecar'])
def test_complete_worker_rejects_missing_duplicate_and_unmatched_startup_records(tmp_path, problem):
    files, paths = startup_record(tmp_path)
    if problem.startswith('missing_') and problem.removeprefix('missing_') in paths:
        paths[problem.removeprefix('missing_')].unlink()
    elif problem == 'wrong_scope':
        files.reverse()
    elif problem in {'wrong_wire', 'wrong_wire_attempt'}:
        wire = json.loads(paths['wire'].read_text(encoding='utf-8'))
        wire.update({'instructions_sha256': 'b' * 64} if problem == 'wrong_wire' else {'attempt_id': 'main'})
        paths['wire'].write_text(json.dumps(wire), encoding='utf-8')
    elif problem in {'duplicated_charge', 'wrong_attempt', 'missing_charge'}:
        raw = paths['adapter'].read_text(encoding='utf-8')
        charge, decision = raw.splitlines()
        paths['adapter'].write_text({
            'duplicated_charge': f'{charge}\n{raw}', 'wrong_attempt': raw.replace('candidate', 'main'),
            'missing_charge': decision,
        }[problem], encoding='utf-8')
    with pytest.raises(ValueError, match='Startup file accounting:'):
        startup.inspect(tmp_path, 'candidate', startup.hashes(paths), files, 6,
                        configured=problem != 'disabled_sidecar', completed=True)


def test_tool_receipt_must_reconcile_against_startup_charge(tmp_path):
    events = tmp_path / 'one.events.jsonl'
    item = {'type': 'mcp_tool_call', 'id': '1', 'server': 'colony', 'tool': 'fixture_files',
            'arguments': {}, 'status': 'completed'}
    budget = {'admitted': 1, 'denied': 0, 'succeeded': 1, 'remaining': 4}
    observation = {'status': 'forwarded', 'charged_units': 1, 'transport_forwarded': True}

    def measure():
        item['result'] = {'content': [{'type': 'text', 'text': json.dumps({'research_budget': budget})}]}
        events.write_text(json.dumps({'type': 'item.completed', 'item': item}), encoding='utf-8')
        return report.activity(events, 'task', startup_observation=observation, maximum=6)

    assert measure()['research_calls'] == 2
    assert measure()['research_tool_calls'] == 1
    budget['remaining'] = 5
    with pytest.raises(ValueError, match='disagree with the startup charge'):
        measure()


def test_four_arm_startup_options_must_match(tmp_path):
    spec = manifest(tmp_path)
    spec['track'] = 'natural'
    for workload in spec['workloads']:
        for task in workload['tasks']:
            task['expected_use'] = 'optional'
    spec['target']['adapter'] = 'task'
    spec['main_target'] = copy.deepcopy(spec['target'])
    spec['target']['startup_file_list'] = True
    spec['limits']['max_attempts'] = sum(len(w['tasks']) for w in spec['workloads']) * 4
    with pytest.raises(ValueError, match='matching main'):
        validate_manifest(spec)
    spec['main_target']['startup_file_list'] = True
    validate_manifest(spec)
    del spec['target']['startup_file_list']
    with pytest.raises(ValueError, match='matching main'):
        validate_manifest(spec)
    spec['main_target']['adapter'] = 'ordinary'
    with pytest.raises(ValueError, match='selected task adapter'):
        validate_manifest(spec)


def test_preflight_allows_writer_catalog_without_charging_oversized_list(bench_team, tmp_path):
    homes, repo = bench_team
    names = [f"implementation{i}.py" for i in range(8)]
    for name in names:
        (repo / name).write_text("VALUE = 1\n", encoding="utf-8")
    spec = manifest(tmp_path)
    spec["research"]["max_calls"] = 6
    spec["target"].update(adapter="task", python=sys.executable, startup_file_list=True)
    spec["workloads"][0].update(id=repo.name, snapshots=[{"files": dict.fromkeys(names)}])
    team = {"homes": {role: str(home) for role, home in homes.items()}}
    result = asyncio.run(task_preflight.check(team, spec, repo, dict(os.environ)))
    assert result["ok"]
    roles = result["roles"]
    assert all(r["startup_charged_units"] == 0 for r in roles.values())
    assert "publish" in roles["learn_research"]["tools_after_read"]
    assert "publish" not in roles["reuse_research"]["tools_after_read"]


@pytest.mark.parametrize('main_enabled', [False, True])
def test_real_launch_recipe_charges_selected_arms(bench_team, tmp_path, main_enabled):
    homes, repo = bench_team
    names = ['README.txt', 'client.py', 'handler.py', 'settings.py', 'transport.py']
    for name in names:
        (repo / name).write_text('VALUE = 1\n', encoding='utf-8')
    spec = manifest(tmp_path)
    spec['research']['max_calls'] = 6
    spec['target'].update(adapter='task', python=sys.executable)
    spec['main_target'] = copy.deepcopy(spec['target'])
    if main_enabled:
        spec['target']['startup_file_list'] = True
        spec['main_target']['startup_file_list'] = True
    task = {'phase': 'learn', 'question': 'Explain the source behavior.'}
    (tmp_path / 'control').mkdir()

    async def check(arm):
        args = native._client_args(spec, repo, {'homes': {r: str(home) for r, home in homes.items()}},
                                   task, tmp_path, arm, {'CODEX_HOME': 'private'}, names,
                                   client_workspace=tmp_path / 'sessions' / arm)
        settings = _settings(args)
        mcp = 'mcp_servers.repository.' if arm == 'no_colony' else 'mcp_servers.colony.'
        configured = arm != 'no_colony' and main_enabled
        assert ('--memory-disabled' in settings[mcp + 'args']) == (arm == 'memory_disabled')
        assert ('--startup-output' in settings[mcp + 'args']) == configured
        assert ('--startup-journal' in settings[mcp + 'args']) == configured
        params = StdioServerParameters(command=settings[mcp + 'command'], args=settings[mcp + 'args'],
                                       env=dict(os.environ))
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            initial = await session.initialize()
            if configured:
                assert initial.instructions.startswith(f'Task paths: {startup.scope_json(names)} End files. 5 left.')
            else:
                assert 'End files.' not in (initial.instructions or '')
                listed = await session.call_tool('fixture_files', {})
                assert listed.content[0].text.splitlines() == names
            if arm == 'no_colony':
                results = [await session.call_tool('fixture_read', {'path': name}) for name in names]
                budget = json.loads(results[-1].content[-1].text)['research_budget']
                assert all('content' in json.loads(result.content[0].text) for result in results)
            else:
                result = await session.call_tool('read', {'batch': [{'path': name} for name in names]})
                budget = json.loads(result.content[-1].text)['research_budget']
                assert all(entry['evidence_ref'] for entry in json.loads(result.content[0].text)['results'])
            assert budget['remaining'] == 0
            rejected = await session.call_tool('fixture_files', {})
            assert rejected.isError
        hashes = startup.hashes(startup.paths(tmp_path, arm)) if configured else None
        assert startup.inspect(tmp_path, arm, hashes, names, 6, configured=configured,
                               completed=True)['charged_units'] == int(configured)

    async def compare():
        for arm in ('colony', 'memory_disabled', 'main', 'no_colony'):
            await check(arm)
        spec['workloads'][0]['id'] = repo.name
        spec['workloads'][0]['snapshots'][0]['files'] = dict.fromkeys(names)
        team = {'homes': {role: str(home) for role, home in homes.items()}}
        result = await task_preflight.check(team, spec, repo, dict(os.environ))
        for route, charged in [('learn_research', 1), ('learn_direct', 0), ('reuse_research', 1)]:
            assert result['roles'][route].get('startup_charged_units', 0) == charged * int(main_enabled)

    asyncio.run(asyncio.wait_for(compare(), timeout=90))


@pytest.mark.parametrize("problem", ["stale", "scope", "missing", "receipt", "journal", "wire", "interrupted"])
def test_prepared_reader_balance_is_bound_to_the_trace_and_wire(tmp_path, problem):
    files = ["handler.py", "settings.py"]
    paths = startup.paths(tmp_path, 'reader')
    paths['adapter'].parent.mkdir()
    journal = startup.StartupJournal(paths['adapter'], files)
    scope = startup.scope_json(files)
    journal.charge({'session_id': 'a' * 32, 'scope_digest': startup.sha256(scope),
                    'charged_units': 1, 'remaining_units': 5})
    message = f'Task paths: {scope} End files. 3 left. Trace has gaps. Check missing evidence.'
    if problem in ('stale', 'scope'):
        bad = message.replace('3 left', '5 left') if problem == 'stale' else message.replace('handler', 'other')
        with pytest.raises(ValueError, match='scope and remaining budget'):
            journal.initialize(bad, reader_remaining=3)
        return
    journal.initialize(message, reader_remaining=3)
    budget = dict(admitted=2, denied=0, succeeded=1, remaining=3)

    def inspect(completed=True):
        return startup.inspect(tmp_path, 'reader', startup.hashes(paths), files, 6,
                               configured=True, completed=completed, reader_budget=budget)

    if problem == 'interrupted':
        assert inspect(False)['status'] == 'charged_delivery_unknown'
        assert 'reader_remaining' not in inspect(False)
    else:
        if problem == 'missing':
            budget = None
        elif problem == 'receipt':
            budget['admitted'] = 1
        elif problem == 'journal':
            charge, init = paths['adapter'].read_text().splitlines()
            paths['adapter'].write_text(charge + '\n' + json.dumps({**json.loads(init), 'reader_remaining': 4}))
        elif problem == 'wire':
            # Even matching adapter and wire digests cannot certify a stale instruction.
            charge, init = paths['adapter'].read_text().splitlines()
            message = message.replace('3 left', '5 left')
            paths['adapter'].write_text(charge + '\n' + json.dumps({
                **json.loads(init), 'instructions_sha256': startup.sha256(message)}))
        paths['wire'].write_text(json.dumps({'attempt_id': 'reader', 'instructions_sha256': startup.sha256(message)}))
    with pytest.raises(ValueError, match="Startup file accounting"):
        inspect()


def test_forwarded_reader_labels_must_match_verified_coverage(tmp_path):
    files = ['handler.py', 'policy.py']
    paths = startup.paths(tmp_path, 'reader')
    paths['adapter'].parent.mkdir()
    scope = startup.scope_json(files)
    journal = startup.StartupJournal(paths['adapter'], files)
    journal.charge({'session_id': 'a' * 32, 'scope_digest': startup.sha256(scope),
                    'charged_units': 1, 'remaining_units': 5})
    message = startup._reader_instructions(scope, 4, ['handler.py'])
    journal.initialize(message, reader_remaining=4, completed_paths=['handler.py'])
    paths['wire'].write_text(json.dumps({'attempt_id': 'reader', 'instructions_sha256': startup.sha256(message)}))

    def inspect(completed):
        budget = dict(admitted=1, denied=0, succeeded=1, remaining=4, completed_paths=completed)
        return startup.inspect(tmp_path, 'reader', startup.hashes(paths), files, 6,
                               configured=True, completed=True, reader_budget=budget)

    assert inspect(['handler.py'])['reader_remaining'] == 4
    for paths_read in ([], ['policy.py'], files, ['outside.py']):
        with pytest.raises(ValueError, match='Startup file accounting'):
            inspect(paths_read)


def test_writer_rejects_stale_balance_even_with_matching_wire_and_journal_hashes(tmp_path):
    files = ['caller.py', 'config.py', 'loop.py']
    paths = startup.paths(tmp_path, 'writer')
    paths['adapter'].parent.mkdir()
    scope = startup.scope_json(files)
    journal = startup.StartupJournal(paths['adapter'], files)
    journal.charge({'session_id': 'b' * 32, 'scope_digest': startup.sha256(scope),
                    'charged_units': 1, 'remaining_units': 5})
    stale = startup._writer_instructions(scope, 5)
    with pytest.raises(ValueError, match='writer startup balance'):
        journal.initialize(stale, writer_remaining=2)
    journal.initialize(startup._writer_instructions(scope, 2), writer_remaining=2)
    charge, init = paths['adapter'].read_text().splitlines()
    forged = {**json.loads(init), 'instructions_sha256': startup.sha256(stale)}
    paths['adapter'].write_text(charge + '\n' + json.dumps(forged))
    paths['wire'].write_text(json.dumps({'attempt_id': 'writer', 'instructions_sha256': startup.sha256(stale)}))
    with pytest.raises(ValueError, match='writer balance'):
        startup.inspect(tmp_path, 'writer', startup.hashes(paths), files, 6, configured=True,
                        completed=True, writer_budget=dict(admitted=3, remaining=2, denied=0, succeeded=3))


def test_writer_probe_is_bound_to_private_startup_record(tmp_path):
    paths = startup.paths(tmp_path, 'writer')
    paths['adapter'].parent.mkdir()
    journal = startup.StartupJournal(paths['adapter'], ['a.py'])
    probe = dict(version=1, route='ordinary', attempts=['transient', 'present'], elapsed_ms=1042)
    journal.initialize('Read current evidence.', writer_probe=probe)
    observation = startup.inspect(tmp_path, 'writer', startup.hashes(paths), ['a.py'], 6,
                                  configured=True, completed=False)
    assert observation['writer_probe'] == probe
    assert not observation['charged_units']
    for changed in [dict(route='terminal'), dict(attempts=['unauthorized', 'empty']),
                    dict(attempts=['transient'] * 3), dict(elapsed_ms=-1), dict(error='private')]:
        record = json.loads(paths['adapter'].read_bytes())
        record['writer_probe'] = {**probe, **changed}
        paths['adapter'].write_text(json.dumps(record) + '\n', encoding='utf8')
        with pytest.raises(ValueError, match='writer probe'):
            startup.inspect(tmp_path, 'writer', startup.hashes(paths), ['a.py'], 6, configured=True, completed=False)
