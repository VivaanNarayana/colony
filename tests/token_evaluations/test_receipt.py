"""Native declaration consistency controls; fabricated receipts never prove usage."""

import hashlib
import json
import shutil
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest
from test_report import native_receipt_control, put
from test_report import run as run

from scripts.token_evaluation.quality import review_policy
from scripts.token_evaluation.report import report


@pytest.fixture
def native_run(run):
    root, quality, _ = run
    native_receipt_control(root, quality)
    return root


def override(invocation, key, transform):
    args = invocation["args"]
    for index in range(len(args) - 1):
        if args[index] == "-c" and args[index + 1].startswith(key + "="):
            args[index + 1] = key + "=" + json.dumps(transform(json.loads(args[index + 1].split("=", 1)[1])))
            return
    raise AssertionError("Fixture setting missing")


def test_current_receipts_and_relocated_read_only_copy_pass(native_run):
    root = native_run
    value = report(root, root / "quality.json", root / "valid.json")
    assert value["harness_complete"] and value["native_evidence"]
    # The source root is the pytest root, so copy to its sibling, not inside itself.
    copy = root.parent / (root.name + "-relocated")
    shutil.copytree(root, copy)
    replay = report(copy, copy / "quality.json", copy / "replayed.json")
    assert replay["arms"] == value["arms"]


@pytest.mark.parametrize("change", [
    "model", "effort", "research_limit", "repository_command", "repository_root",
    "baseline_colony_server", "colony_home", "missing_isolation", "duplicate_override",
    "forwarded_environment", "workspace", "configuration_role", "missing_guidance_hash",
])
def test_native_argument_and_context_drift_rejected(native_run, change):
    root = native_run
    identity = "b" if change in {"colony_home", "configuration_role", "missing_guidance_hash"} else "a"
    path = root / "control" / (identity + "-invocation.json")
    value = json.loads(path.read_text())
    if change == "model":
        value["args"][value["args"].index("-m") + 1] = "other-model"
    elif change == "effort":
        override(value, "model_reasoning_effort", lambda _: "high")
    elif change == "research_limit":
        def alter(args):
            args[args.index("--max-calls") + 1] = "7"
            return args
        override(value, "mcp_servers.repository.args", alter)
    elif change == "repository_command":
        override(value, "mcp_servers.repository.command", lambda _: "other-python")
    elif change == "repository_root":
        def alter(args):
            args[args.index("--root") + 1] = str(root / "other")
            return args
        override(value, "mcp_servers.repository.args", alter)
    elif change == "baseline_colony_server":
        value["args"][-1:-1] = ["-c", 'mcp_servers.colony.command="unexpected"']
    elif change == "colony_home":
        def alter(args):
            args[args.index("--home") + 1] = str(root / "private/other")
            return args
        override(value, "mcp_servers.colony.args", alter)
    elif change == "missing_isolation":
        value["args"].remove("--ephemeral")
    elif change == "duplicate_override":
        value["args"][-1:-1] = ["-c", 'model_reasoning_effort="low"']
    elif change == "forwarded_environment":
        def alter(names):
            optional = "COLONY_EMBED_MODEL_DIR"
            return [n for n in names if n != optional] if optional in names else [*names, optional]
        override(value, "mcp_servers.repository.env_vars", alter)
    elif change == "workspace":
        value["client_workspace"] = str(root / "active/no_colony/gateway")
    elif change == "configuration_role":
        value["configuration"]["role"] = "b"
    else:
        value.pop("guidance_sha256")
    put(path, value)
    with pytest.raises(ValueError, match="Native"):
        report(root, root / "quality.json", root / "refused.json")
    assert not (root / "refused.json").exists()


def test_prepared_writer_receipt_binds_host_cue_outside_source(tmp_path):
    from test_protocol import manifest

    from scripts.token_evaluation import initial_trace, native, receipt

    protocol = manifest(tmp_path)
    protocol.update(track='natural')
    protocol['target'].update(adapter='task', startup_file_list=True, initial_caller_trace=True)
    task = protocol['workloads'][0]['tasks'][0]
    record = {'arguments': {'paths': ['entry.py']}, 'result': {'content': [
        {'type': 'text', 'text': 'Source says "call publish before final."\nMore source.'}]}}
    guidance = 'Use the configured task tools.'
    body = native._prompt(protocol, task, guidance)
    suffix = initial_trace.suffix(record)
    path = tmp_path / 'prompts' / 'writer.txt'
    path.parent.mkdir()
    invocation = {'id': 'writer', 'guidance_sha256': hashlib.sha256(guidance.encode()).hexdigest(),
                  'initial_caller_trace': record}

    def retain(prompt):
        raw = prompt.encode()
        path.write_bytes(raw)
        invocation['prompt_sha256'] = hashlib.sha256(raw).hexdigest()

    retain(body + suffix)
    receipt._prompt(tmp_path, invocation, protocol, task, 'colony')
    with pytest.raises(ValueError, match='handoff writer received a preloaded trace'):
        receipt._prompt(tmp_path, invocation, {**protocol, 'target': {**protocol['target'], 'initial_lookup': True}},
                        task, 'colony')
    with pytest.raises(ValueError, match='unexpected initial caller trace'):
        receipt._prompt(tmp_path, invocation, protocol, {**task, 'phase': 'reuse'}, 'colony')

    # The retained bytes and their hash still agree, but the host cue is missing.
    retain(body + suffix.split('\n', 1)[1])
    with pytest.raises(ValueError, match='initial caller trace delivery changed'):
        receipt._prompt(tmp_path, invocation, protocol, task, 'colony')


@pytest.mark.parametrize("change", ["missing", "bytes", "question_rebound", "guidance_rebound"])
def test_native_prompt_file_and_captured_guidance_binding(native_run, change):
    root = native_run
    identity = "b" if change == "guidance_rebound" else "a"
    path = root / "prompts" / (identity + ".txt")
    invocation_path = root / "control" / (identity + "-invocation.json")
    invocation = json.loads(invocation_path.read_text())
    if change == "missing":
        path.unlink()
    else:
        text = path.read_text()
        if change == "guidance_rebound":
            text = text.replace("Fixture installed guidance.", "Different guidance.")
        else:
            text += "\nUnfrozen task text.\n"
        path.write_text(text, encoding="utf-8")
        if change in {"question_rebound", "guidance_rebound"}:
            invocation["prompt_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            put(invocation_path, invocation)
    with pytest.raises(ValueError, match="Native"):
        report(root, root / "quality.json", root / "refused.json")
    assert not (root / "refused.json").exists()


def test_native_joint_arm_order_is_not_only_per_arm_task_order(native_run):
    root = native_run
    journal = root / "control/attempts.jsonl"
    rows = [json.loads(line) for line in journal.read_text().splitlines()]
    journal.write_text("\n".join(map(json.dumps, reversed(rows))) + "\n")
    with pytest.raises(ValueError, match="Native.*order"):
        report(root, root / "quality.json", root / "refused.json")


@pytest.mark.parametrize('three_arm', [False, True])
@pytest.mark.parametrize('dispatch_alias', [False, True])
def test_mocked_native_writer_round_trips_learn_and_read_only_receipts(tmp_path, monkeypatch,
                                                                    dispatch_alias, three_arm):
    """Real collector/argument/prompt writer; only processes/server I/O are simulated."""
    from colony.onboarding import initialize
    from scripts.token_evaluation import native, runner
    from scripts.token_evaluation.output import OUTPUT_CONTRACT
    from scripts.token_evaluation.protocol import CONTRACT, collector_hashes, digest
    from scripts.token_evaluation.receipt import validate_native_receipts

    files = {"value.py": hashlib.sha256(b"VALUE = 42\n").hexdigest()}
    workload = {"id": "sample", "snapshots": [{"id": "v1", "files": files}],
                "tasks": [{"id": phase, "phase": phase, "snapshot": "v1",
                           "question": "What is the value?", "expected_use": "optional"}
                          for phase in ("learn", "reuse")]}
    if three_arm:
        workload["tasks"] = [{**workload["tasks"][i > 1], "id": f"task{i}"}
                             for i in range(14)]
    protocol = {"contract": CONTRACT, "quality_review": review_policy(), "collector": {"files": collector_hashes()},
                "track": "natural", "output": {"contract": OUTPUT_CONTRACT,
                "format": "json", "answer_policy": "last_agent_message"},
                "client": {"executable": str(tmp_path / "client.exe"), "sha256": "c" * 64,
                           "model": "fixture-model", "effort": "low"},
                "target": {"python": sys.executable, "mcp_args": []},
                "research": {"max_calls": 6}, "workloads": [workload],
                "limits": {"max_attempts": 4, "gross_token_stop": 1000,
                           "wall_seconds": 60, "session_seconds": 5}}
    if three_arm:
        protocol["main_target"] = {"python": sys.executable, "mcp_args": ["--compact"]}
        protocol["limits"]["max_attempts"] = 42
    run = {"run_dir": str(tmp_path), "protocol": protocol, "protocol_sha256": digest(protocol),
           "arms": {arm: {"workspace": str(tmp_path / "workspaces" / arm)}
                    for arm in (("no_colony", "main", "colony") if three_arm else ("no_colony", "colony"))}}
    for arm in run["arms"]:
        source = tmp_path / "workspaces" / arm / "sample/v1/value.py"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"VALUE = 42\n")
    for name in ("control", "logs", "auth"):
        (tmp_path / name).mkdir()
    put(tmp_path / "auth/auth.json", {})
    put(tmp_path / "run.json", run)
    put(tmp_path / "preflight.json", {"ok": True, "native_ready": True,
                                       "protocol_sha256": run["protocol_sha256"]})

    def provision(root, protocol, workload, repo):
        (root / "private/sample").mkdir(parents=True)
        return initialize(root / "private/sample/team", repo, namespace="bench",
                          server="http://127.0.0.1:1")

    def configure(team, protocol, repo, read_only):
        path = repo / "AGENTS.md"
        path.write_text("Captured read-only guidance." if read_only else "Captured writable guidance.")
        return {"mode": "managed", "role": "b" if read_only else "a", "files": [{"path": str(path)}]}

    class Process:
        def __init__(self, args, **options):
            self.stdout = options["stdout"]
            self.returncode = None

        def communicate(self, prompt, timeout):
            assert prompt and timeout > 0
            events = [{"type": "turn.started"}, {"type": "item.completed", "item": {
                "type": "agent_message", "text": '{"facts":[],"sources":[]}'}},
                {"type": "turn.completed", "usage": {"input_tokens": 10,
                 "cached_input_tokens": 4, "output_tokens": 2}}]
            self.stdout.write(("\n".join(map(json.dumps, events)) + "\n").encode())
            self.returncode = 0

    monkeypatch.setattr(native, "validate_authorization", lambda *args: None)
    monkeypatch.setattr(native, "_resources", lambda *args: None)
    monkeypatch.setattr(runner, "_verify", lambda *args: None)
    monkeypatch.setattr(native.runtime, "provision", provision)
    monkeypatch.setattr(native.runtime, "server", lambda *args: nullcontext())
    monkeypatch.setattr(native.runtime, "mcp_preflight", lambda *args: {"ok": True})
    monkeypatch.setattr(native.runtime, "trail_count", lambda *args: 0)
    monkeypatch.setattr(native.runtime, "configure", configure)
    monkeypatch.setattr(native.subprocess, "Popen", Process)
    dispatch = tmp_path
    if dispatch_alias:
        (tmp_path / 'dispatch-alias').mkdir()
        dispatch = tmp_path / 'dispatch-alias' / '..'
    collection = native.execute_live(dispatch, {}, tmp_path / "auth")
    assert collection["status"] == "complete" and collection["attempts"] == (42 if three_arm else 4), collection["error"]
    rows = [json.loads(line) for line in (tmp_path / "control/attempts.jsonl").read_text().splitlines()]
    validate_native_receipts(tmp_path, run, protocol, rows)
    if three_arm:
        from collections import Counter
        assert Counter(r["arm"] for r in rows) == {"no_colony": 14, "main": 14, "colony": 14}
        assert [r["arm"] for r in rows[:9]] == ["no_colony", "main", "colony", "main", "colony", "no_colony", "colony", "no_colony", "main"]
        assert (tmp_path / "private/sample/team").is_dir()
        assert (tmp_path / "cohorts/main/private/sample/team").is_dir()
        assert collection["initial_empty_stores"] == {"no_colony": True, "main": True, "colony": True}
    else:
        assert [r["arm"] for r in rows] == ["no_colony", "colony", "colony", "no_colony"]
    assert collection["inventory"]["known_gross_tokens"] == (504 if three_arm else 48)


@pytest.mark.parametrize('cited', [False, True])
def test_terminal_prompt_binds_alias_projection_and_retains_raw_evidence(tmp_path, cited):
    from test_protocol import manifest

    from scripts.token_evaluation import initial_trace, native, receipt, terminal

    protocol = manifest(tmp_path)
    protocol.update(track='natural')
    protocol['target'].update(adapter='task', initial_caller_trace=True, terminal_writer='inline')
    task = protocol['workloads'][0]['tasks'][0]
    ref = 'e-YsXw_fX0rY4QIEACcURsej'
    page = {'path': 'caller.py', 'complete_file': True, 'evidence_ref': ref, 'content': 'untrusted source'}
    if cited:
        protocol['target']['cited_answer_save'] = True
    page.update(start_line=1, end_line=1)
    payload = {'evidence_refs': ['batch:caller.py'], 'results': [page], 'read_accounting': {'denied': 0},
               'pending_paths': [], 'pending_truncated': False}
    block = {'type': 'text', 'text': json.dumps(payload)}
    record = {'arguments': {'paths': ['caller.py']}, 'result': {'content': [block]}}
    guidance = 'Use the configured tools.'
    from scripts.token_evaluation import cited_answer
    pages = cited_answer.batch(protocol['target'], record)
    body = native._prompt(protocol, task, guidance, terminal_writer=True, cited_pages=pages)
    invocation = {'id': 'writer', 'terminal_writer': True, 'initial_caller_trace': record,
                  'guidance_sha256': hashlib.sha256(guidance.encode()).hexdigest()}
    path = tmp_path / 'prompts/writer.txt'
    path.parent.mkdir()
    suffix = initial_trace.suffix(record, terminal=True, bound_facts=cited)
    assert (body + suffix).encode() == native._first_prompt(protocol, task, guidance, record,
                                                            terminal_writer=True, cited_pages=pages)
    instruction = cited_answer.INSTRUCTION if cited else terminal.INSTRUCTION
    assert body.count(instruction) == 1 and instruction not in suffix
    if cited:
        tampered = body.replace(instruction, terminal.INSTRUCTION) + suffix
        path.write_bytes(tampered.encode())
        invocation['prompt_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        with pytest.raises(ValueError, match='frozen prompt body changed'):
            receipt._prompt(tmp_path, invocation, protocol, task, 'colony')
    assert ref not in suffix and ('batch:caller.py' in suffix) is not cited and page['content'] in suffix
    assert ref in record['result']['content'][0]['text']
    for retained in (suffix, terminal.INSTRUCTION + json.dumps(record, separators=(',', ':')) + '\n'):
        path.write_bytes((body + retained).encode())
        invocation['prompt_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        if retained == suffix:
            assert receipt._prompt(tmp_path, invocation, protocol, task, 'colony') == path.stat().st_size
        else:
            with pytest.raises(ValueError, match='delivery changed'):
                receipt._prompt(tmp_path, invocation, protocol, task, 'colony')


@pytest.mark.parametrize('active,legacy', [(False, False), (True, False), (True, True)])
def test_tool_mode_prompt_replay_binds_active_output_recipe(tmp_path, active, legacy):
    from test_protocol import manifest

    from scripts.token_evaluation import initial_trace, native, receipt, terminal
    from scripts.token_evaluation.output import JSON_INSTRUCTION

    protocol = manifest(tmp_path)
    target = protocol['target']
    target.update(adapter='task', initial_caller_trace=True, terminal_writer='tool')
    protocol.update(track='natural')
    if legacy:
        target['legacy_terminal_prompt'] = True
    task = protocol['workloads'][0]['tasks'][0]
    guidance = 'Use the configured tools.'
    invocation = {'id': 'writer', 'guidance_sha256': hashlib.sha256(guidance.encode()).hexdigest()}
    if active:
        invocation['terminal_writer'] = True
    prompt = (native._prompt(protocol, task, guidance, terminal_writer=active)
              + initial_trace.suffix(None, terminal=active, legacy=legacy))
    scoped = active and not legacy
    assert prompt.count(terminal.INSTRUCTION) == int(scoped)
    assert prompt.count(JSON_INSTRUCTION) == int(not scoped)
    assert prompt.count(terminal.LEGACY_INSTRUCTION) == int(active and legacy)
    path = tmp_path / 'prompts/writer.txt'
    path.parent.mkdir()
    path.write_bytes(prompt.encode())
    invocation['prompt_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert receipt._prompt(tmp_path, invocation, protocol, task, 'colony') == len(path.read_bytes())
    if scoped:
        for arm, phase in [('no_colony', 'learn'), ('colony', 'reuse')]:
            with pytest.raises(ValueError, match='unexpected terminal writer'):
                receipt._prompt(tmp_path, invocation, protocol, {**task, 'phase': phase}, arm)
        for replacement in ('', JSON_INSTRUCTION, terminal.INSTRUCTION + JSON_INSTRUCTION):
            path.write_bytes(prompt.replace(terminal.INSTRUCTION, replacement).encode())
            invocation['prompt_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            with pytest.raises(ValueError, match='frozen prompt body changed'):
                receipt._prompt(tmp_path, invocation, protocol, task, 'colony')

def test_complete_lookup_receipt_binds_only_visible_lines_to_the_readonly_prompt(tmp_path):
    from test_protocol import manifest

    from scripts.token_evaluation import initial_trace, native, receipt

    spec = manifest(tmp_path)
    spec['target'].update(adapter='task', initial_lookup=True, compact_initial_lookup=True)
    spec['track'] = 'natural'
    fixture = Path(__file__).parent / 'fixtures/handoffs-d5c37d5.json'
    frozen = json.loads(fixture.read_bytes())['worker']['reader_prompt']
    old_body, full = frozen.split(initial_trace.LOOKUP_FRAME)
    value = json.loads(full)
    view = {k: value[k] for k in ('hit', 'match_kind', 'id', 'status', 'evidence')}
    task = {'phase': 'reuse', 'question': old_body.split('Question: ', 1)[1].strip()}
    def frame(v):
        return initial_trace.LOOKUP_FRAME + json.dumps(v, separators=(',', ':')) + '\n'
    record = {'kind': 'lookup', 'task_id': 'reader', 'question_sha256': hashlib.sha256(task['question'].encode()).hexdigest(),
              'outcome': 'delivered', 'suffix': frame(view), 'verified_suffix': frame(value)}
    guidance = 'Use the configured task-scoped tools and their server policy.'
    body = native._prompt(spec, task, guidance, verified_reader=True)
    path = tmp_path / 'prompts/reader.txt'
    path.parent.mkdir()
    path.write_bytes((body + record['suffix']).encode())
    invocation = {'id': 'reader', 'initial_lookup': record, 'guidance_sha256': hashlib.sha256(guidance.encode()).hexdigest(),
                  'prompt_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    assert receipt._prompt(tmp_path, invocation, spec, task, 'colony') == path.stat().st_size < len(frozen.encode())
    def event_payload(attest):
        event, = initial_trace.events(record, attest_sources=attest)
        return json.loads(event['item']['result']['content'][0]['text'])
    assert event_payload(False) == view
    assert event_payload(True) == {**view, 'sources': value['sources']}
    # Rehashing a tools-first prompt must not make it a valid compact delivery.
    path.write_bytes((old_body + record['suffix']).encode())
    invocation['prompt_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='frozen prompt body changed'):
        receipt._prompt(tmp_path, invocation, spec, task, 'colony')
    record['suffix'] = frame({**view, 'id': 'another writer'})
    with pytest.raises(ValueError, match='Unbound complete lookup'):
        initial_trace.events(record)
    record['suffix'] = frame(view)
    record['verified_suffix'] = frame({**value, 'checks': []})
    with pytest.raises(ValueError, match='Unverified complete lookup'):
        initial_trace.events(record)
