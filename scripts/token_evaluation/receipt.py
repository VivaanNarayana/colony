"""Validate retained native declarations, not process or provider attestation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import cited_answer

_FORWARDED = {
    "TEMP", "TMP", "HOME", "USERPROFILE", "XDG_CACHE_HOME", "HF_HOME",
    "FASTEMBED_CACHE_PATH", "COLONY_MODEL_CACHE", "PYTHONPYCACHEPREFIX",
    "TIKTOKEN_CACHE_DIR", "COLONY_EMBED_MODEL_DIR", "COLONY_RANK_MODEL_DIR",
    "COLONY_CONTEXT_TOKENIZER", "COLONY_TEST_CONTEXT_TOKENIZER", "HF_HUB_OFFLINE",
    "TRANSFORMERS_OFFLINE",
}
_REQUIRED_FORWARDED = _FORWARDED - {
    "COLONY_EMBED_MODEL_DIR", "COLONY_RANK_MODEL_DIR", "COLONY_CONTEXT_TOKENIZER",
    "COLONY_TEST_CONTEXT_TOKENIZER",
}


def _require(condition, message):
    if not condition:
        raise ValueError("Native receipt " + message)


def _settings(args):
    _require(isinstance(args, list) and all(isinstance(v, str) for v in args),
             "arguments are malformed")
    settings = {}
    for index, flag in enumerate(args):
        if flag != "-c":
            continue
        _require(index + 1 < len(args) and "=" in args[index + 1],
                 "configuration override is malformed")
        key, text = args[index + 1].split("=", 1)
        _require(key and key not in settings, "configuration override is duplicated")
        try:
            settings[key] = json.loads(text)
        except ValueError:
            raise ValueError("Native receipt configuration override is malformed") from None
    return settings


def _prompt(root, invocation, protocol, task, arm):
    from . import initial_trace, runtime
    from .native import _prompt as build_prompt
    from .native import lookup_treatment, response_policy, verified_supplement

    path = root / "prompts" / (invocation["id"] + ".txt")
    try:
        _require(not any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())
                         for p in (path, *path.parents) if p.is_relative_to(root)),
                 "retained prompt is linked")
        raw = path.read_bytes()
        _require(hashlib.sha256(raw).hexdigest() == invocation.get("prompt_sha256"),
                 "retained prompt hash changed")
        text = raw.decode("utf-8")
    except (OSError, UnicodeError):
        raise ValueError("Native receipt retained prompt is missing or invalid") from None
    record = initial_trace.invocation_record(invocation)
    active = invocation.get('terminal_writer', False)
    if 'terminal_writer' in invocation:
        _require(active is True and protocol['target'].get('terminal_writer') in ('tool', 'inline')
                 and arm != 'no_colony' and task['phase'] == 'learn' and initial_trace.trace_enabled(protocol, task, arm)
                 and not initial_trace.source_record(record)
                 and (record is None) == (protocol['target']['terminal_writer'] == 'tool'),
                 "unexpected terminal writer route")
    pages = cited_answer.batch(protocol["target"], record) if active else None
    initial_trace.verify_reader_route(record, protocol, task, arm, invocation['id'])
    if not active and arm != "no_colony" and task["phase"] == "learn" and protocol["target"].get("initial_lookup"):
        _require(record is None or initial_trace.source_record(record), "handoff writer received a preloaded trace")
    verified = initial_trace.verified_reader(record)
    _require(not verified or protocol['target'].get('compact_initial_lookup'), "Unexpected complete lookup")
    if initial_trace.verified_answer(record):
        snapshot = next((s for w in protocol['workloads'] if w['id'] == invocation.get('workload')
                         for s in w['snapshots'] if s['id'] == task.get('snapshot')), None)
        original = dict(record)
        original['suffix'] = original.pop('verified_suffix')
        _require(not protocol['target'].get('disable_answer_guidance')
                 and protocol['target'].get('prepared_read_guidance') and snapshot
                 and initial_trace.compact_answer(original, snapshot['files']) == record,
                 'verified answer differs from frozen snapshot')
    if record is not None:
        _require(initial_trace.enabled(protocol, task, arm), "unexpected initial caller trace")
    empty_hash = hashlib.sha256(b"").hexdigest()
    guidance_hash = invocation.get("guidance_sha256")
    reader_lead, answer_lead = initial_trace.lookup_guidance(record, task['question'])
    options = dict(terminal_writer=active, cited_pages=pages, verified_reader=reader_lead,
                   verified_answer=answer_lead, treatment=lookup_treatment(task, record, answer_lead),
                   reader=initial_trace.prompt_reader(record),
                   writer_budget=initial_trace.writer_budget(record, protocol, active))
    from .protocol import four_arm
    matched = (protocol.get("match_current_main") or four_arm(protocol)) and arm != "no_colony"
    cited_schedule = False
    if matched:
        # Reconstruct from the configured policy, never from text selected by the worker.
        config = invocation.get("configuration")
        _require(isinstance(config, dict) and config.get("guidance") == runtime.TASK_GUIDANCE,
                 "configured task guidance changed")
        guidance, cited_schedule = response_policy(protocol, task, runtime.TASK_GUIDANCE, record,
                                                  terminal_writer=active, cited_pages=pages)
        _require(hashlib.sha256(guidance.encode()).hexdigest() == guidance_hash,
                 "effective task guidance changed")
    if record is not None or active:
        suffix = initial_trace.prompt_suffix(record, protocol['target'], task['question'], active, pages,
                                            cited_schedule=cited_schedule)
        suffix = verified_supplement(protocol, task, record, options["treatment"], active) + suffix
        _require(text.endswith(suffix), "initial caller trace delivery changed")
        if suffix:
            text = text[:-len(suffix)]
    if not matched and (arm == "no_colony" or guidance_hash == empty_hash):
        _require(guidance_hash == empty_hash, "unexpected or missing captured guidance")
        guidance = ""
    elif not matched:
        # Isolate the captured guidance before the task text. Rebuild the rest
        # from the frozen recipe, never live AGENTS files.
        prefix, suffix = build_prompt(protocol, task, "\0", **options).split("\0", 1)
        _require(text.startswith(prefix) and text.endswith(suffix),
                 "frozen prompt body changed")
        guidance = text[len(prefix):len(text) - len(suffix)]
        _require(bool(guidance) and hashlib.sha256(guidance.encode()).hexdigest() == guidance_hash,
                 "captured guidance hash changed")
    _require(text == build_prompt(protocol, task, guidance, **options), "frozen prompt body changed")
    return len(raw)


def validate_native_receipts(root, run, manifest, rows):
    """Require a consistent frozen recipe and the collector's full joint schedule.

    Retained argument strings and environment *names* are declarations. This does
    not establish inherited environment values, actual process behavior, daemon
    execution or provider billing. Relocated read-only replay uses captured launch
    paths from run.run_dir while reading prompt bytes in the replay directory.
    """
    from . import initial_trace, startup
    from .adapters import task_args
    from .host_discovery import validate_host_discovery
    from .native import _client_args
    from .protocol import arm_order, arm_protocol, cohort_root, four_arm

    validate_host_discovery(manifest)

    root = Path(root).resolve()
    launch = run.get("run_dir")
    _require(isinstance(launch, str) and Path(launch).is_absolute(), "launch root is missing")
    launch = Path(launch)
    expected = []
    tasks = {}
    for wi, workload in enumerate(manifest["workloads"]):
        for ti, task in enumerate(workload["tasks"]):
            tasks[(workload["id"], task["id"])] = (workload, task)
            arms = arm_order(manifest, wi, ti)
            expected.extend((arm, workload["id"], task["id"]) for arm in arms)
    _require([(r["arm"], r["workload"], r["task"]) for r in rows] == expected,
             "joint attempt order changed")
    common_forwarded = None
    for row in rows:
        try:
            invocation = json.loads((root / "control" / (row["id"] + "-invocation.json")).read_text(encoding="utf-8"))
            args = invocation.get("args")
            settings = _settings(args)
            names = settings.get("mcp_servers.repository.env_vars", settings.get('mcp_servers.colony.env_vars'))
            _require(isinstance(names, list) and all(isinstance(n, str) for n in names)
                     and len(names) == len(set(names))
                     and _REQUIRED_FORWARDED <= set(names) <= _FORWARDED,
                     "forwarded environment names are invalid")
            if common_forwarded is None:
                common_forwarded = names
            _require(names == common_forwarded, "forwarded environment names differ across attempts")
            workload, task = tasks[(row["workload"], row["task"])]
            snapshot = next(s for s in workload["snapshots"] if s["id"] == task["snapshot"])
            repo = launch / "active" / row["arm"] / row["workload"]
            workspace = launch / "sessions" / row["id"]
            _require(invocation.get("client_workspace") == str(workspace), "client workspace changed")
            role = "a" if task["phase"] == "learn" else "b"
            config = invocation.get("configuration")
            _require((config is None if row["arm"] == "no_colony" else
                      isinstance(config, dict) and config.get("mode") ==
                      ('task' if arm_protocol(manifest, row['arm'])['target'].get('adapter') == 'task' else 'managed')
                      and config.get("role") == role), "configuration role changed")
            team = {"homes": {r: str(cohort_root(launch, row["arm"]) / "private" / row["workload"] / "team" / ("agent-" + r))
                              for r in ("a", "b")}}
            env = {"CODEX_HOME": str(launch / "private/client"), **dict.fromkeys(names, "")}
            selected = arm_protocol(manifest, row["arm"])
            if four_arm(manifest):
                expected_child = None
                if initial_trace.enabled(selected, task, row["arm"]):
                    journal = (startup.paths(launch, row["id"])["adapter"]
                               if startup.enabled(manifest, row["arm"]) else None)
                    expected_child = [selected["target"]["python"], *task_args(
                        selected, repo, team, task, snapshot["files"], startup_journal=journal)]
                _require(invocation.get("prepared_adapter_args") == expected_child,
                         "prepared adapter differs from the frozen configuration")
            pages = (cited_answer.batch(selected["target"], invocation.get("initial_caller_trace"))
                     if invocation.get("terminal_writer") else None)
            expected_args = _client_args(manifest, repo, team, task, launch, row["arm"], env,
                                         snapshot["files"], client_workspace=workspace,
                                         terminal_writer=invocation.get("terminal_writer", False), cited_pages=pages)
            _require(args == expected_args, "arguments differ from the frozen configuration")
            row["first_prompt_bytes"] = _prompt(root, invocation, selected, task, row["arm"])
            if 'initial_inventory_read' in invocation:
                from .inventory_read import verify
                source_root = root / 'workspaces' / row['arm'] / row['workload'] / snapshot['id']
                verify(invocation['initial_inventory_read'], source_root, snapshot['files'], task,
                       selected['research']['max_calls'])
            if 'initial_source_read' in invocation:
                from .source_read import verify
                source_root = root / 'workspaces' / row['arm'] / row['workload'] / snapshot['id']
                verify(invocation['initial_source_read'], source_root, snapshot['files'], task,
                       selected['research']['max_calls'])
            if 'initial_reader_trace' in invocation:
                from .reader_trace import verify_sources
                source_root = root / 'workspaces' / row['arm'] / row['workload'] / snapshot['id']
                verify_sources(invocation['initial_reader_trace'], source_root, snapshot['files'],
                               task['question'], selected['research']['max_calls'])
            record = invocation.get('initial_lookup')
            if record and 'verified_suffix' in record:
                from .evidence import verify_current_reads
                from .initial_trace import events
                from .task_evidence import lookup_value
                event, = events(record, attest_sources=True)
                value = json.loads(event['item']['result']['content'][0]['text'])
                source_root = root / 'workspaces' / row['arm'] / row['workload'] / snapshot['id']
                reads = lookup_value(value)['current_repository_reads']
                spans = verify_current_reads(reads, source_root, snapshot['files'])
                _require(len(spans) == len(reads) and all(
                    span['end'] == len((source_root / span['path']).read_bytes().decode('utf8').splitlines())
                    for span in spans), 'Complete lookup differs from frozen source')

        except (OSError, KeyError, TypeError, StopIteration):
            raise ValueError("Native receipt is incomplete or malformed") from None
