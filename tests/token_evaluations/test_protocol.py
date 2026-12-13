import copy
import json
import re
from pathlib import Path

import pytest

from scripts.token_evaluation.output import OUTPUT_CONTRACT
from scripts.token_evaluation.protocol import (
    ATTEMPT_ID_PATTERN,
    CONTRACT,
    attempt_id,
    collector_hashes,
    planned_attempt_ids,
    validate_authorization,
    validate_manifest,
)
from scripts.token_evaluation.quality import review_policy
from scripts.token_evaluation.rubrics import split_workload_rubrics


def manifest(tmp_path):
    workloads = json.loads((Path(__file__).parent / 'fixtures/catalog.json').read_text())['workloads'][:1]
    workloads[0]['source_root'] = str(tmp_path)
    split_workload_rubrics(workloads)
    return {'contract': CONTRACT, 'quality_review': review_policy(), 'track': 'controlled', 'target': {'adapter': 'ordinary', 'revision': 'a' * 40, 'python': str(tmp_path / 'python.exe'), 'runtime_hashes': {'colony/a.py': 'b' * 64}},
            'client': {'executable': str(tmp_path / 'codex.exe'), 'sha256': 'c' * 64, 'model': 'frozen', 'version': 'frozen', 'effort': 'low'},
            'limits': {'max_attempts': 128, 'session_seconds': 10, 'wall_seconds': 60, 'gross_token_stop': 100, 'disk_bytes': 10000, 'min_free_bytes': 1, 'retries': 0},
            'collector': {'files': collector_hashes()},
            'research': {'max_calls': 2}, 'output': {'contract': OUTPUT_CONTRACT, 'answer_policy': 'last_agent_message', 'format': 'json'}, 'workloads': workloads}


def test_prepared_prompt_uses_pinned_host_implementation(tmp_path):
    import hashlib

    from colony import recall, task_mcp, task_source
    from scripts.token_evaluation.protocol import verify_active_collector

    spec = manifest(tmp_path)
    spec['target']['prepared_read_guidance'] = True
    with pytest.raises(ValueError, match='pinned candidate'):
        verify_active_collector(spec)
    spec['target']['runtime_hashes']['colony/task_source.py'] = hashlib.sha256(
        Path(task_source.__file__).read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='pinned candidate'):
        verify_active_collector(spec)
    spec['target']['runtime_hashes']['colony/recall.py'] = hashlib.sha256(
        Path(recall.__file__).read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='pinned candidate'):
        verify_active_collector(spec)
    spec['target']['runtime_hashes']['colony/task_mcp.py'] = hashlib.sha256(
        Path(task_mcp.__file__).read_bytes()).hexdigest()
    verify_active_collector(spec)
    with pytest.raises(ValueError, match='requires source or reader'):
        validate_manifest(spec)


def test_valid_and_source_start(tmp_path):
    value = manifest(tmp_path)
    assert validate_manifest(value) is value
    value['workloads'][0]['tasks'][0]['snapshot'] = 'v2'
    with pytest.raises(ValueError, match='initial source'):
        validate_manifest(value)


@pytest.mark.parametrize('mcp,setup', [(['--context-budget', '100'], []), (['--context-budget', '100'], ['--context-budget', '200']), (['--context-budget', '100', '--context-budget', '100'], ['--context-budget', '100'])])
def test_context_contract(tmp_path, mcp, setup):
    value = manifest(tmp_path)
    value['target'].update(mcp_args=mcp, setup_args=setup)
    with pytest.raises(ValueError):
        validate_manifest(value)


@pytest.mark.parametrize('key,value', [('retries', 1), ('max_attempts', True), ('session_seconds', 301), ('wall_seconds', 7201), ('gross_token_stop', 0)])
def test_bounded_limits(tmp_path, key, value):
    spec = manifest(tmp_path)
    spec['limits'][key] = value
    with pytest.raises(ValueError):
        validate_manifest(spec)


def test_authorization_exact_binding(tmp_path):
    spec = manifest(tmp_path)
    run = {'protocol': spec, 'protocol_sha256': 'frozen'}
    auth = {'protocol_sha256': 'frozen', 'revision': spec['target']['revision'], 'model': 'frozen', 'limits': copy.deepcopy(spec['limits']), 'owner_intent': 'bounded execution'}
    assert validate_authorization(auth, run) is auth
    for key in ('protocol_sha256', 'revision', 'model', 'limits', 'owner_intent'):
        changed = copy.deepcopy(auth)
        changed[key] = None
        with pytest.raises(ValueError):
            validate_authorization(changed, run)


@pytest.mark.parametrize('corruption', ['missing_parent', 'wrong_lookup', 'future_parent', 'wrong_source', 'invalid_span'])
def test_mechanism_contract_cannot_be_relabelled_to_force_pass(tmp_path, corruption):
    value = manifest(tmp_path)
    task = next(t for t in value['workloads'][0]['tasks'] if t['id'] == 'insufficient')
    if corruption == 'missing_parent':
        task.pop('memory_from')
    elif corruption == 'wrong_lookup':
        task['memory_query'] = 'another question'
    elif corruption == 'future_parent':
        task['memory_from'] = 'direct_read'
    elif corruption == 'wrong_source':
        value['workloads'][0]['tasks'][1]['publication_sources'] = ['transport.py']
    else:
        task['oracle']['citations'][0]['start'] = True
    with pytest.raises(ValueError):
        validate_manifest(value)


def test_accepted_schedule_has_distinct_bounded_attempt_identities(tmp_path):
    value = manifest(tmp_path)
    original = value['workloads'][0]
    original['id'] = 'gateway-alpha'
    original['tasks'] = [original['tasks'][0], next(t for t in original['tasks'] if t['id'] == 'useful_hit')]
    original['tasks'][0]['id'] = 'learn'
    original['tasks'][1].update(id='reuse', memory_from='learn')
    second = copy.deepcopy(original)
    second['id'] = 'gateway'
    second['tasks'][0]['id'] = 'alpha-learn'
    second['tasks'][1].update(id='alpha-reuse', memory_from='alpha-learn')
    value['workloads'].append(second)
    validate_manifest(value)
    plan = planned_attempt_ids(value)
    assert len(plan) == len(set(plan.values())) == 8
    assert plan[('gateway-alpha', 'learn', 'colony')] != plan[('gateway', 'alpha-learn', 'colony')]
    assert all(re.fullmatch(ATTEMPT_ID_PATTERN, identity) for identity in plan.values())
    assert plan == planned_attempt_ids(value)


def test_maximum_display_names_produce_reportable_ids(tmp_path):
    value = manifest(tmp_path)
    workload = value['workloads'][0]
    workload['id'] = 'w' * 64
    cold = workload['tasks'][0]
    reuse = next(t for t in workload['tasks'] if t['id'] == 'useful_hit')
    workload['tasks'] = [cold, reuse]
    cold['id'] = 'a' * 64
    reuse.update(id='b' * 64, memory_from=cold['id'])
    validate_manifest(value)
    identities = planned_attempt_ids(value).values()
    assert len(set(identities)) == 4
    assert all(len(identity) <= 128 and re.fullmatch(ATTEMPT_ID_PATTERN, identity) for identity in identities)
    assert attempt_id(workload['id'], cold['id'], 'colony') != attempt_id(workload['id'], cold['id'], 'no_colony')


def test_colliding_generated_ids_are_rejected_during_validation(tmp_path, monkeypatch):
    from scripts.token_evaluation import protocol
    monkeypatch.setattr(protocol, 'attempt_id', lambda *args: 'same-identifier')
    with pytest.raises(ValueError, match='Duplicate generated attempt identity'):
        validate_manifest(manifest(tmp_path))


@pytest.mark.parametrize('change', ['legacy', 'previous', 'research_v3', 'missing_version', 'mismatched_version',
                                  'missing_format', 'missing_collector', 'partial_collector'])
def test_prospective_contract_is_required_before_prepare(tmp_path, change):
    value = manifest(tmp_path)
    if change == 'legacy':
        value['contract'] = 'colony.token-evaluation/1'
    elif change == 'previous':
        value['contract'] = 'colony.token-evaluation/2'
    elif change == 'research_v3':
        value['contract'] = 'colony.token-evaluation/3'
    elif change == 'missing_version':
        value['output'].pop('contract')
    elif change == 'mismatched_version':
        value['output']['contract'] = 'other'
    elif change == 'missing_format':
        value['output'].pop('format')
    elif change == 'missing_collector':
        value.pop('collector')
    else:
        value['collector']['files'].pop(next(iter(value['collector']['files'])))
    with pytest.raises(ValueError):
        validate_manifest(value)


@pytest.mark.parametrize('hints', [[], 'settings.py', ['missing.py'], ['../settings.py'],
                                  ['settings.py', 'settings.py'], [None], [{}]])
def test_optional_hints_reject_invalid_or_unfrozen_paths(tmp_path, hints):
    value = manifest(tmp_path)
    task = next(t for t in value['workloads'][0]['tasks'] if t['id'] == 'direct_read')
    task['research_hints'] = hints
    with pytest.raises(ValueError, match='research hints'):
        validate_manifest(value)


def test_hint_paths_are_snapshot_bound_and_cannot_be_ignored_by_required_recipe(tmp_path):
    value = manifest(tmp_path)
    workload = value['workloads'][0]
    task = next(t for t in workload['tasks'] if t['id'] == 'direct_read')
    assert validate_manifest(value) is value
    task['expected_use'] = 'required_miss'
    with pytest.raises(ValueError, match='research hints'):
        validate_manifest(value)
    task['expected_use'] = 'optional'
    other = next(s for s in workload['snapshots'] if s['id'] != task['snapshot'])
    other['files']['other-snapshot-only.py'] = 'f' * 64
    task['research_hints'] = ['other-snapshot-only.py']
    with pytest.raises(ValueError, match='research hints'):
        validate_manifest(value)


def test_natural_track_keeps_same_frozen_optional_path_hints(tmp_path):
    value = manifest(tmp_path)
    value['track'] = 'natural'
    for task in value['workloads'][0]['tasks']:
        task['expected_use'] = 'optional'
    assert validate_manifest(value) is value
    task = next(t for t in value['workloads'][0]['tasks'] if t['id'] == 'direct_read')
    assert task['research_hints'] == ['settings.py']


def test_repeat_rotates_each_matched_task_without_reordering_workload_tasks(tmp_path):
    from scripts.token_evaluation.protocol import arm_order, evaluation_arms, validate_manifest

    spec = manifest(tmp_path)
    for three_arms in (False, True):
        if three_arms:
            spec["main_target"] = dict(spec["target"])
        n = len(evaluation_arms(spec))
        base = arm_order(spec, 1, 2)
        for offset in range(n):
            rotated = {**spec, "arm_order_offset": offset}
            assert arm_order(rotated, 1, 2) == base[offset:] + base[:offset]
        for invalid in (-1, n, True):
            with pytest.raises(ValueError, match="arm order offset"):
                validate_manifest({**spec, "arm_order_offset": invalid})
