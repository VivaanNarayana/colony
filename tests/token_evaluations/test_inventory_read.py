"""Offline checks for complete-source preparation, receipts, and baseline parity."""

import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from colony import recall, task_inventory, task_mcp, task_source
from scripts.token_evaluation import (
    cli,
    initial_trace,
    inventory_read,
    native,
    protocol,
    report,
    tool_receipts,
)
from scripts.token_evaluation.research import Research


@pytest.mark.parametrize('enabled', [True, False, 'verified', 'parity', 'single', 'reader', 'cited', 'scoped', 'both'])
def test_matched_four_arm_preparation(tmp_path, monkeypatch, enabled):
    reader = enabled in ('reader', 'cited', 'scoped', 'both')
    current = enabled in ('parity', 'single') or reader
    catalog = Path(__file__).parent / 'fixtures/task-adapter-catalog.json'
    client = tmp_path / 'client.exe'
    client.write_bytes(b'local-only')
    output = tmp_path / 'protocol.json'
    args = cli.parser().parse_args([
        'template', '--catalog', str(catalog), '--client', str(client), '--model', 'frozen',
        '--adapter', 'task', '--main-adapter', 'task', '--target-python', 'candidate',
        '--target-repo', 'repo', '--revision', 'candidate', '--main-target-python', 'main-python',
        '--main-target-repo', 'repo', '--main-revision', 'main', '--track', 'natural', '--format', 'json',
        '--startup-file-list', '--initial-caller-trace', '--initial-lookup', '--initial-source-read',
        '--trace-answer-guidance', '--cited-answer-save', '--terminal-writer', 'inline',
        *(['--verified-evidence-guidance'] if current or enabled == 'verified' else []),
        *(['--match-current-main'] if current else []),
        *(['--single-final-response'] if enabled == 'single' else []),
        *(['--verified-reader-response'] if reader else []),
        *(['--cited-reader-schedule'] if enabled in ('cited', 'both') else []),
        *(['--scoped-lookup-returns'] if enabled in ('scoped', 'both') else []),
        '--initial-inventory-read' if enabled else '--match-main-preparation', '--output', str(output)])

    def target(python, repo, revision, *flags):
        modules = [task_source, task_mcp, recall]
        if enabled:
            modules.append(task_inventory)
        return {'python': str(tmp_path / python), 'revision': ('a' if revision == 'candidate' else 'b') * 40,
                'runtime_hashes': {'colony/' + Path(m.__file__).name: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
                                   for m in modules},
                'mcp_args': flags[0], 'setup_args': flags[1], 'server_args': flags[2]}

    monkeypatch.setattr(cli, '_target', target)
    monkeypatch.setattr(cli.subprocess, 'run', lambda *a, **k: SimpleNamespace(stdout='metadata-only'))
    assert cli.template(args)['native_sessions_started'] == 0
    frozen = json.loads(output.read_text())
    assert frozen['limits']['max_attempts'] == 56
    baseline = protocol.arm_protocol(frozen, 'main')
    assert initial_trace.inventory_enabled(baseline, 'main') is bool(enabled)
    assert initial_trace.inventory_enabled(frozen, 'memory_disabled') is bool(enabled)
    assert not initial_trace.inventory_enabled(frozen, 'no_colony')
    assert all(baseline['target'][flag] for flag in ('initial_source_read', 'initial_reader_trace', 'initial_lookup',
               'initial_caller_trace', 'trace_answer_guidance', 'compact_initial_lookup', 'prepared_read_guidance',
               'terminal_writer', 'cited_answer_save', 'startup_file_list'))
    assert baseline['target'].get('verified_evidence_guidance', False) is (current or enabled == 'verified')
    assert frozen['target'].get('verified_evidence_guidance', False) is (current or enabled == 'verified')
    assert frozen['target'].get('single_final_response', False) is (enabled == 'single')
    assert baseline['target'].get('single_final_response', False) is (enabled == 'single')
    assert frozen['target'].get('verified_reader_response', False) is reader
    assert frozen['target'].get('cited_reader_schedule', False) is (enabled in ('cited', 'both'))
    assert frozen['target'].get('scoped_lookup_returns', False) is (enabled in ('scoped', 'both'))
    for option in ('scoped_lookup_returns', 'cited_reader_schedule', 'verified_reader_response'):
        assert baseline['target'].get(option) == frozen['target'].get(option)
    if current:
        assert frozen['match_current_main'] is True
        equal = copy.deepcopy(frozen)
        equal['target'].pop('single_final_response', None)
        equal['target'].pop('verified_reader_response', None)
        equal['target'].pop('cited_reader_schedule', None)
        equal['target'].pop('scoped_lookup_returns', None)
        equal['main_target'] = copy.deepcopy(equal['target'])
        protocol.validate_manifest(equal)
        with pytest.raises(ValueError, match='require verified reader'):
            protocol.validate_manifest(dict(equal, target=dict(equal['target'], cited_reader_schedule=True)))
        with pytest.raises(ValueError, match='require verified reader'):
            protocol.validate_manifest(dict(equal, target=dict(equal['target'], scoped_lookup_returns=True)))
        for key in ('verified_evidence_guidance', 'initial_inventory_read', 'initial_reader_trace'):
            changed = copy.deepcopy(frozen)
            del changed['main_target'][key]
            with pytest.raises(ValueError):
                protocol.validate_manifest(changed)
        for target, option in [('main_target', {'single_final_response': True}),
                               ('main_target', {'verified_reader_response': True}),
                               ('main_target', {'cited_reader_schedule': True}),
                               ('main_target', {'scoped_lookup_returns': True}),
                               ('target', {'scoped_lookup_returns': False}),
                               ('target', {'cited_reader_schedule': False}),
                               ('target', {'verified_reader_response': False}),
                               ('target', {'verified_reader_response': True, 'single_final_response': True}),
                               ('target', {'single_final_response': False}),
                               ('target', {'terminal_writer': 'tool'}),
                               ('target', {'legacy_terminal_prompt': True}),
                               ('output', {'answer_policy': 'all_agent_messages'})]:
            changed = copy.deepcopy(frozen)
            if target == 'main_target' and option.items() <= changed[target].items():
                changed[target].pop(next(iter(option)))
            else:
                changed[target].update(option)
            with pytest.raises(ValueError):
                protocol.validate_manifest(changed)
        changed = copy.deepcopy(frozen)
        del changed['main_target']['runtime_hashes']['colony/task_inventory.py']
        with pytest.raises(ValueError, match='pinned main'):
            protocol.validate_manifest(changed)
        for key in (('main_target',) if enabled == 'parity' else ('match_current_main', 'main_target')):
            changed = copy.deepcopy(frozen)
            del changed[key]
            with pytest.raises(ValueError):
                protocol.validate_manifest(changed)
    if enabled == 'verified':
        with pytest.raises(ValueError, match='matched current main'):
            protocol.validate_manifest(dict(frozen, target=dict(frozen['target'], verified_reader_response=True)))
        with pytest.raises(ValueError, match='matched current main'):
            protocol.validate_manifest(dict(frozen, target=dict(frozen['target'], single_final_response=True)))
        for bad in ('main', 'disabled', 'missing'):
            changed = copy.deepcopy(frozen)
            if bad == 'main':
                del changed['main_target']['verified_evidence_guidance']
            elif bad == 'disabled':
                changed['target']['verified_evidence_guidance'] = False
            else:
                del changed['target']['initial_inventory_read']
            with pytest.raises(ValueError):
                protocol.validate_manifest(changed)
    routes = []
    for workload in frozen['workloads']:
        for task in workload['tasks']:
            files = next(s['files'] for s in workload['snapshots'] if s['id'] == task['snapshot'])
            if inventory_read.eligible(task, files, 6):
                routes.append((workload['id'], task['id']))
            assert not initial_trace.enabled(frozen, task, 'no_colony')
            assert initial_trace.enabled(frozen, task, 'colony') == initial_trace.enabled(baseline, task, 'main')
            assert native._first_prompt(frozen, task, '', None) == native._first_prompt(baseline, task, '', None)
    assert routes == [('gateway', 'miss'), ('worker', 'miss')]
    if enabled:
        changed = copy.deepcopy(frozen)
        del changed['main_target']['prepared_read_guidance']
        with pytest.raises(ValueError, match='matching main'):
            protocol.validate_manifest(changed)
        changed = copy.deepcopy(frozen)
        changed['main_target']['runtime_hashes']['colony/task_source.py'] = '1' * 64
        with pytest.raises(ValueError, match='pinned main'):
            protocol.validate_manifest(changed)
        changed = copy.deepcopy(frozen)
        changed['target']['runtime_hashes'].pop('colony/task_inventory.py')
        with pytest.raises(ValueError, match='pinned candidate'):
            protocol.validate_manifest(changed)
        for flag in ('initial_source_read', 'initial_lookup', 'prepared_read_guidance', 'startup_file_list'):
            changed = copy.deepcopy(frozen)
            del changed['target'][flag]
            with pytest.raises(ValueError):
                protocol.validate_manifest(changed)


@pytest.fixture
def bundle(tmp_path):
    task = {'phase': 'reuse', 'question': 'Is the altitude recorded in this repository?'}
    raw = {'a.txt': 'Unrelated.', 'z.txt': 'Height above sea level\n600 metres'}
    files = {}
    pages = []
    for path, text in raw.items():
        (tmp_path / path).write_bytes(text.encode())
        files[path] = hashlib.sha256(text.encode()).hexdigest()
        pages.append(dict(path=path, start_line=1, end_line=len(text.splitlines()), content=text))
    record = dict(kind='inventory_read', version=1, task_id='test', paths=list(files),
                  question_sha256=hashlib.sha256(task['question'].encode()).hexdigest(),
                  snapshot_sha256=protocol.digest(files), outcome='delivered', references=['a' * 24, 'b' * 24],
                  listing=dict(admitted=1, succeeded=1, denied=0, remaining=3),
                  batch=dict(admitted=2, succeeded=2, denied=0, remaining=1),
                  suffix=task_inventory.frame(pages, 1))
    inventory_read.verify(record, tmp_path, files, task, 4)
    return record, files, task


def test_current_main_and_candidate_replay_same_inventory(bundle):
    record, _, task = bundle
    target = dict(initial_inventory_read=True, initial_lookup=True, initial_source_read=True,
                  prepared_read_guidance=True, verified_evidence_guidance=True)
    spec = dict(target=dict(target, single_final_response=True), main_target=target, match_current_main=True)
    for arm in ('colony', 'main'):
        selected = protocol.arm_protocol(spec, arm)
        initial_trace.verify_reader_route(record, selected, task, arm, 'test')
    with pytest.raises(ValueError, match='Unexpected initial inventory'):
        initial_trace.verify_reader_route(record, spec, task, 'no_colony', 'test')


@pytest.mark.parametrize('case', ['order', 'omitted', 'text', 'scope', 'balance', 'reference', 'duplicate',
                                  'denied', 'boolean', 'question', 'extra', 'withheld', 'frame', 'metadata'])
def test_no_forged_coverage(bundle, tmp_path, case):
    record, files, task = bundle
    packet = json.loads(record['suffix'].removeprefix(inventory_read.FRAME))
    pages = packet['files']
    if case == 'order':
        pages.reverse()
    elif case == 'omitted':
        pages.pop()
    elif case == 'text':
        pages[1]['content'] = 'unknown'
    elif case == 'scope':
        record['snapshot_sha256'] = '1' * 64
    elif case == 'balance':
        packet['research_budget']['remaining'] = 2
    elif case == 'reference':
        record['references'].pop()
    elif case == 'duplicate':
        record['references'][1] = record['references'][0]
    elif case == 'denied':
        record['batch']['denied'] = 1
    elif case == 'boolean':
        record['listing']['admitted'] = True
    elif case == 'question':
        task['question'] = 'Does the repository contain rivers?'
    elif case == 'extra':
        (tmp_path / 'other.txt').write_text('outside the file list')
    elif case == 'withheld':
        record['outcome'] = 'declined'
    elif case == 'metadata':
        pages[0]['complete_file'] = True
    record['suffix'] = inventory_read.FRAME + json.dumps(packet, separators=(',', ':')) + '\n'
    if case == 'frame':
        record['suffix'] += '\n'
    with pytest.raises(ValueError):
        inventory_read.verify(record, tmp_path, files, task, 4)


@pytest.mark.parametrize('listing_only', [False, True])
def test_withheld_charges_without_evidence(bundle, tmp_path, listing_only):
    record, files, task = bundle
    record.update(outcome='unavailable', references=[], suffix='')
    if listing_only:
        record['listing']['succeeded'] = 0
        record['batch'] = None
    else:
        record['batch']['succeeded'] = 0
    inventory_read.verify(record, tmp_path, files, task, 4)
    events = initial_trace.events(record)
    assert report.source_read_counts(events, tmp_path, files, task)['new_read_lines'] == 0
    projection = tool_receipts.collect([*events, {'type': 'item.completed', 'item': {'type': 'agent_message'}}], files)
    tool_receipts.validate(projection['tool_receipts'], projection['tool_receipt_limits'], files)
    assert len(projection['tool_receipts']) == (1 if listing_only else 3)
    log = tmp_path / 'model.jsonl'
    log.write_bytes(b'')
    counts = report.activity(log, 'task', host_trace=record,
                             startup_observation=dict(charged_units=0, transport_forwarded=0, status='ineligible'),
                             maximum=4)
    assert counts['research_admitted'] == (1 if listing_only else 3)
    assert counts['research_failed'] == (1 if listing_only else 2)
    assert not counts['host_inventory_delivered'] and not counts['host_inventory_input_bytes']


def test_snapshot_metadata_needs_the_entire_isolated_fixture(tmp_path):
    source = tmp_path / 'export/project/v1'
    source.mkdir(parents=True)
    raw = '測定\n"hello"'.encode()
    (source / 'doc.txt').write_bytes(raw)
    files = {'doc.txt': hashlib.sha256(raw).hexdigest()}
    snapshot = dict(id='v1', files=files)
    run = {'arms': {'colony': {'workspace': str(tmp_path / 'export')}}}
    workload = dict(id='project', snapshots=[snapshot])
    sizes = {}
    native._copy_snapshot(run, 'colony', workload, snapshot, tmp_path / 'active', inventory_sizes=sizes)
    assert sizes == {'doc.txt': (len(raw), len(json.dumps(raw.decode(), ensure_ascii=False).encode()))}
    (source / '.unlisted').write_bytes(raw)
    assert not Research.complete_scope(source, files)
    sizes = {}
    native._copy_snapshot(run, 'colony', workload, snapshot, tmp_path / 'active', inventory_sizes=sizes)
    assert not sizes


@pytest.mark.parametrize('sources, missing', [([], True), (['  '], True), (None, True), (['z.txt:1-2'], False)])
def test_snapshot_requires_sources_without_supplying_a_verdict(bundle, sources, missing):
    from scripts.token_evaluation.answer_diagnostics import check
    record, _, task = bundle
    prompt = inventory_read.instructions(record, 4, verified=True)
    assert 'For absence, cite all file ranges' in prompt and 'No confirmation reads' in prompt
    assert '600 metres' not in prompt and '600 metres' in record['suffix']
    raw = json.dumps({'facts': ['Height is 600 metres.'], 'sources': sources})
    assert check(raw, task, record) == {'inventory_sources_missing': missing}
    withheld = dict(record, outcome='unavailable', suffix='')
    assert inventory_read.instructions(withheld, 4, verified=True) == inventory_read.instructions(withheld, 4)
    assert check(raw, task, withheld) == {}
