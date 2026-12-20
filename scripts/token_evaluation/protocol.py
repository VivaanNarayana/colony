"""Frozen, bounded evaluation contracts. This module never starts a model."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .output import uses_host_schema, validate_output
from .rubrics import DIMENSIONS

CONTRACT = "colony.token-evaluation/54"
ARMS = ("no_colony", "colony")
THREE_ARMS = ("no_colony", "main", "colony")
FOUR_ARMS = ("no_colony", "memory_disabled", "main", "colony")


def four_arm(manifest):
    return (manifest.get("target", {}).get("adapter") == "task"
            and isinstance(manifest.get("main_target"), dict)
            and manifest["main_target"].get("adapter") == "task")


def evaluation_arms(manifest):
    if four_arm(manifest):
        return FOUR_ARMS
    return THREE_ARMS if "main_target" in manifest else ARMS


def arm_protocol(manifest, arm):
    """Use one frozen client/workload policy and the selected runtime only."""
    if arm == "memory_disabled":
        require(four_arm(manifest), "Memory-disabled control requires matched task adapters")
        return {**manifest, "memory_disabled": True}
    return {**manifest, "target": manifest["main_target"]} if arm == "main" else manifest


def arm_order(manifest, workload_index, task_index):
    arms = evaluation_arms(manifest)
    offset = workload_index + task_index + manifest.get("arm_order_offset", 0)
    if len(arms) == 4:
        # Williams design. Across the four offsets each arm appears in each
        # position once and follows every other arm once within a task.
        return tuple(arms[(offset + step) % 4] for step in (0, 1, 3, 2))
    offset %= len(arms)
    return arms[offset:] + arms[:offset]


def cohort_root(root, arm):
    return root / "cohorts" / arm if arm in {"main", "memory_disabled"} else root


ATTEMPT_ID_PATTERN = r"[a-zA-Z0-9_-]{1,128}"
SCENARIOS = {"cold_learning", "useful_hit", "miss", "stale", "insufficient", "direct_read"}
USES = {"optional", "required_publication", "required_hit", "required_miss", "required_stale", "required_insufficient"}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def validate_contract(manifest):
    require(isinstance(manifest, dict) and manifest.get("contract") == CONTRACT,
            "Unsupported evaluation contract; use the original pinned collector for historical protocols")
    validate_output(manifest.get("output"))
    from .quality import review_policy
    require(manifest.get("quality_review") == review_policy(), "Frozen agent review policy required")


def collector_hashes():
    collector = Path(__file__).resolve().parent
    files = [*sorted(collector.glob("*.py")), collector.parent / "token_evaluation.py",
             collector.parent / "native_host_trace.py", *sorted(collector.glob("*.schema.json"))]
    return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}


def verify_active_collector(manifest):
    """Require the complete active implementation, not a partial or other export's pins."""
    validate_contract(manifest)
    collector = manifest.get("collector")
    require(isinstance(collector, dict) and collector.get("files") == collector_hashes(),
            "Pin the complete active collector with matching source hashes")
    for key, label in (("target", "candidate"), ("main_target", "main")):
        target = manifest.get(key, {})
        if not isinstance(target, dict) or target.get("prepared_read_guidance") is not True:
            continue
        # The collector renders prompts. Match the actual helper bytes for both interpreters.
        from colony import recall, task_mcp, task_source
        helpers = [task_source, recall, task_mcp]
        if target.get("initial_inventory_read"):
            from colony import task_inventory
            helpers.append(task_inventory)
        hashes = target.get("runtime_hashes")
        require(isinstance(hashes, dict) and all(
            hashes.get(f"colony/{Path(module.__file__).name}") == hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
            for module in helpers),
                f"Prepared prompt implementation differs from the pinned {label}")


def attempt_id(workload, task, arm):
    """Bounded identifier from an unambiguous tuple, independent of display-name length."""
    require(all(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value)
                for value in (workload, task)) and arm in FOUR_ARMS, "Invalid attempt components")
    return "attempt-" + digest([workload, task, arm])


def planned_attempt_ids(manifest):
    """Check the entire schedule before collection can create or launch a session."""
    plan, identifiers = {}, set()
    for workload in manifest["workloads"]:
        for task in workload["tasks"]:
            for arm in evaluation_arms(manifest):
                key = (workload["id"], task["id"], arm)
                identity = attempt_id(*key)
                require(isinstance(identity, str) and re.fullmatch(ATTEMPT_ID_PATTERN, identity),
                        "Invalid generated attempt identity")
                require(key not in plan and identity not in identifiers, "Duplicate generated attempt identity")
                plan[key] = identity
                identifiers.add(identity)
    return plan


def relative(value):
    require(isinstance(value, str) and value and "\\" not in value and ":" not in value, "Invalid fixture path")
    p = Path(value)
    require(not p.is_absolute() and all(x not in {".", ".."} and not x.startswith(".") for x in value.split("/")), "Unsafe fixture path")
    require(p.name not in {"AGENTS.md", "AGENTS.override.md", "auth.json", "identity.json", "issuer.pem"}, "Control file cannot be research input")
    return value


def _text(value, name):
    require(isinstance(value, str) and 0 < len(value) <= 4000 and not any(ord(c) < 32 and c not in "\n\t" for c in value), "Invalid " + name)


def _flags(args, allowed):
    require(isinstance(args, list) and all(isinstance(x, str) for x in args), "Arguments must be a string list")
    i = 0
    seen = set()
    while i < len(args):
        flag = args[i]
        require(flag in allowed, "Unsupported target option: " + flag)
        require(flag not in seen, "Duplicate target option: " + flag)
        seen.add(flag)
        if allowed[flag]:
            require(i + 1 < len(args) and not args[i + 1].startswith("--"), "Missing target option value")
            i += 1
        i += 1


def validate_evidence_policy(oracle, files):
    """Freeze support obligations separately from a bounded absence claim."""
    require(isinstance(oracle, dict), "Freeze an evidence oracle")
    policy = oracle.get("evidence_policy")
    require(isinstance(policy, dict), "Freeze explicit task evidence policy")
    kind = policy.get("kind")
    facts = oracle.get("facts", {})
    require(isinstance(facts, dict), "Freeze typed evidence facts")
    if "answerable" in facts:
        require(type(facts["answerable"]) is bool, "Answerability must be explicit Boolean")
    citations = oracle.get("citations")
    require(isinstance(citations, list), "Freeze source spans")
    if kind == "support":
        require(set(policy) == {"kind"} and citations, "Support requires source spans")
        require(oracle.get("facts", {}).get("answerable") is not False,
                "Unanswerable facts require scoped absence evidence")
    elif kind == "scoped_absence":
        scope = policy.get("scope")
        require(set(policy) == {"kind", "scope"}
                and isinstance(scope, list) and scope
                and all(isinstance(name, str) for name in scope)
                and len(scope) == len(set(scope)) and set(scope) == set(files),
                "Absence scope must name every distinct frozen source file")
        require(not citations and oracle.get("facts", {}).get("answerable") is False,
                "Scoped absence requires unanswerable facts and no support spans")
    else:
        raise ValueError("Unknown task evidence policy")
    for citation in citations:
        require(isinstance(citation, dict) and citation.get("path") in files
                and type(citation.get("start")) is int and type(citation.get("end")) is int
                and 1 <= citation["start"] <= citation["end"], "Invalid required source span")
    return policy


def validate_comparison(manifest):
    require("memory_disabled" not in manifest, "Control is derived from the candidate")
    candidate = manifest["target"]
    baseline = manifest.get("main_target")
    matched = manifest.get("match_current_main", False)
    if "match_current_main" in manifest:
        require(matched is True and isinstance(baseline, dict),
                "Current main requires a main comparison")
        require(candidate.get("verified_evidence_guidance") is True
                and candidate.get("terminal_writer") == "inline"
                and all(candidate.get(key) is True for key in (
                    "cited_answer_save", "initial_reader_trace", "compact_initial_lookup", "trace_answer_guidance")),
                "Current main requires verified reader traces and inline cited answers")
    response_options = {"single_final_response", "verified_reader_response"}
    selected = response_options.intersection(candidate)
    require(len(selected) <= 1, "Choose only one response option")
    for option in selected:
        require(matched and candidate[option] is True, "Response options require matched current main")
    modifiers = {"cited_reader_schedule", "scoped_lookup_returns"}
    for option in modifiers.intersection(candidate):
        require(candidate[option] is True and candidate.get("verified_reader_response") is True,
                "Reader modifiers require verified reader response")
    if baseline is None:
        return
    if four_arm(manifest):
        # All host behavior is a shared treatment. Only the installed product may vary.
        pins = {"revision", "python", "runtime_hashes"}
        require({k: v for k, v in candidate.items() if k not in pins}
                == {k: v for k, v in baseline.items() if k not in pins},
                "Four-arm comparison requires matching main settings")
        return
    require(isinstance(baseline, dict) and not matched
            and (response_options | modifiers).isdisjoint(baseline)
            and not any("initial_inventory_read" in target for target in (candidate, baseline)),
            "Inventory and response options require matching main task adapters")


def catalog_fingerprints(workloads):
    """Persist comparison keys without embedding earlier questions or file paths."""
    require(isinstance(workloads, list) and bool(workloads), "Empty exclusion catalog")

    def entries(workloads):
        for workload in workloads:
            yield ("workload", workload["id"].casefold())
            for task in workload["tasks"]:
                yield ("question", " ".join(task["question"].casefold().split()))
            for snapshot in workload["snapshots"]:
                for fingerprint in snapshot["files"].values():
                    yield ("source", fingerprint)

    return sorted({digest(entry) for entry in entries(workloads)})


def validate_holdout(manifest):
    """Reject known development material. Prior exposure still requires human disclosure."""
    if "holdout_catalog_sha256" not in manifest:
        require("excluded_catalogs" not in manifest, "Exclusions require holdout mode")
        return
    require(four_arm(manifest) and re.fullmatch("[a-f0-9]{64}", manifest["holdout_catalog_sha256"]),
            "Holdout evaluation requires a frozen four-arm catalog")
    fixtures = Path(__file__).resolve().parents[2] / "tests/token_evaluations/fixtures"

    proposed = set(catalog_fingerprints(manifest["workloads"]))
    prior = manifest.get("excluded_catalogs", {})
    require(isinstance(prior, dict) and (prior or "excluded_catalogs" not in manifest), "Invalid exclusions")
    for sha, keys in prior.items():
        require(re.fullmatch("[a-f0-9]{64}", sha) and isinstance(keys, list) and keys
                and all(re.fullmatch("[a-f0-9]{64}", key) for key in keys), "Invalid exclusion fingerprints")
        require(sha != manifest["holdout_catalog_sha256"] and proposed.isdisjoint(keys),
                "Holdout overlaps a previously exposed catalog")
    for name in ("catalog.json", "task-adapter-catalog.json", "generalization-catalog.json"):
        known = json.loads((fixtures / name).read_bytes())
        require(proposed.isdisjoint(catalog_fingerprints(known["workloads"])),
                "Holdout overlaps a public workload, question or source file")


def _validate_manifest(manifest):
    verify_active_collector(manifest)
    offset = manifest.get("arm_order_offset", 0)
    require(type(offset) is int and 0 <= offset < len(evaluation_arms(manifest)), "Invalid arm order offset")
    require(manifest.get("track") in {"natural", "controlled"}, "Unknown evaluation track")
    for key in ("target", "client", "limits", "research", "output"):
        require(isinstance(manifest.get(key), dict), "Missing " + key)
    validate_comparison(manifest)
    client = manifest["client"]
    for target in ([manifest["target"], manifest["main_target"]] if "main_target" in manifest else [manifest["target"]]):
        require(isinstance(target, dict), "Invalid target runtime")
        if "disable_answer_guidance" in target:
            require(target["disable_answer_guidance"] is True and target.get("compact_initial_lookup")
                    and target.get("prepared_read_guidance") and target.get("initial_source_read"),
                    "Answer guidance ablation requires a prepared compact lookup")
        if "trace_answer_guidance" in target:
            require(target["trace_answer_guidance"] is True and target.get("adapter") == "task",
                    "Independent trace guidance requires the task adapter")
        if "cited_answer_save" in target:
            require(target["cited_answer_save"] is True and target.get("terminal_writer") == "inline"
                    and not target.get("legacy_terminal_prompt") and not target.get("indexed_terminal_save"),
                    "Cited-answer save requires the scoped inline terminal writer")
        if "indexed_terminal_save" in target:
            require(target["indexed_terminal_save"] is True and "terminal_writer" in target
                    and not target.get("legacy_terminal_prompt"), "Indexed save requires the scoped terminal writer")
        if "legacy_terminal_prompt" in target:
            require(target["legacy_terminal_prompt"] is True and "terminal_writer" in target,
                    "Legacy prompt comparison requires a terminal writer")
        if "terminal_writer" in target:
            require(target["terminal_writer"] in ("inline", "tool") and target.get("initial_caller_trace") is True
                    and target.get("adapter") == "task" and not target.get("mcp_args")
                    and uses_host_schema(manifest["output"])
                    and manifest["output"].get("answer_policy") == "last_agent_message",
                    "Terminal writer requires an unbudgeted task caller trace and final JSON answer")
        if "prepared_read_guidance" in target:
            require(target["prepared_read_guidance"] is True
                    and (target.get("initial_source_read") or target.get("initial_reader_trace")),
                    "Prepared guidance requires source or reader preparation")
        if "verified_evidence_guidance" in target:
            require(target["verified_evidence_guidance"] is True
                    and target.get("initial_inventory_read") is True,
                    "Verified evidence guidance requires inventory preparation")
        if "initial_inventory_read" in target:
            require(target["initial_inventory_read"] is True
                    and target.get("initial_source_read") and target.get("prepared_read_guidance")
                    and target.get("initial_lookup"), "Inventory preparation requires guided task sources and lookup")
        if "initial_source_read" in target:
            require(target["initial_source_read"] is True and target.get("startup_file_list") is True
                    and not target.get("mcp_args"), "Source preparation requires unbudgeted task startup")
        if "initial_reader_trace" in target:
            require(target["initial_reader_trace"] is True and target.get("initial_lookup") is True
                    and target.get("startup_file_list") is True and not target.get("mcp_args"),
                    "Reader traces require unbudgeted task startup and initial lookup")
        if "compact_initial_lookup" in target:
            require(target["compact_initial_lookup"] is True and target.get("initial_lookup") is True,
                    "Compact delivery requires initial lookup")
        if "initial_lookup" in target:
            require(target["initial_lookup"] is True and target.get("adapter") == "task",
                    "Initial lookup requires the task adapter")
        if "initial_caller_trace" in target:
            require(target["initial_caller_trace"] is True and target.get("startup_file_list") is True,
                    "Host caller trace requires startup file lists")
        if "startup_file_list" in target:
            require(target["startup_file_list"] is True and target.get("adapter") == "task",
                    "Startup file list requires the selected task adapter")
        require(target.get("adapter") in {"ordinary", "task"}, "Explicit target adapter required")
        if target["adapter"] == "task":
            require(manifest["track"] == "natural", "Task adapter currently requires natural adoption")
        require(re.fullmatch(r"[a-f0-9]{40}", target.get("revision", "")), "Pin a full target revision")
        require(Path(target.get("python", "")).is_absolute(), "Target Python must be absolute")
        hashes = target.get("runtime_hashes")
        require(isinstance(hashes, dict) and hashes, "Pin target runtime hashes")
        for name, value in hashes.items():
            relative(name)
            require(name.endswith(".py") and re.fullmatch(r"[a-f0-9]{64}", value), "Invalid runtime fingerprint")
        budget_flags = {"--context-budget": True, "--context-encoding": True, "--evidence-files": False, "--compact": False}
        _flags(target.get("mcp_args", []), budget_flags)
        if target["adapter"] == "task":
            _flags(target.get("mcp_args", []), {"--context-budget": True, "--context-encoding": True})
        _flags(target.get("setup_args", []), {"--context-budget": True, "--context-encoding": True})
        def context_options(args):
            return {args[i]: args[i + 1] for i in range(len(args)) if args[i] in {"--context-budget", "--context-encoding"}}
        require(context_options(target.get("mcp_args", [])) == context_options(target.get("setup_args", [])),
                "Setup and MCP context options must match")
        _flags(target.get("server_args", []), {"--models": True, "--max-age": True})
    require(Path(client.get("executable", "")).is_absolute() and re.fullmatch(r"[a-f0-9]{64}", client.get("sha256", "")), "Pin native client executable")
    for key in ("model", "version", "effort"):
        _text(client.get(key), "client " + key)
    require(client["effort"] in {"minimal", "low", "medium", "high", "xhigh"}, "Unsupported effort")
    limits = manifest["limits"]
    for key in ("max_attempts", "session_seconds", "wall_seconds", "gross_token_stop", "disk_bytes", "min_free_bytes"):
        require(type(limits.get(key)) is int and limits[key] > 0, "Positive integer limit required: " + key)
    require(limits.get("retries") == 0 and type(limits["retries"]) is int, "Retries must be disabled")
    require(limits["max_attempts"] <= 128 and limits["session_seconds"] <= 300 and limits["wall_seconds"] <= 7200, "Evaluation bounds too large")
    require(type(manifest["research"].get("max_calls")) is int and 1 <= manifest["research"]["max_calls"] <= 12, "Bound research calls")
    require(manifest["output"].get("answer_policy") in {"last_agent_message", "all_agent_messages"}, "Freeze answer extraction")
    require(manifest["output"].get("format") in {"json", "free_text"}, "Freeze output contract")
    workloads = manifest.get("workloads")
    require(isinstance(workloads, list) and 0 < len(workloads) <= 16, "Use bounded workloads")
    ids = set()
    tasks_total = 0
    for workload in workloads:
        ident = workload.get("id", "")
        require(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", ident) and ident not in ids, "Duplicate/invalid workload")
        ids.add(ident)
        require(Path(workload.get("source_root", "")).is_absolute(), "Source roots must be absolute")
        snapshots = workload.get("snapshots")
        require(isinstance(snapshots, list) and snapshots, "Freeze source snapshots")
        snapshot_ids = set()
        for snapshot in snapshots:
            sid = snapshot.get("id", "")
            require(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", sid) and sid not in snapshot_ids, "Duplicate/invalid snapshot")
            snapshot_ids.add(sid)
            require(isinstance(snapshot.get("files"), dict) and snapshot["files"], "Missing frozen source files")
            for name, value in snapshot["files"].items():
                relative(name)
                require(re.fullmatch(r"[a-f0-9]{64}", value), "Invalid source fingerprint")
        tasks = workload.get("tasks")
        require(isinstance(tasks, list) and tasks and tasks[0].get("phase") == "learn", "First task must count learning")
        require(tasks[0].get("snapshot") == snapshots[0]["id"], "First task must use initial source snapshot")
        task_ids = set()
        learning = {}
        phases = []
        for task in tasks:
            tid = task.get("id", "")
            require(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tid) and tid not in task_ids, "Duplicate/invalid task")
            task_ids.add(tid)
            require(task.get("phase") in {"learn", "reuse"} and task.get("scenario") in SCENARIOS, "Unknown task phase/scenario")
            phases.append(task["phase"])
            require(task.get("snapshot") in snapshot_ids and task.get("expected_use") in USES, "Missing task source/use expectation")
            if manifest["track"] == "natural":
                require(task["expected_use"] == "optional", "Natural adoption cannot force memory calls")
            _text(task.get("question"), "task question")
            if "host_intent" in task:
                intent = task["host_intent"]
                require(isinstance(intent, dict) and set(intent) <= {"direct_path", "remember"},
                        "Invalid trusted host intent")
                if "remember" in intent:
                    require(type(intent["remember"]) is bool, "Remember intent must be Boolean")
                    require(not intent["remember"] or "remember" in task["question"].lower(),
                            "Remember intent requires an explicit public request")
                if "direct_path" in intent:
                    path = relative(intent["direct_path"])
                    require(path in task["question"], "Direct path must be explicit in the public question")
            require(isinstance(task.get("oracle"), dict) and isinstance(task.get("rubric"), dict), "Freeze independent quality oracle/rubric")
            oracle = task["oracle"]
            require(isinstance(oracle.get("facts"), dict) and oracle["facts"],
                    "Freeze nonempty independent facts")
            if manifest["output"].get("ordered_results"):
                from .accuracy import expected_results
                expected_results(oracle)
            require(oracle.get("unsupported_claims_fail") is True
                    and oracle.get("stale_snapshot_fails") is True,
                    "Unsupported claims and stale evidence must fail")
            require(set(task["rubric"]) == set(DIMENSIONS), "Freeze separate completion, correctness and grounding rubrics")
            for field in DIMENSIONS:
                _text(task["rubric"].get(field), "task " + field + " rubric")
            citations = oracle.get("citations")
            snapshot = next(s for s in snapshots if s["id"] == task["snapshot"])
            if task.get("host_intent", {}).get("direct_path"):
                require(task["host_intent"]["direct_path"] in snapshot["files"], "Unknown direct source path")
            policy = validate_evidence_policy(oracle, snapshot["files"])
            if "research_hints" in task:
                hints = task["research_hints"]
                require(task["expected_use"] == "optional"
                        and isinstance(hints, list) and hints
                        and all(isinstance(name, str) and name in snapshot["files"] for name in hints)
                        and len(hints) == len(set(hints)),
                        "Optional research hints must name distinct frozen source files")
            if "publication_sources" in task:
                sources = task["publication_sources"]
                require(task["phase"] == "learn" and isinstance(sources, list) and sources
                        and len(sources) == len(set(sources))
                        and set(sources) == (set(policy["scope"]) if policy["kind"] == "scoped_absence"
                                             else {c["path"] for c in citations}),
                        "Learning publication sources must match its oracle")
            if "memory_from" in task or "memory_query" in task:
                require(task["phase"] == "reuse" and task.get("memory_from") in learning,
                        "Memory must bind an earlier declared learning step")
                require(task.get("memory_query") == learning[task["memory_from"]]["question"],
                        "Memory lookup must match the declared learning question")
            if manifest["track"] == "controlled":
                if task["expected_use"] in {"required_hit", "required_stale", "required_insufficient"}:
                    require("memory_from" in task and "memory_query" in task, "Controlled reuse needs declared memory binding")
                if task["expected_use"] == "required_publication":
                    require("publication_sources" in task, "Controlled publication needs declared source scope")
            if task["phase"] == "learn":
                learning[tid] = task
        require(phases == sorted(phases) and "reuse" in phases, "Freeze finite learn-then-reuse horizon")
        tasks_total += len(tasks)
    if "main_target" in manifest:
        require(tasks_total * len(evaluation_arms(manifest)) == limits["max_attempts"],
                "Attempt budget must exactly match the arm schedule")
    else:
        require(tasks_total * 2 <= limits["max_attempts"], "Attempt budget cannot complete the paired schedule")
    validate_holdout(manifest)
    planned_attempt_ids(manifest)
    # JSON round-trip rejects hidden non-serializable inputs/nonfinite numbers.
    json.dumps(manifest, allow_nan=False)
    return manifest


def validate_manifest(manifest):
    try:
        return _validate_manifest(manifest)
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("Malformed evaluation manifest") from exc


def validate_authorization(value, run):
    protocol = run["protocol"]
    expected = {"protocol_sha256": run["protocol_sha256"],
                "revision": protocol["target"]["revision"],
                "model": protocol["client"]["model"], "limits": protocol["limits"]}
    if "main_target" in protocol:
        expected["main_revision"] = protocol["main_target"]["revision"]
    require(isinstance(value, dict) and all(value.get(k) == v for k, v in expected.items()),
            "Authorization does not bind exact protocol, target, model and limits")
    intent = value.get("owner_intent")
    require(isinstance(intent, str) and bool(intent.strip()) and len(intent) <= 4000,
            "Explicit written owner intent is required")
    return value
