"""Offline, fail-closed answer masking and quality-bound usage accounting.

Replays test this harness only. No report certifies product savings or billing.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from collections import Counter
from pathlib import Path

from . import accuracy, answer_diagnostics, initial_trace, reader_trace, source_read, startup
from .adapters import allowed_tool, research_call, research_units
from .evidence import _objects, _research, covers, evaluate_mechanisms, verify_current_reads
from .output import instruction
from .protocol import (
    ATTEMPT_ID_PATTERN,
    CONTRACT,
    arm_protocol,
    evaluation_arms,
    four_arm,
    validate_comparison,
    validate_contract,
    validate_holdout,
    verify_active_collector,
)
from .quality import (
    BINDINGS,
    REVIEW_CONTRACT,
    assess,
    receipt_adjudication,
    review_policy,
    validate_reviews,
)
from .quality import CONTRACT as QUALITY_CONTRACT
from .read_contract import arguments, split_reads, trace_batch
from .read_diagnostics import read_counts
from .receipt import validate_native_receipts
from .research_budget import receipt as budget_receipt
from .task_evidence import lookup_value, verified_reads
from .tool_receipts import collect as collect_tool_receipts
from .tool_receipts import digest as receipt_digest
from .tool_receipts import mask_publication_ids
from .usage import matched_task_usage, matched_totals, message_counts, native_usage

FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "gross_tokens",
          "uncached_input_plus_output")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def first_prompt_handoff(reader, writer, required):
    """Measure the reserved writer's terminal save and this reader's actual first input."""
    publication = (writer or {}).get("terminal_publication", {})
    receipt = publication.get("receipt", {})
    lookup = reader.get("initial_lookup")
    visible = {}
    if initial_trace.verified_reader(lookup):
        visible = initial_trace._lookup_payload(lookup["suffix"])
    matches = bool(receipt.get("stored") and receipt.get("id") and receipt["id"] == visible.get("id"))
    spans = [{"path": e["ref"], "start": e["line"], "end": e["end_line"]} for e in visible.get("evidence", [])]
    complete = matches and covers(spans, required)
    return {"writer": (writer or {}).get("id"), "publication": publication.get("outcome"),
            "matched_id": matches, "required_lines_delivered": complete,
            "reader_tool_calls": reader["activity"]["physical_mcp_calls"], "delivered": complete}


def extract_answer(events_path, policy):
    _require(policy in ("last_agent_message", "all_agent_messages"), "Unknown answer policy")
    messages, phases = [], []
    for line in Path(events_path).read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event.get("type") == "item.completed":
            item = event.get("item", {})
            if item.get("type") == "agent_message":
                _require(isinstance(item.get("text"), str), "Malformed answer")
                messages.append(item["text"])
                phases.append(item.get("phase"))
    text = (messages[-1] if messages else "") if policy == "last_agent_message" else "\n".join(messages)
    return {"text": text, "answer_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "all_messages_sha256": hashlib.sha256("\n".join(messages).encode()).hexdigest(),
            "phase_guaranteed": bool(phases) and all(p is not None for p in phases)}


def activity(events_path, adapter='ordinary', *, startup_observation=None, maximum=None, host_trace=None):
    """Observe exact completed MCP calls and every JSON content block; never infer reuse."""
    counts = dict.fromkeys(("colony_calls", "memory_calls", "research_calls", "hits", "misses", "stored",
                            "claimed_current_reads", "stale", "miss_or_research_advice", "claimed_validated_hits", "safe_refusals", "claimed_evidence_hits", "cache_misses", "unapproved_calls",
                            "push_attempts", "task_adapter_calls", "task_read_attempts", "task_publish_attempts", "task_reference_results",
                            "research_admitted", "research_denied", "research_succeeded", "research_failed",
                            "research_receipt_calls", "research_unresolved_units", "startup_research_units",
                            "physical_mcp_calls", "research_tool_calls"), 0)
    counts['first_mcp_action'] = None
    lookup = initial_trace.lookup_record(host_trace)
    counts['host_lookup_attempts'] = int(lookup and host_trace['outcome'] not in {'ineligible', 'probe_timeout'})
    counts['host_lookup_delivered'] = int(lookup and host_trace['outcome'] == 'delivered')
    counts['host_lookup_input_bytes'] = len(host_trace['suffix'].encode()) if lookup else 0
    host_events = initial_trace.events(host_trace)
    counts['host_lookup_repeated_read_calls'] = 0
    counts['covered_reader_requests'] = 0
    covered = (set(reader_trace.budget_for(host_trace)['completed_paths'])
               if initial_trace.reader_record(host_trace) else set())
    inventory = initial_trace.inventory_record(host_trace)
    if inventory:
        accepted = host_trace['outcome'] == 'delivered'
        counts['host_inventory_outcome'] = host_trace['outcome']
        counts['host_inventory_listing_units'] = host_trace['listing']['admitted']
        counts['host_inventory_read_units'] = (host_trace['batch'] or {}).get('admitted', 0)
        counts['host_inventory_delivered'] = int(accepted)
        counts['host_inventory_input_bytes'] = len(host_trace['suffix'].encode())
        if accepted:
            covered.update(host_trace['paths'])
    source = initial_trace.source_record(host_trace)
    if source:
        counts['host_source_read_units'] = host_trace['research_budget']['admitted']
        counts['host_source_delivered'] = int(host_trace['outcome'] == 'delivered')
        counts['host_source_input_bytes'] = len(host_trace['suffix'].encode())
        if counts['host_source_delivered']:
            covered.add(host_trace['path'])
    supplied_pages = {}
    if lookup and host_trace['outcome'] == 'delivered':
        visible = json.loads(host_trace['suffix'][len(initial_trace.LOOKUP_FRAME):])
        if visible.get('status') == 'validated' and visible.get('hit') is True and isinstance(visible.get('evidence'), list):
            supplied_pages = {p['ref']: p['text'] for p in visible.get('evidence', [])
                              if isinstance(p, dict) and p.get('complete_file') is True and p.get('line') == 1
                              and isinstance(p.get('ref'), str) and isinstance(p.get('text'), str)}
    reservations = []
    seen, completed, charged = {}, set(), {}
    lines = Path(events_path).read_text(encoding="utf-8").splitlines()
    for number, event in enumerate([*host_events, *map(json.loads, lines)]):
        if event.get("type") == "turn.started":
            # Item IDs are scoped to a turn; a later turn still incurs new calls.
            seen, completed, charged = {}, set(), {}
        item = event.get("item", {})
        if event.get("type") not in {"item.started", "item.updated", "item.completed"}:
            continue
        kind = item.get("type")
        identity = item.get("id", ("line", number))
        if kind == "mcp_tool_call":
            _require(isinstance(item.get("id"), str) and bool(item["id"]),
                     "Invalid tool call identity")
        signature = (kind, item.get("server"), item.get("tool"))
        first = identity not in seen
        _require(first or seen[identity] == signature, "Item identity changed")
        seen[identity] = signature
        if kind != "mcp_tool_call":
            if first and kind not in {"agent_message", "reasoning", "todo_list"}:
                counts["unapproved_calls"] += 1
            continue
        server, tool = str(item.get("server", "")).lower(), item.get("tool")
        colony = server == "colony"
        allowed = allowed_tool(server, tool, adapter)
        if first and number >= len(host_events):
            counts['physical_mcp_calls'] += 1
            # Count attempts even when a denial or error produces no page.
            if covered and colony and tool == 'read' and (request := arguments(item)):
                counts['covered_reader_requests'] += sum(
                    r.path in covered or (source and r.path is None and not (startup_observation or {}).get('charged_units'))
                    for r in request.batch or [request])
            if covered and colony and tool == 'trace_read':
                args = item.get('arguments')
                roots = args.get('paths') if isinstance(args, dict) else None
                if isinstance(roots, list):
                    counts['covered_reader_requests'] += sum(isinstance(p, str) and p in covered for p in roots)
            counts['research_tool_calls'] += research_call(server, tool)
            if allowed and counts['first_mcp_action'] is None:
                counts['first_mcp_action'] = server + '.' + tool
            counts["unapproved_calls"] += not allowed
            counts["colony_calls"] += colony
            counts["memory_calls"] += colony and tool in {"ask", "push", "research", "publish"}
            counts['task_adapter_calls'] += colony and tool in {'read', 'trace_read', 'research', 'publish'}
            counts['push_attempts'] += colony and tool == 'push'
            counts['task_publish_attempts'] += colony and tool == 'publish'
        units = research_units(server, tool, item.get('arguments'), item.get('result'))
        increment = max(0, units - charged.get(identity, 0))
        charged[identity] = max(units, charged.get(identity, 0))
        counts['research_calls'] += increment
        if number < len(host_events) and not lookup and not source and not inventory:
            counts["host_initial_trace_units"] = increment
        if colony and tool in {'read', 'trace_read'}:
            counts['task_read_attempts'] += increment
        if identity in completed:
            if event.get("type") == "item.completed":
                raise ValueError("Duplicate completed tool call")
            raise ValueError("Tool call event after completion")
        if event.get("type") != "item.completed":
            continue
        completed.add(identity)
        result = item.get("result") or {}
        if units and allowed:
            budgets = [b for block in result.get('content', []) if (b := budget_receipt(block)) is not None]
            failed = item.get('status') != 'completed' or result.get('isError') or result.get('is_error')
            if (len(budgets) == 1 and budgets[0]['admitted'] + budgets[0]['denied'] == charged[identity]
                    and (not failed or budgets[0]['succeeded'] == 0)):
                budget = budgets[0]
                reservations.append(budget)
                counts['research_receipt_calls'] += 1
                for key in ('admitted', 'denied', 'succeeded'):
                    counts['research_' + key] += budget[key]
                counts['research_failed'] += budget['admitted'] - budget['succeeded']
        if not colony:
            continue
        if item.get("status") != "completed" or result.get("isError"):
            continue
        if supplied_pages and server == 'colony' and tool == 'read':
            pages = [(request, page) for value in _objects(item) for request, page in split_reads(item, value)
                     if 'research_budget' not in value]
            if pages and all(page.get('complete_file') is True and page.get('start_line') == 1
                             and isinstance(page.get('path'), str) and page['path'] in supplied_pages
                             and arguments(request).path == page['path']
                             and page.get('content') == supplied_pages[page['path']] for request, page in pages):
                counts['host_lookup_repeated_read_calls'] += 1
        for block in result.get("content", []):
            if block.get("type") != "text":
                continue
            try:
                value = json.loads(block["text"])
            except (ValueError, KeyError, TypeError):
                continue
            if not isinstance(value, dict):
                continue
            if tool == 'trace_read':
                bound = trace_batch(item, value)
                if bound is not None:
                    counts['task_reference_results'] += sum(isinstance(p.get('evidence_ref'), str)
                                                            for p in bound[1]['results'])
            if tool == 'read':
                counts['task_reference_results'] += sum(isinstance(v.get('evidence_ref'), str)
                    and 'error' not in v for _, v in split_reads(item, value))
            if tool in {"ask", "research"}:
                value = lookup_value(value) if tool == 'research' else value
                counts["hits"] += value.get("hit") is True
                counts["claimed_validated_hits"] += (value.get("hit") is True
                    and value.get("status") == "validated"
                    and bool(value.get("current_repository_reads")))
                counts["misses"] += value.get("hit") is False
                counts["cache_misses"] += (value.get("hit") is False
                    and value.get("reason") == "no_relevant_trail")
                counts["claimed_current_reads"] += bool(value.get("current_repository_reads"))
                counts["stale"] += value.get("status") == "stale"
                counts["safe_refusals"] += (value.get("hit") is False and value.get("reason") in {
                    "no_relevant_trail", "git_context_mismatch", "git_local_evidence_not_verified",
                    "git_no_verified_hit", "git_invalid_receipt"})
                counts["claimed_evidence_hits"] += (value.get("hit") is True
                    and value.get("status") == "validated"
                    and value.get("match_kind") == "evidence"
                    and bool(value.get("current_repository_reads")))
                counts["miss_or_research_advice"] += (value.get("hit") is False or value.get("recommendation") == "research")
            if tool in {"push", "publish"}:
                counts["stored"] += value.get("stored") is True
    counts['research_unresolved_units'] = counts['research_calls'] - counts['research_admitted'] - counts['research_denied']
    if startup_observation and startup_observation['status'] != 'disabled':
        units = startup_observation['charged_units']
        counts['startup_research_units'] = units
        counts['research_calls'] += units
        counts['research_admitted'] += units
        counts['research_succeeded'] += startup_observation['transport_forwarded']
        counts['research_failed'] += units - startup_observation['transport_forwarded']
        if maximum is not None:
            remaining = maximum - units
            for receipt in sorted(reservations, key=lambda value: (value['remaining'], value['admitted']), reverse=True):
                remaining -= receipt['admitted']
                _require(receipt['remaining'] == remaining and remaining >= 0
                         and (not receipt['denied'] or not remaining),
                         'Research quota receipts disagree with the startup charge')
            _require(counts['research_unresolved_units'] == 0,
                     'Startup accounting requires complete research quota receipts')
            counts['research_remaining'] = remaining
    return counts


def source_read_counts(events, root, files, task):
    """Separate exact page repeats from new and overlapping verified source lines."""
    return read_counts(events, root, files, task)[0]


def repeated_source_pages(events, root, files, task):
    return source_read_counts(events, root, files, task)['repeated_source_pages']


def verify_disabled_memory(events, trace, publication):
    """Reject evidence from memory before creating any public review packet."""
    if initial_trace.lookup_record(trace):
        _require(trace["outcome"] == "ineligible" and not trace["suffix"],
                 "Memory-disabled control received a host lookup")
    if publication:
        receipt = publication["receipt"]
        _require(not receipt["stored"] and not receipt.get("queued") and "id" not in receipt,
                 "Memory-disabled control retained a publication")
    for event in events:
        item = event.get("item", {})
        if item.get("type") != "mcp_tool_call" or event.get("type") != "item.completed":
            continue
        tool = item.get("tool")
        _require(tool not in {"ask", "push"}, "Unexpected memory tool in control")
        if tool not in {"research", "publish"}:
            continue
        for value in _objects(item):
            if tool == "research":
                _require(value == {"hit": False, "reason": "no_relevant_trail", "continue_research": True},
                         "Memory-disabled control received a lookup result")
            else:
                _require(value.get("stored") is False and not value.get("queued") and "id" not in value,
                         "Memory-disabled control retained a publication")


def _load(run_dir):
    root = Path(run_dir).resolve(strict=True)
    run = _read(root / "run.json")
    manifest = run["protocol"]
    validate_contract(manifest)
    if four_arm(manifest) or "memory_disabled" in manifest:
        validate_comparison(manifest)
    validate_holdout(manifest)
    if (root / "collection.json").exists() and _read(root / "collection.json").get("native_evidence") is True:
        verify_active_collector(manifest)
    _require(run.get("contract") == "colony.token-evaluation-run/1", "Wrong run contract")
    _require(digest(manifest) == run.get("protocol_sha256"), "Frozen protocol changed")
    for relative, expected_hash in run["files"].items():
        frozen = (root / relative).resolve(strict=True)
        _require(frozen.is_relative_to(root) and _sha(frozen) == expected_hash, "Frozen source changed")
    _require(isinstance(manifest, dict), "Missing frozen protocol")
    maximum = manifest.get('research', {}).get('max_calls', 6)
    tasks = {(w["id"], t["id"]): t for w in manifest["workloads"] for t in w["tasks"]}
    expected = {(arm, *key) for arm in evaluation_arms(manifest) for key in tasks}
    records = [json.loads(line) for line in (root / "control" / "attempts.jsonl").read_text(encoding="utf-8").splitlines()]
    invocations, results = {}, {}
    for record in records:
        identity = record["id"]
        _require(isinstance(identity, str) and re.fullmatch(ATTEMPT_ID_PATTERN, identity),
                 "Invalid attempt identity")
        _require(identity not in results, "Duplicate attempt")
        invocation_path = root / "control" / f"{identity}-invocation.json"
        invocation = _read(invocation_path)
        _require(all(invocation[k] == record[k] for k in ("id", "arm", "workload", "task")),
                 "Invocation identity changed")
        invocations[identity] = invocation
        results[identity] = record
    _require({p.name for p in (root / "control").glob("*-invocation.json")} ==
             {f"{identity}-invocation.json" for identity in results}, "Unlisted invocation")
    rows, seen, logs, startup_sessions, startup_files = [], set(), set(), set(), set()
    for identity, invocation in invocations.items():
        record = results[identity]
        key = tuple(invocation[k] for k in ("arm", "workload", "task"))
        _require(key in expected and key not in seen, "Unexpected/duplicate scheduled task")
        _require(all(record[k] == invocation[k] for k in ("arm", "workload", "task")),
                 "Result identity changed")
        seen.add(key)
        result = record.get("result", record)
        relative = result.get("events")
        _require(isinstance(relative, str) and Path(relative).name == relative,
                 "Every attempt requires a retained native event basename")
        path = (root / "logs" / relative).resolve(strict=True)
        _require(path.is_relative_to(root / "logs") and not Path(relative).is_absolute(),
                 "Log outside inventory")
        _require(path not in logs and _sha(path) == result.get("events_sha256"),
                 "Duplicate/altered events")
        logs.add(path)
        state = result.get("state")
        _require(state in ("completed", "failed", "timeout", "interrupted"), "Unknown state")
        seconds = result.get("seconds")
        _require(seconds is None or (type(seconds) in (int, float) and math.isfinite(seconds)
                                    and seconds >= 0), "Invalid duration")
        task = tasks[key[1:]]
        workload = next(w for w in manifest["workloads"] if w["id"] == key[1])
        current = next((s for s in workload["snapshots"] if s["id"] == task.get("snapshot")), None)
        answer = extract_answer(path, manifest["output"]["answer_policy"])
        terminal_path = root / 'control' / (identity + '.terminal.json')
        if terminal_path.exists() or 'terminal_sha256' in result:
            terminal_record = _read(terminal_path)
            _require(terminal_record.get('id') == identity and digest(terminal_record) == result.get('terminal_sha256')
                     and terminal_record.get('mode') == arm_protocol(manifest, key[0])['target'].get('terminal_writer'),
                     "Terminal receipt binding changed")
            from .terminal import bind
            _require(invocation.get('terminal_writer') is True and state == 'completed' and native_usage(path)['usage_complete'],
                     "Unexpected terminal publication")
            from . import cited_answer
            target = arm_protocol(manifest, key[0])['target']
            trace = invocation.get('initial_caller_trace')
            initial = cited_answer.batch(target, trace)
            answer = bind(answer, terminal_record['receipt'], indexed=target.get('indexed_terminal_save', False),
                          normalize_citations=target.get('prepared_read_guidance', False),
                          bound_facts=initial is not None, cited_pages=cited_answer.delivered_pages(
                              initial, trace, path,
                              root / 'workspaces' / key[0] / key[1] / task['snapshot'], current['files'], task))
            _require({'id': identity, 'mode': terminal_record['mode'], **answer['terminal_publication']} == terminal_record
                     and result.get('answer_sha256') == answer['answer_sha256'], "Terminal decision or raw answer changed")
        elif invocation.get('terminal_writer') and state == 'completed' and native_usage(path)['usage_complete']:
            raise ValueError("Missing terminal publication receipt")
        configured = startup.enabled(manifest, key[0])
        host_trace = initial_trace.invocation_record(invocation)
        reader_budget = reader_trace.budget_for(host_trace) if initial_trace.reader_record(host_trace) else None
        startup_observation = startup.inspect(root, identity, result.get('startup_trace_sha256'),
            current['files'] if current else {}, maximum, configured=configured,
            completed=state == 'completed', reader_budget=reader_budget,
            writer_budget=initial_trace.writer_budget(host_trace, arm_protocol(manifest, key[0]),
                                                      invocation.get('terminal_writer')),
            inventory_record=host_trace if initial_trace.inventory_record(host_trace) else None,
            source_record=host_trace if initial_trace.source_record(host_trace) else None,
            direct=bool(task.get('host_intent', {}).get('direct_path')))
        if 'writer_probe' in startup_observation:
            _require(arm_protocol(manifest, key[0])['target'].get('prepared_read_guidance')
                     and key[0] != 'no_colony' and task['phase'] == 'learn'
                     and (startup_observation['writer_probe']['route'] == 'terminal')
                     == bool(invocation.get('terminal_writer')), "Unexpected writer probe route")
        if configured:
            startup_files.update(p.name for p in startup.paths(root, identity).values() if p.is_file())
        if startup_observation['charged_units']:
            session = startup_observation['session_id']
            _require(session not in startup_sessions, 'Duplicate startup session identity')
            startup_sessions.add(session)
        _require(isinstance(task.get("question"), str), "Missing frozen review question")
        event_values = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        journal_key = initial_trace.record_key(host_trace) + "_sha256"
        trace_keys = {key + '_sha256' for key in initial_trace.RECORD_KEYS if key + '_sha256' in result}
        _require(trace_keys == ({journal_key} if host_trace is not None else set())
                 and (host_trace is None or result[journal_key] == digest(host_trace)), "Host trace journal changed")
        selected = arm_protocol(manifest, key[0])
        if key[0] == "memory_disabled":
            verify_disabled_memory(event_values, host_trace, answer.get("terminal_publication"))
        if not initial_trace.reader_record(host_trace) and (
                invocation.get('terminal_writer') or initial_trace.lookup_enabled(selected, task, key[0])
                or initial_trace.lookup_record(host_trace) or initial_trace.inventory_record(host_trace)
                or initial_trace.source_record(host_trace)):
            from .receipt import _prompt
            _prompt(root, invocation, selected, task, key[0])
        if initial_trace.inventory_record(host_trace):
            from .inventory_read import verify
            _require(configured and current, "Initial inventory requires startup accounting")
            verify(host_trace, root / 'workspaces' / key[0] / key[1] / current['id'],
                   current['files'], task, maximum)
        elif initial_trace.source_record(host_trace):
            _require(configured and current, "Initial source requires startup accounting")
            source_read.verify(host_trace, root / 'workspaces' / key[0] / key[1] / current['id'],
                               current['files'], task, maximum)
        elif host_trace is not None and not initial_trace.lookup_record(host_trace):
            _require(configured and initial_trace.enabled(selected, task, key[0])
                     and current and startup_observation['transport_forwarded'] == 1,
                     "Host caller trace outside admitted task scope")
            if not initial_trace.reader_record(host_trace):
                _require(host_trace['arguments']['paths'][0] in current['files'], "Unexpected caller root")
        messages, interim = message_counts(event_values)
        requests = [[item.get(k) for k in ('server', 'tool', 'arguments')]
                    for event in event_values if event.get('type') == 'item.completed'
                    and (item := event.get('item', {})).get('type') == 'mcp_tool_call']
        event_values, receipt_projection = _review_receipts(
            root, manifest, invocation, task, current, event_values, answer["text"])
        rows.append({"tool_receipts_sha256": receipt_digest(receipt_projection), "id": str(identity), "arm": key[0], "workload": key[1], "task": key[2],
                     "state": state, "seconds": seconds, "phase": task["phase"], "agent_messages": messages,
                     "interim_messages": interim,
                     "question_sha256": hashlib.sha256(task["question"].encode("utf-8")).hexdigest(),
                     "output_sha256": digest({"output": manifest["output"],
                                              "output_instruction": instruction(manifest["output"])}),
                     "source_sha256": digest({"snapshot": task.get("snapshot"), "files": current["files"] if current else {}}),
                     "citation_sha256": digest(task["oracle"]),
                     "label_sha256": digest(task["rubric"]), **answer,
                     'startup_file_list': startup_observation,
                     "activity": activity(path, 'ordinary' if invocation['arm'] == 'no_colony' else
                                          arm_protocol(manifest, invocation['arm']).get('target', {}).get('adapter', 'ordinary'),
                                          startup_observation=startup_observation, host_trace=host_trace,
                                          maximum=maximum if state == 'completed' else None),
                     **native_usage(path)})
        if current and key[0] != 'no_colony' and selected.get('target', {}).get('adapter') == 'task':
            source_root = root / 'workspaces' / key[0] / key[1] / current['id']
            counts, overlap = read_counts(event_values, source_root, current['files'], task, host_trace=host_trace)
            rows[-1]['activity'].update(counts)
            rows[-1]['read_overlap'] = overlap
        # native_usage hashes all agent messages; preserve declared answer selection.
        rows[-1].update(answer)
        diagnostics = answer_diagnostics.check(answer['text'], task, host_trace)
        if diagnostics:
            rows[-1]['answer_diagnostics'] = diagnostics
        if 'terminal_publication' in answer:
            receipt = answer['terminal_publication']['receipt']
            rows[-1]['activity']['host_terminal_stored'] = int(receipt.get('stored') is True)
            rows[-1]['activity']['host_terminal_save_decisions'] = int(answer['terminal_publication']['decision'] is not None)
        if host_trace is not None:
            rows[-1][initial_trace.record_key(host_trace)] = host_trace
        from .publication_diagnostics import host_publication, observation
        rows[-1]['publication_diagnostics'] = observation(
            root, identity, result.get('publication_trace_sha256'))
        if 'terminal_publication' in answer:
            rows[-1]['publication_diagnostics']['host_terminal'] = host_publication(answer['terminal_publication'])
        # Private matched-task diagnostics. Neither hashes nor cache credits enter reviewer input.
        usage = rows[-1]['known_usage']
        rows[-1]['uncached_input_tokens'] = (usage['input_tokens'] - usage['cached_input_tokens']
                                             if rows[-1]['usage_complete'] else None)
        rows[-1]['completed_requests_sha256'] = digest(requests)
        prompt = root / 'prompts' / (identity + '.txt')
        if prompt.is_file() and prompt.resolve().is_relative_to(root):
            rows[-1]['prompt_sha256'] = _sha(prompt)
        rows[-1]['task_scenario'] = task.get('scenario')
        if invocation.get("initial_lookup"):
            rows[-1]["lookup_outcome"] = invocation["initial_lookup"]["outcome"]
        _require(_sha(path) == result["events_sha256"], "Events changed while reading")
    _require(seen == expected, "Missing scheduled tasks")
    for workload in manifest["workloads"]:
        for arm in evaluation_arms(manifest):
            observed_order = [r["task"] for r in rows
                              if r["arm"] == arm and r["workload"] == workload["id"]]
            _require(observed_order == [t["id"] for t in workload["tasks"]],
                     "Scheduled task order changed")
    actual = {p.resolve() for p in (root / "logs").rglob("*.events.jsonl") if p.is_file()}
    _require(actual == logs, "Unlisted/missing log files")
    _require({p.name for suffix in startup.RECORD_SUFFIXES.values()
              for p in (root / 'control').glob('*' + suffix)} == startup_files, 'Unlisted startup trace')
    _require({p.name for p in (root / "control").glob("*.terminal.json")} ==
             {r["id"] + ".terminal.json" for r in rows if 'terminal_publication' in r}, "Unlisted terminal receipt")
    return run, manifest, rows


def _review_receipts(root, manifest, invocation, task, current, events, answer=None):
    """Reconstruct host evidence. Log events alone cannot attest to the visible prompt."""
    trace = initial_trace.invocation_record(invocation)
    verified = None
    if initial_trace.reader_record(trace):
        from .receipt import _prompt
        arm = invocation['arm']
        selected = arm_protocol(manifest, arm)
        _prompt(root, invocation, selected, task, arm)
        source_root = root / 'workspaces' / arm / invocation['workload'] / current['id']
        reader_trace.verify_sources(trace, source_root, current['files'], task['question'],
                                    selected['research']['max_calls'])
        if trace.get('version') == 3:
            verified = trace
    delivered = None
    if initial_trace.lookup_record(trace) and trace.get("outcome") == "delivered":
        from .receipt import _prompt
        from .tool_receipts import lookup_projection
        arm = invocation["arm"]
        _prompt(root, invocation, arm_protocol(manifest, arm), task, arm)
        source_root = root / "workspaces" / arm / invocation["workload"] / current["id"]
        visible = initial_trace._lookup_payload(trace["suffix"])
        upstream = initial_trace._lookup_payload(trace.get("verified_suffix", trace["suffix"]))
        delivered = lookup_projection(visible, upstream, source_root, current["files"])
    events = initial_trace.events(trace) + events
    return events, collect_tool_receipts(events, current['files'] if current else {},
                                         answer=answer, verified_reader_trace=verified, delivered_lookup=delivered)


def review_subject(run_dir, run, manifest, row, case):
    """Rebuild reviewer subject from frozen bytes, not submitted grading claims."""
    binding = {key: row[key] for key in BINDINGS}
    visible_answer = mask_publication_ids(row["text"])
    binding["answer_sha256"] = hashlib.sha256(visible_answer.encode()).hexdigest()
    workload = next(w for w in manifest["workloads"] if w["id"] == row["workload"])
    task = next(t for t in workload["tasks"] if t["id"] == row["task"])
    current = next((s for s in workload["snapshots"] if s["id"] == task.get("snapshot")), None)
    sources, observed = [], []
    receipt_projection = collect_tool_receipts([], {})
    if current:
        source_root = Path(run_dir).resolve() / "workspaces" / "no_colony" / row["workload"] / current["id"]
        for relative, expected_hash in current["files"].items():
            source = (source_root / relative).resolve(strict=True)
            _require(source.is_relative_to(source_root) and _sha(source) == expected_hash,
                     "Current grading source changed")
            sources.append({"path": relative, "sha256": expected_hash,
                            "content": source.read_bytes().decode("utf-8")})
        journal = Path(run_dir) / "control" / "attempts.jsonl"
        record = next(json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()
                      if json.loads(line)["id"] == row["id"])
        events = [json.loads(line) for line in (Path(run_dir) / "logs" / record.get("result", record)["events"])
                  .read_text(encoding="utf-8").splitlines()]
        result = record.get("result", record)
        invocation = {}
        trace_keys = {k + '_sha256' for k in initial_trace.RECORD_KEYS if k + '_sha256' in result}
        if trace_keys:
            invocation = _read(Path(run_dir) / "control" / (row["id"] + "-invocation.json"))
            trace = initial_trace.invocation_record(invocation)
            key = initial_trace.record_key(trace) + "_sha256"
            _require(trace is not None and trace_keys == {key} and result[key] == digest(trace),
                     "Host trace journal changed")
            if initial_trace.reader_record(trace):
                _require(all(invocation.get(k) == row[k] for k in ('id', 'arm', 'workload', 'task')),
                         "Reader trace identity changed")
        events, receipt_projection = _review_receipts(
            Path(run_dir), manifest, invocation, task, current, events, row["text"])
        # Only evidence delivered before the selected final answer is available.
        final = max((n for n, event in enumerate(events) if event.get("type") == "item.completed"
                     and event.get("item", {}).get("type") == "agent_message"), default=0)
        if result.get('initial_lookup_sha256') and initial_trace.verified_reader(trace):
            events[0], = initial_trace.events(trace, attest_sources=True)
        spans = []
        task_pages = {}
        for event in events[:final]:
            item = event.get("item", {})
            if event.get("type") != "item.completed" or item.get("type") != "mcp_tool_call":
                continue
            server = str(item.get("server", "")).lower()
            if server == 'colony' and item.get('tool') in {'read', 'trace_read'}:
                for value in _objects(item):
                    for got, _, _ in verified_reads(item, value, source_root, current['files'], task, pages=task_pages):
                        spans += got
            elif research_call(server, item.get('tool')):
                spans += _research(item, source_root, current["files"])
            elif server == "colony" and item.get("tool") in {"ask", "research"}:
                for value in _objects(item):
                    if item['tool'] == 'research':
                        value = lookup_value(value)
                    spans += verify_current_reads(value.get("current_repository_reads"), source_root, current["files"],
                                                  allow_clipped_tail=True, allow_redaction=True, allow_blank_file=True)
        # Normalize by evidence bytes, never credit tool names or number of calls.
        for relative, start, end in sorted({(s["path"], s["start"], s["end"]) for s in spans}):
            source = next(s for s in sources if s["path"] == relative)
            observed.append({"path": relative, "sha256": source["sha256"], "start": start, "end": end,
                             "content": "\n".join(source["content"].splitlines()[start - 1:end])})
    if not current:
        journal = Path(run_dir) / "control" / "attempts.jsonl"
        record = next(json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()
                      if json.loads(line)["id"] == row["id"])
        path = Path(run_dir) / "logs" / record.get("result", record)["events"]
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        receipt_projection = collect_tool_receipts(events, {}, answer=row["text"])
    _require(receipt_digest(receipt_projection) == row["tool_receipts_sha256"], "Tool receipt binding changed")
    evidence_limit = "Verified current excerpts before the final answer; not proof of semantic grounding or earlier-message chronology."
    evidence_limit += " Host-prepared data is credited only when present in the retained task input."
    return {**receipt_projection, "case": case, "answer": visible_answer, "current_sources": sources,
            "observed_current_evidence": observed,
            "evidence_limit": evidence_limit,
            "question": task["question"], "oracle": task["oracle"], "rubric": task["rubric"],
            "snapshot": task.get("snapshot"), "output": manifest["output"],
            "output_instruction": instruction(manifest["output"]),
            "review_policy": manifest["quality_review"],
            "protocol_sha256": run["protocol_sha256"], **binding}


def _finding_subject(subject, finding):
    """Use only the submitted finding and source spans bound to its storage receipt."""
    from colony.security import scrub
    subject['answer'] = mask_publication_ids(scrub(finding['content']))
    subject['question'] = 'Assess the saved behavior and its applicability for this task. ' + subject['question']
    subject['rubric'] = {**subject['rubric'],
                         'complete': ('Judge the reusable finding only. Require scope, behavior, mechanism and '
                                      'relevant exceptions. For an explicitly requested saved value require '
                                      'the value and scope. Do not require user-answer examples or inline citations. '
                                      'Verify claims against the selected lines.')}
    files = {f['path']: f for f in subject['current_sources']}
    subject['observed_current_evidence'] = [
        {'path': name, 'sha256': files[name]['sha256'], 'start': start, 'end': end,
         'content': '\n'.join(files[name]['content'].splitlines()[start - 1:end])}
        for name, start, end in sorted({(s['path'], s['start'], s['end']) for s in finding['spans']})]
    subject['evidence_limit'] = 'Only current lines selected by the writer before storage support the finding.'
    subject.update(collect_tool_receipts([], {k: v['sha256'] for k, v in files.items()}))
    subject['output'] = {**subject['output'], 'format': 'free_text'}
    subject['output'].pop('ordered_results', None)
    subject['output'].pop('result_position', None)
    subject['output_instruction'] = instruction(subject['output'])
    subject.update(answer_sha256=hashlib.sha256(subject['answer'].encode()).hexdigest(),
                   question_sha256=hashlib.sha256(subject['question'].encode()).hexdigest(),
                   label_sha256=digest(subject['rubric']),
                   output_sha256=digest({k: subject[k] for k in ('output', 'output_instruction')}),
                   tool_receipts_sha256=receipt_digest({k: subject[k] for k in ('tool_receipts', 'tool_receipt_limits')}))


def mask(run_dir, output_dir, *, saved_findings=False):
    run, manifest, rows = _load(run_dir)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=False)
    public, private = [], []
    findings = {}
    if saved_findings:
        evaluate_mechanisms(Path(run_dir), manifest, rows, findings=findings)
    for row in rows:
        if saved_findings and row['id'] not in findings:
            continue
        case = secrets.token_hex(16)
        subject = review_subject(run_dir, run, manifest, row, case)
        if saved_findings:
            _finding_subject(subject, findings[row['id']])
        public.append(subject)
        private.append({"case": case, "id": row["id"], **{key: subject[key] for key in BINDINGS}})
    secrets.SystemRandom().shuffle(public)
    (output / "answers.json").write_text(json.dumps(public, indent=2), encoding="utf-8")
    (output / "private-map.json").write_text(json.dumps(private, indent=2), encoding="utf-8")
    return {"answers": str(output / "answers.json"), "private_map": str(output / "private-map.json")}


def reuse_diagnostics(rows):
    """Report observed mechanisms separately from the strict release gate."""
    writers = [r for r in rows if r["phase"] == "learn"]
    readers = [r for r in rows if r["phase"] == "reuse"]
    # Keep optional wire diagnostics out of authoritative report totals.
    activity = [r["activity"] for r in writers]
    proofs = [r["mechanism_proof"] for r in readers]
    direct = [r for r in readers if r.get("task_scenario") == "useful_hit"]
    return {
        "writers": len(writers),
        "referenced_read": sum(bool(o.get("task_reference_results")) for o in activity),
        "publication_attempted": sum(bool(o.get("task_publish_attempts") or o.get("push_attempts")
                                          or o.get("host_terminal_save_decisions")) for o in activity),
        "publication_attempts_by_route": {
            route: sum(o.get(field, 0) for o in activity)
            for route, field in (("push", "push_attempts"), ("publish", "task_publish_attempts"),
                                 ("host", "host_terminal_save_decisions"))
        },
        "published": sum(r["mechanism_proof"]["publication"] for r in writers),
        "verified_publications_by_route": {
            route: sum(r["mechanism_proof"].get("publication_routes", {}).get(route, 0) for r in writers)
            for route in ("push", "publish", "host")
        },
        "published_passing_writer": sum(bool(r["mechanism_proof"]["publication"] and r["successful"])
                                         for r in writers),
        "passing_without_publication": sum(bool(r["successful"] and not r["mechanism_proof"]["publication"])
                                            for r in writers),
        "host_writer_decisions": sum(bool(o.get("host_terminal_save_decisions")) for o in activity),
        "readers": len(readers),
        "direct_opportunities": len(direct),
        "activation_coverage": activation_coverage(direct),
        "direct_prior_status": dict(Counter(r["mechanism_proof"].get("declared_prior", "undeclared") for r in direct)),
        "direct_hits": sum(r["mechanism_proof"]["hit"] for r in direct),
        "mechanisms": {key: sum(bool(p.get(key)) for p in proofs)
                       for key in ("miss", "hit", "unrelated_hit", "partial_hit", "insufficient", "stale", "useful_reuse")},
        "hit_with_research": sum(p["hit"] and bool(p["research_attempts"]) for p in proofs),
        "hit_with_unresolved_grade": sum(r["mechanism_proof"]["hit"] and r["quality_state"] == "unresolved"
                                         for r in readers),
        "verified_reuse": sum(r["useful_reuse"] for r in readers),
    }


def build_report(run_dir, quality_path):
    run, manifest, rows = _load(run_dir)
    root = Path(run_dir)
    collection = _read(root / "collection.json") if (root / "collection.json").exists() else {}
    native = collection.get("native_evidence") is True
    if native:
        _require(collection.get("protocol_sha256") == run["protocol_sha256"], "Collection binding changed")
        _require(collection.get("preflight_sha256") == _sha(root / "preflight.json"), "Preflight binding changed")
        preflight = _read(root / "preflight.json")
        _require(preflight.get("ok") is True and preflight.get("native_ready") is True
                 and preflight.get("protocol_sha256") == run["protocol_sha256"],
                 "Preflight was not ready for this protocol")
        _require(collection.get("initial_empty_stores") == {arm: True for arm in evaluation_arms(manifest)},
                 "Initial empty store proof missing")
        transitions = collection.get("transitions", [])
        expected_transitions = {}
        for workload in manifest["workloads"]:
            snapshots = {snapshot["id"]: snapshot["files"] for snapshot in workload["snapshots"]}
            for task in workload["tasks"]:
                for arm in evaluation_arms(manifest):
                    expected_transitions[(arm, workload["id"], task["id"])] = (
                        task["snapshot"], digest(snapshots[task["snapshot"]]))
        observed_transitions = {}
        for transition in transitions:
            key = tuple(transition[k] for k in ("arm", "workload", "task"))
            _require(key not in observed_transitions, "Duplicate snapshot transition")
            observed_transitions[key] = (transition["snapshot"], transition["files_sha256"])
        _require(observed_transitions == expected_transitions, "Snapshot transition proof mismatch")
        for row in rows:
            invocation = _read(root / "control" / f'{row["id"]}-invocation.json')
            _require(invocation.get("native_evidence") is True, "Non-native invocation in native collection")
            _require(invocation.get("protocol_sha256") == run["protocol_sha256"],
                     "Invocation protocol changed")
            _require(invocation.get("frozenclient_executable_sha256") == manifest["client"]["sha256"],
                     "Invocation client changed")
        validate_native_receipts(root, run, manifest, rows)
    quality = _read(quality_path)
    _require(set(quality) == {"contract", "protocol_sha256", "policy", "labels", "reviews"}
             and quality["contract"] == QUALITY_CONTRACT and quality["policy"] == review_policy(),
             "Agent quality contract required; bare Boolean grades are not accepted")
    _require(quality.get("protocol_sha256") == run.get("protocol_sha256"), "Protocol binding changed")
    reviews = quality["labels"]
    _require(len({r["id"] for r in reviews}) == len(reviews), "Duplicate quality")
    lookup = {r["id"]: r for r in reviews}
    _require(set(lookup) == {r["id"] for r in rows}, "Missing/unlisted quality")
    _require(len({r["case"] for r in reviews}) == len(reviews), "Duplicate masked case")
    for row in rows:
        review = lookup[row["id"]]
        _require(set(review) == {"id", "case", *BINDINGS}, "Identity bindings only; bare Boolean grades are not accepted")
        for field in BINDINGS:
            expected = row[field]
            if field == "answer_sha256":
                expected = hashlib.sha256(mask_publication_ids(row["text"]).encode()).hexdigest()
            _require(review.get(field) == expected, "Quality binding changed: " + field)
    # A missing review cannot pass. Submitted judgments are replayed against the actual
    # frozen subject, closing the direct-report / changed-packet bypass.
    _require(isinstance(quality["reviews"], list), "Agent reviews must be a list")
    public = []
    if quality["reviews"]:
        public = [review_subject(root, run, manifest, row, lookup[row["id"]]["case"]) for row in rows]
        validate_reviews(public, {"contract": REVIEW_CONTRACT, "reviews": quality["reviews"]})
    subjects = {subject["case"]: subject for subject in public}
    for row in rows:
        case_id = lookup[row["id"]]["case"]
        cases = [next(case for case in review["cases"] if case["case"] == case_id)
                 for review in quality["reviews"]]
        task = next(t for w in manifest["workloads"] if w["id"] == row["workload"]
                    for t in w["tasks"] if t["id"] == row["task"])
        row.update(assess(row["text"], manifest["output"], cases, oracle=task["oracle"]))
        row["receipt_adjudication"] = receipt_adjudication(subjects[case_id], cases) if cases else []
        row["answer_quality_successful"] &= row["state"] == "completed" and row["native_finished"]
        row["successful"] = row["answer_quality_successful"]
    proofs = evaluate_mechanisms(root, manifest, rows)
    writers = {(r["arm"], r["workload"]): r for r in rows if r["task"] == "cold_learning"}
    for row in rows:
        task = next(t for w in manifest["workloads"] if w["id"] == row["workload"]
                    for t in w["tasks"] if t["id"] == row["task"])
        if (row["arm"] in {"main", "colony"} and row["task"] == "useful_hit" and (row.get("initial_lookup")
                                             or row.get("initial_reader_trace", {}).get("fallback"))
                and arm_protocol(manifest, row["arm"])["target"].get("cited_answer_save")):
            row["first_prompt_handoff"] = first_prompt_handoff(
                row, writers.get((row["arm"], row["workload"])), task.get("oracle", {}).get("citations"))
        proof = proofs[row["id"]]
        row["mechanism_proof"] = proof
        field = {"required_publication": "publication", "required_hit": "hit",
                 "required_miss": "miss", "required_stale": "stale",
                 "required_insufficient": "insufficient"}.get(task.get("expected_use"))
        row["expected_use_verified"] = (row["arm"] in {"no_colony", "memory_disabled"} or
            manifest["track"] == "natural" or field is None or proof[field])
        if row["arm"] in {"main", "colony"} and manifest["track"] == "controlled":
            if task.get("expected_use") == "required_hit":
                row["expected_use_verified"] &= (proof["useful_reuse"]
                                                and row["activity"]["research_calls"] == 0)
            if task.get("expected_use") == "required_publication" and task.get("scenario") == "cold_learning":
                row["expected_use_verified"] &= proof["miss"]
        row["successful"] &= row["expected_use_verified"]
    arms = {}
    for arm in evaluation_arms(manifest):
        selected = [r for r in rows if r["arm"] == arm]
        successes = sum(all(r["successful"] for r in selected if r["workload"] == w["id"])
                        for w in manifest["workloads"])
        known = {f: sum(r["known_usage"][f] for r in selected) for f in FIELDS}
        complete = all(r["usage_complete"] and r["native_finished"] and r["state"] == "completed" for r in selected)
        arms[arm] = {"known_usage": known, "total_usage": known if complete else None,
                     "successful_workflows": successes,
                     "gross_tokens_per_successful_workflow": known["gross_tokens"] / successes
                     if complete and successes else None,
                     "unknown_usage_attempts": sum(not r["usage_complete"] for r in selected),
                     "failed_attempts": sum(r["state"] != "completed" or not r["native_finished"]
                                            for r in selected),
                     "phase_known_usage": {phase: {f: sum(r["known_usage"][f] for r in selected
                                                               if r["phase"] == phase)
                                                    for f in FIELDS} for phase in ("learn", "reuse")},
                     "session_seconds_sum": sum(r["seconds"] for r in selected)
                     if all(r["seconds"] is not None for r in selected) else None}
        totals = arms[arm]
        totals["attempts"] = len(selected)
        totals["quality_passes"] = sum(r["answer_quality_successful"] for r in selected)
        totals["claim_diagnostics"] = {field: dict(Counter(r[field] for r in selected))
                                       for field in ("source_claims", "tool_claims", "ordered_result")}
        totals["review_disagreements"] = sum("disagreement" in r["review_agreement"].values() for r in selected)
        totals["worker_memory_calls"] = sum(r["activity"]["memory_calls"] for r in selected)
        totals["memory_enabled"] = arm in {"main", "colony"}
        totals["memory_attempted"] = totals["memory_enabled"] and any(
            r["activity"]["memory_calls"] or r["activity"]["host_lookup_attempts"]
            or r["activity"].get("host_terminal_save_decisions") for r in selected)
    adoption = arms["colony"]["memory_attempted"]
    policy_compliant = all((r["arm"] != "no_colony" or r["activity"]["colony_calls"] == 0) and
                          r["activity"]["unapproved_calls"] == 0 and
                          r["activity"]["research_calls"] <= manifest.get("research", {}).get("max_calls", 6)
                          for r in rows)
    for row in rows:
        row["useful_reuse"] = (native and row["arm"] in {"main", "colony"} and row["phase"] == "reuse"
            and row["successful"] and proofs[row["id"]]["useful_reuse"]
            and any(prior["id"] == proofs[row["id"]].get("published_attempt")
                    and prior["successful"] for prior in rows)
            and row["activity"]["research_calls"] == 0
            and row["activity"]["unapproved_calls"] == 0)
    for arm, totals in arms.items():
        totals["verified_reuse_count"] = sum(r["useful_reuse"] for r in rows if r["arm"] == arm)
        if arm in {"main", "colony"}:
            arms[arm]["reuse_diagnostics"] = reuse_diagnostics([r for r in rows if r["arm"] == arm])
    useful_reuse = bool(arms["colony"]["verified_reuse_count"])
    answer_quality_complete = all(r["answer_quality_successful"] for r in rows)
    # Natural runs impose no controlled mechanism expectations. Do not report a
    # vacuous mechanism pass when the agent was free to bypass memory entirely.
    mechanism_complete = (all(r["expected_use_verified"] for r in rows)
                          if manifest["track"] == "controlled" else None)
    quality_complete = all(r["successful"] for r in rows)
    usage_complete = all(arms[a]["total_usage"] is not None for a in evaluation_arms(manifest))
    controlled_pass = (native and collection.get("status") == "complete"
        and manifest["track"] == "controlled" and quality_complete and usage_complete
        and adoption and policy_compliant and all(r["expected_use_verified"] for r in rows))
    reduction = None
    if (native and collection.get("status") == "complete"
            and quality_complete and usage_complete and policy_compliant):
        reduction = {}
        for field in ("gross_tokens", "uncached_input_plus_output"):
            baseline = arms["no_colony"]["total_usage"][field]
            reduction[field] = 1 - arms["colony"]["total_usage"][field] / baseline if baseline else None
    comparisons = {}
    same_runtime = (four_arm(manifest) and bool(manifest["target"].get("runtime_hashes"))
                    and manifest["target"]["runtime_hashes"] == manifest["main_target"].get("runtime_hashes"))
    if "main_target" in manifest:
        contrasts = [("candidate_vs_main", "main", "colony"),
                     ("candidate_vs_no_colony", "no_colony", "colony"),
                     ("main_vs_no_colony", "no_colony", "main")]
        if four_arm(manifest):
            contrasts.extend([
                ("candidate_vs_memory_disabled", "memory_disabled", "colony"),
                ("main_vs_memory_disabled", "memory_disabled", "main"),
                ("memory_disabled_vs_no_colony", "no_colony", "memory_disabled"),
            ])
        for name, baseline, candidate in contrasts:
            selected = [r for r in rows if r["arm"] in {baseline, candidate}]
            strict = (native and collection.get("status") == "complete"
                      and all(r["successful"] and r["usage_complete"] for r in selected)
                      and all(r["activity"]["unapproved_calls"] == 0
                              and r["activity"]["research_calls"] <= manifest["research"]["max_calls"]
                              and (r["arm"] != "no_colony" or r["activity"]["colony_calls"] == 0)
                              for r in selected))
            left, right = arms[baseline]["total_usage"], arms[candidate]["total_usage"]
            complete = left is not None and right is not None
            base = left["gross_tokens"] if complete else None
            actual = right["gross_tokens"] if complete else None
            memory_test = name == "candidate_vs_memory_disabled"
            efficiency_pass = strict and complete and actual < base
            negative_control = same_runtime and name == "candidate_vs_main"
            informational = negative_control or (name != "candidate_vs_main" and not memory_test)
            memory = accuracy.memory_decision(rows, efficiency_pass) if memory_test else {}
            comparisons[name] = {"baseline": baseline, "candidate": candidate,
                "paired_quality": accuracy.paired_quality(rows, baseline, candidate),
                "identical_runtime_control": negative_control,
                "efficiency_pass": efficiency_pass,
                "informational": informational,
                "quality_qualified": strict,
                "gross_token_difference": actual - base if complete else None,
                "uncached_token_difference": (right["uncached_input_plus_output"]
                                              - left["uncached_input_plus_output"] if complete else None),
                **(memory or {"memory_reuse_with_savings": None}),
                "descriptive_gross_reduction": 1 - actual / base if base else None,
                "qualified_gross_reduction": 1 - actual / base if strict and base else None,
                "acceptance_pass": (memory["memory_reuse_with_savings"] if memory_test
                                    else efficiency_pass and not informational)}
        primary = comparisons["candidate_vs_main"]
        reduction = ({"gross_tokens": primary["qualified_gross_reduction"],
                      "uncached_input_plus_output": 1 - arms["colony"]["known_usage"]["uncached_input_plus_output"]
                      / arms["main"]["known_usage"]["uncached_input_plus_output"]
                      if arms["main"]["known_usage"]["uncached_input_plus_output"] else None}
                     if primary["quality_qualified"] else None)
    pairs = matched_task_usage(rows, FIELDS)
    result = {"contract": CONTRACT, "protocol_sha256": run["protocol_sha256"],
              "evaluation_scope": accuracy.scope(manifest, rows, public),
              'adapter_selection': {arm: ('none' if arm == 'no_colony' else
                    arm_protocol(manifest, arm).get('target', {}).get('adapter', 'ordinary')) for arm in evaluation_arms(manifest)},
              'task_adapter_observations': {arm: {
                  key: sum(r['activity'][key] for r in rows if r['arm'] == arm)
                  for key in ('task_adapter_calls', 'task_read_attempts', 'task_publish_attempts', 'task_reference_results')
              } for arm in evaluation_arms(manifest)},
              'research_accounting': {arm: {
                  key: sum(r['activity'][key] for r in rows if r['arm'] == arm)
                  for key in ('research_calls', 'research_admitted', 'research_denied',
                              'research_succeeded', 'research_failed', 'research_receipt_calls',
                              'research_unresolved_units', 'startup_research_units', 'physical_mcp_calls',
                              'research_tool_calls')
              } for arm in evaluation_arms(manifest)},
              "inventory_outcomes": {arm: dict(Counter(r['activity']['host_inventory_outcome'] for r in rows
                                        if r['arm'] == arm and 'host_inventory_outcome' in r['activity']))
                                     for arm in evaluation_arms(manifest)},
              "terminal_publications": {arm: dict(Counter(r['terminal_publication']['outcome'] for r in rows
                                              if r['arm'] == arm and 'terminal_publication' in r))
                                        for arm in evaluation_arms(manifest)},
              "output": manifest["output"], "arms": arms, "attempts": rows,
              "matched_task_usage": pairs, "matched_usage_totals": matched_totals(pairs, FIELDS),
              "comparisons": comparisons,
              "primary_comparison": comparisons.get("candidate_vs_main"),
              "memory_comparison": comparisons.get("candidate_vs_memory_disabled"),
              "holdout_catalog_sha256": manifest.get("holdout_catalog_sha256"),
              "quality_policy": review_policy(), "quality_reviews": quality["reviews"],
              "quality_artifact_sha256": digest(quality),
              "unresolved_quality_attempts": sum(r["quality_state"] == "unresolved" for r in rows),
              "certifying": False, "supported_product_win": "not_established", "billing": None,
              "native_evidence": native, "harness_complete": True, "quality_complete": quality_complete,
              "answer_quality_complete": answer_quality_complete,
              "task_completion_complete": all(r["quality_obligations"]["complete"] == "passed" for r in rows),
              "correctness_complete": all(r["quality_obligations"]["correct"] == "passed"
                                          and r["ordered_result"] in {"matched", "not_requested"} for r in rows),
              "grounding_complete": all(r["quality_obligations"]["grounded"] == "passed" for r in rows),
              "mechanism_complete": mechanism_complete, "workflow_success": quality_complete,
              "controlled_mechanism_pass": controlled_pass,
              "adoption": adoption, "adoption_context": manifest["track"],
              "natural_adoption_observed": (bool(arms["colony"]["worker_memory_calls"])
                                            if manifest["track"] == "natural" else None),
              "host_lookup": {arm: {k: sum(r["activity"].get(k, 0) for r in rows if r["arm"] == arm)
                                    for k in ("host_lookup_attempts", "host_lookup_delivered", "host_lookup_input_bytes")}
                              for arm in evaluation_arms(manifest)},
              "colony_attempts_using_mcp": sum(r["activity"]["colony_calls"] > 0 for r in rows if r["arm"] == "colony"),
              "useful_reuse": useful_reuse,
              "tool_policy_compliant": policy_compliant, "observed_token_reduction": reduction,
              "observed_reduction_not_confidence": True,
              "limitations": ["All learning, failures and agent messages are charged.",
                              "Prompt caching is not Colony memory reuse.",
                              "Memory attempts include misses. Only successful source-bound handoffs count as verified reuse.",
                               "Tool arguments, outcomes and answers may reveal treatment despite masking.",
                               "Only candidate versus memory_disabled holds the candidate runtime fixed.",
                              "Unknown usage is not zero; no hypothetical future amortization.",
                              "Native receipts are declared counterproof, not cryptographic attestation.",
                              "Setup guidance is delivered manually; native loader fidelity is unverified.",
                              "Semantic correctness and grounding are fallible independent agent judgments, not deterministic proofs.",
                              "Reviewer configuration and context separation are declared, not attested.",
                              "No-Colony initial empty-store proof means no memory configured."]}
    return result


def activation_coverage(direct):
    """Separate missing opportunities, bypassed retrieval and unsuccessful search."""
    ready = [r for r in direct if r["mechanism_proof"].get("declared_prior") == "current"]
    attempted = [r for r in ready if r["activity"].get("host_lookup_attempts")
                 or r["activity"].get("memory_calls")]
    return {
        "current": len(ready),
        "initial_outcomes": dict(Counter(r.get("lookup_outcome", "not_configured") for r in ready)),
        "attempted": len(attempted),
        "status": "no_current_prior" if not ready else "activated" if attempted else "activation_failure",
        "hits_per_attempt": (sum(bool(r["mechanism_proof"]["hit"]) for r in attempted) / len(attempted)
                             if attempted else None),
    }


def report(run_dir, quality_path, output_path):
    result = build_report(run_dir, quality_path)
    path = Path(output_path)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    return result
