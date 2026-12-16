"""Explicit developer commands; preparing or reporting never starts model sessions."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

from .output import OUTPUT_CONTRACT
from .protocol import CONTRACT, collector_hashes, digest, evaluation_arms, validate_manifest
from .quality import CONTRACT as QUALITY_CONTRACT
from .quality import (
    REVIEW_CONTRACT,
    notes_template,
    render_html,
    review_policy,
    review_template,
    validate_notes,
    validate_packet,
    validate_reviews,
)
from .rubrics import split_workload_rubrics


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write(path, value):
    path = Path(path).absolute()
    if os.name == "nt" and path.drive.lower() != "d:":
        raise ValueError("Generated evaluation files must use D storage")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write((json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return str(path)


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          check=True, timeout=30).stdout


def _target(python, repo, revision, mcp_args, setup_args, server_args):
    target_python = str(Path(python).resolve(strict=True))
    target_repo = Path(repo).resolve(strict=True)
    revision = _git(target_repo, "rev-parse", "--verify", revision + "^{commit}").decode().strip()
    names = _git(target_repo, "ls-tree", "-r", "--name-only", revision, "--", "src/colony").decode().splitlines()
    expected = {name.removeprefix("src/"): hashlib.sha256(
        _git(target_repo, "cat-file", "blob", revision + ":" + name)).hexdigest()
        for name in names if name.endswith(".py")}
    code = ("import hashlib,json,pathlib,colony; r=pathlib.Path(colony.__file__).parent; "
            "print(json.dumps({'colony/'+p.relative_to(r).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() "
            "for p in r.rglob('*.py')}))")
    installed = json.loads(subprocess.run([target_python, "-I", "-c", code], capture_output=True,
                                         text=True, check=True, timeout=30).stdout)
    if not expected or installed != expected:
        raise ValueError("Installed target Python sources must exactly match the declared Git revision; use a clean LF export/install")
    return {"revision": revision, "python": target_python, "runtime_hashes": installed,
            "mcp_args": mcp_args, "setup_args": setup_args, "server_args": server_args}


def template(args):
    """Freeze explicit runtime/client/collector pins without launching a native session."""
    holdout = getattr(args, "holdout_catalog", None)
    catalog = holdout or getattr(args, "catalog", None)
    if catalog is None:
        name = 'task-adapter-catalog.json' if 'task' in (args.adapter, args.main_adapter) else 'catalog.json'
        catalog = Path(__file__).resolve().parents[2] / 'tests/token_evaluations/fixtures' / name
    catalog_path = Path(catalog).resolve(strict=True)
    catalog_bytes = catalog_path.read_bytes()
    catalog = json.loads(catalog_bytes)
    target = _target(args.target_python, args.target_repo, args.revision,
                     getattr(args, "mcp_arg", []), getattr(args, "setup_arg", []), getattr(args, "server_arg", []))
    target['adapter'] = args.adapter
    if getattr(args, 'startup_file_list', False):
        target['startup_file_list'] = True
    if getattr(args, 'trace_answer_guidance', False):
        target['trace_answer_guidance'] = True
    compact = getattr(args, 'compact_initial_lookup', None)
    if compact is True or (compact is None and getattr(args, 'initial_lookup', False) and getattr(args, 'cited_answer_save', False)):
        target['compact_initial_lookup'] = True
    if getattr(args, 'disable_answer_guidance', False):
        target['disable_answer_guidance'] = True
    if getattr(args, 'initial_source_read', False):
        target['initial_source_read'] = True
    if getattr(args, 'prepared_read_guidance', None) is True or (
            getattr(args, 'prepared_read_guidance', None) is None and target.get('initial_source_read')):
        target['prepared_read_guidance'] = True
    reader_trace = getattr(args, 'initial_reader_trace', None)
    if reader_trace is True or (reader_trace is None and target.get('compact_initial_lookup')
                                and target.get('startup_file_list') and target.get('trace_answer_guidance')
                                and getattr(args, 'cited_answer_save', False)):
        target['initial_reader_trace'] = True
    if getattr(args, 'cited_answer_save', False):
        target['cited_answer_save'] = True
    if getattr(args, 'terminal_writer', None):
        target['terminal_writer'] = args.terminal_writer
    if getattr(args, 'initial_lookup', False):
        target['initial_lookup'] = True
    if getattr(args, 'initial_caller_trace', False):
        target['initial_caller_trace'] = True
    inventory = getattr(args, "initial_inventory_read", False)
    if inventory:
        target["initial_inventory_read"] = True
    if getattr(args, "verified_evidence_guidance", False):
        target["verified_evidence_guidance"] = True
    match_current = getattr(args, "match_current_main", False)
    match_main = getattr(args, "match_main_preparation", False)
    if getattr(args, "single_final_response", False):
        target["single_final_response"] = True
    if getattr(args, "verified_reader_response", False):
        target["verified_reader_response"] = True
    if getattr(args, "cited_reader_schedule", False):
        target["cited_reader_schedule"] = True
    if getattr(args, "scoped_lookup_returns", False):
        target["scoped_lookup_returns"] = True
    if match_current and (args.paired or match_main):
        raise ValueError("Current main requires a dedicated matched comparison")
    main_flags = [getattr(args, key, None) for key in ("main_target_python", "main_target_repo", "main_revision")]
    if args.paired:
        if match_main or getattr(args, 'main_indexed_terminal_save', False) or getattr(args, 'main_legacy_terminal_prompt', False) or getattr(args, 'main_trace_answer_guidance', False) or getattr(args, 'main_terminal_writer', None) or any(main_flags) or getattr(args, 'main_startup_file_list', False) or getattr(args, 'main_initial_lookup', False):
            raise ValueError("Paired mode cannot also declare main")
        main_target = None
    else:
        if not all(main_flags):
            raise ValueError("Default campaign requires --main-target-python, --main-target-repo and --main-revision; --paired is explicit opt-in")
        main_target = _target(*main_flags, args.main_mcp_arg, args.main_setup_arg, args.main_server_arg)
        if args.main_adapter is None:
            raise ValueError('Explicit --main-adapter required')
        main_target['adapter'] = args.main_adapter
        if getattr(args, 'main_trace_answer_guidance', False):
            main_target['trace_answer_guidance'] = True
        if getattr(args, 'main_indexed_terminal_save', False):
            main_target['indexed_terminal_save'] = True
        if getattr(args, 'main_legacy_terminal_prompt', False):
            main_target['legacy_terminal_prompt'] = True
        if getattr(args, 'main_terminal_writer', None):
            main_target['terminal_writer'] = args.main_terminal_writer
        if getattr(args, 'main_initial_lookup', False):
            main_target['initial_lookup'] = True
        if getattr(args, 'main_startup_file_list', False):
            main_target['startup_file_list'] = True
        if (match_main or match_current) and not args.adapter == args.main_adapter == "task":
            raise ValueError("Matching preparation requires two task adapters")
        if args.adapter == args.main_adapter == "task":
            for key, option in target.items():
                if key not in {"python", "revision", "runtime_hashes"}:
                    main_target.setdefault(key, option)
    executable = str(Path(args.client).resolve(strict=True))
    version = subprocess.run([executable, "--version"], capture_output=True, text=True,
                             check=True, timeout=15).stdout.strip()
    workloads = catalog["workloads"]
    if holdout and args.workload:
        raise ValueError("Run the entire holdout catalog without filtering")
    if args.workload:
        wanted = set(args.workload)
        workloads = [w for w in workloads if w["id"] in wanted]
        if {w["id"] for w in workloads} != wanted:
            raise ValueError("Unknown workload")
    for workload in workloads:
        workload["source_root"] = str((catalog_path.parent / workload["source_root"]).resolve(strict=True))
        if args.track == "natural":
            for task in workload["tasks"]:
                task["expected_use"] = "optional"
    split_workload_rubrics(workloads)
    value = {
        "contract": CONTRACT, "track": args.track, "quality_review": review_policy(),
        "target": target,
        "client": {"executable": executable, "sha256": _sha(executable), "version": version,
                   "model": args.model, "effort": args.effort},
        "collector": {"files": collector_hashes()},
        "limits": {"session_seconds": args.session_seconds, "wall_seconds": args.wall_seconds,
                   "gross_token_stop": args.gross_token_stop, "disk_bytes": args.disk_bytes,
                   "min_free_bytes": args.min_free_bytes, "retries": 0},
        "research": {"max_calls": args.research_calls},
        "output": {"contract": OUTPUT_CONTRACT, "answer_policy": args.answer_policy,
                   "format": args.format},
        "provenance": catalog.get("provenance"), "workloads": workloads,
    }
    ordered = getattr(args, "ordered_results", None)
    if ordered is None:
        ordered = (args.format == "json" and args.answer_policy == "last_agent_message"
                   and all("outputs_in_question_order" in t["oracle"]["facts"]
                           for w in workloads for t in w["tasks"]))
    if ordered:
        value["output"]["ordered_results"] = True
    if getattr(args, "result_position", None):
        value["output"]["result_position"] = args.result_position
    excluded = getattr(args, "exclude_catalog", [])
    if excluded:
        from .protocol import catalog_fingerprints
        if not holdout:
            raise ValueError("Catalog exclusions require --holdout-catalog")
        previous = {}
        for path in excluded:
            raw = Path(path).read_bytes()
            previous[hashlib.sha256(raw).hexdigest()] = catalog_fingerprints(json.loads(raw)["workloads"])
        value["excluded_catalogs"] = previous
    if holdout:
        value["holdout_catalog_sha256"] = hashlib.sha256(catalog_bytes).hexdigest()
    if main_target is not None:
        value["main_target"] = main_target
    value["limits"]["max_attempts"] = len(evaluation_arms(value)) * sum(len(w["tasks"]) for w in workloads)
    if match_current:
        value["match_current_main"] = True
    if args.host_discovery:
        value['host_discovery'] = _read(args.host_discovery)
        from .host_discovery import validate_host_discovery
        validate_host_discovery(value)
    if getattr(args, "arm_order_offset", 0):
        value["arm_order_offset"] = args.arm_order_offset
    validate_manifest(value)
    return {"manifest": _write(args.output, value), "protocol_sha256": digest(value),
            "native_sessions_started": 0}


def quality_template(packet, output, slot=None):
    """Public-only template; never expose private attempt IDs to reviewers."""
    template = review_template(_read(Path(packet) / "answers.json"))
    if slot is not None:
        if slot not in review_policy()["slots"]:
            raise ValueError("Unknown reviewer slot")
        template["reviews"] = [review for review in template["reviews"] if review["slot"] == slot]
    return _write(output, template)


def combine_reviews(packet, first, second, output):
    """Combine immutable single-reviewer responses without editing any judgment."""
    reviews = []
    for path in (first, second):
        submission = _read(path)
        if (set(submission) != {"contract", "reviews"} or submission["contract"] != REVIEW_CONTRACT
                or not isinstance(submission["reviews"], list) or len(submission["reviews"]) != 1):
            raise ValueError("Each independent response must contain exactly one reviewer")
        reviews.extend(submission["reviews"])
    combined = {"contract": REVIEW_CONTRACT, "reviews": reviews}
    validate_reviews(_read(Path(packet) / "answers.json"), combined)
    return _write(output, combined)


def bind_quality(packet, review_path, output):
    """Bind validated independent agent judgments; disagreement remains unresolved."""
    public = _read(Path(packet) / "answers.json")
    private = _read(Path(packet) / "private-map.json")
    advice = _read(review_path)
    validate_packet(public, private)
    validate_reviews(public, advice)
    return _write(output, {"contract": QUALITY_CONTRACT,
        "protocol_sha256": public[0]["protocol_sha256"], "policy": review_policy(),
        "labels": private, "reviews": advice["reviews"]})


def human_review(packet, review_path, output, notes_path=None):
    public = _read(Path(packet) / "answers.json")
    advice = _read(review_path)
    notes = _read(notes_path) if notes_path else None
    content = render_html(public, advice, notes)
    path = Path(output).absolute()
    if os.name == "nt" and path.drive.lower() != "d:":
        raise ValueError("Generated evaluation files must use D storage")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(content)
    return str(path)


def bind_human_notes(packet, notes_path, output):
    public = _read(Path(packet) / "answers.json")
    notes = _read(notes_path)
    validate_notes(public, notes)
    return _write(output, notes)


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True)
    command = commands.add_parser("template", help="Freeze explicit pins; only local version/import/Git reads")
    catalogs = command.add_mutually_exclusive_group()
    command.add_argument("--result-position", choices=("first", "last"),
                         help="Position of the unique ordered result fact (default first)")
    command.add_argument("--ordered-results", action=argparse.BooleanOptionalAction,
                         help="Check RESULTS arrays (automatic for final JSON when every task declares outputs_in_question_order)")
    command.add_argument("--disable-answer-guidance", action="store_true",
                         help="Use unmodified saved-answer lookups on all matched adapters")
    command.add_argument("--exclude-catalog", action="append", default=[],
                         help="Reject overlap with this previously exposed catalog (repeatable with --holdout-catalog)")
    catalogs.add_argument("--holdout-catalog", help="Separate four-arm run on a new private catalog")
    catalogs.add_argument("--catalog", help='Custom frozen catalog; task mode defaults to the prospective explicit-path catalog')
    for flag in ("target-python", "target-repo", "revision", "client", "model", "output"):
        command.add_argument("--" + flag, required=True)
    command.add_argument("--arm-order-offset", type=int, default=0, help="Rotate the first arm on independent repeats")
    command.add_argument("--paired", action="store_true", help="Explicit two-arm diagnostic; matched task mode defaults to four arms")
    command.add_argument('--adapter', choices=('ordinary', 'task'), required=True)
    command.add_argument('--main-adapter', choices=('ordinary', 'task'))
    command.add_argument('--trace-answer-guidance', action='store_true')
    command.add_argument('--main-trace-answer-guidance', action='store_true')
    command.add_argument('--main-indexed-terminal-save', action='store_true', help='Freeze the indexed comparison recipe')
    command.add_argument('--cited-answer-save', action='store_true', help='Allow explicit whole-answer saves on complete inline traces')
    command.add_argument('--terminal-writer', choices=('inline', 'tool'))
    command.add_argument('--main-legacy-terminal-prompt', action='store_true',
                         help='Retain the /24 writer prompt in the comparison arm')
    command.add_argument('--main-terminal-writer', choices=('inline', 'tool'))
    command.add_argument('--verified-evidence-guidance', action='store_true',
                         help='Use verified citation and schedule guidance (also on matched current main)')
    command.add_argument('--initial-inventory-read', action='store_true',
                         help='Prepare small repository snapshots (also on matched current main)')
    command.add_argument('--match-current-main', action='store_true',
                         help='Match both task arms including inventory and verified evidence guidance')
    response = command.add_mutually_exclusive_group()
    response.add_argument('--single-final-response', action='store_true',
                          help='Request final JSON only for eligible matched traces with --match-current-main')
    response.add_argument('--verified-reader-response', action='store_true',
                          help='Use final-only verified readers and unchanged writers with --match-current-main')
    command.add_argument('--cited-reader-schedule', action='store_true',
                         help='Show copyable current source ranges for verified schedules with --verified-reader-response')
    command.add_argument('--scoped-lookup-returns', action='store_true',
                         help='Scope verified schedule follow-ups to normal returns with --verified-reader-response')
    command.add_argument('--match-main-preparation', action='store_true',
                         help='Mirror preparation on main (automatic for matched task campaigns)')
    command.add_argument('--initial-source-read', action='store_true',
                         help='Prepare a single predictable source read')
    command.add_argument('--prepared-read-guidance', action=argparse.BooleanOptionalAction,
                         help='Cite complete prepared reads directly and constrain tools to the live balance')
    command.add_argument('--initial-reader-trace', action=argparse.BooleanOptionalAction,
                         help='Prepare bounded caller traces for independent read-only count questions')
    command.add_argument('--compact-initial-lookup', action=argparse.BooleanOptionalAction, help='Deliver verified complete follow-up evidence once')
    command.add_argument('--initial-lookup', action='store_true', help='Prepare eligible read-only lookups')
    command.add_argument('--main-initial-lookup', action='store_true', help='Prepare eligible read-only lookups on main')
    command.add_argument('--startup-file-list', action='store_true',
                         help='Enable charged startup filenames on matched task adapters')
    command.add_argument('--initial-caller-trace', action='store_true',
                         help='Offer supported task adapters a host-delivered first caller trace.')
    command.add_argument('--main-startup-file-list', action='store_true',
                         help='Enable charged startup filenames on the main task adapter')
    command.add_argument('--host-discovery', help='Retained native-client tool-refresh trace; required by task-mode launch preflight')
    for flag in ("main-target-python", "main-target-repo", "main-revision"):
        command.add_argument("--" + flag)
    for flag in ("main-mcp-arg", "main-setup-arg", "main-server-arg"):
        command.add_argument("--" + flag, action="append", default=[])
    command.add_argument("--track", choices=("natural", "controlled"), required=True)
    command.add_argument("--workload", action="append", help="Select a declared lineage; default both")
    command.add_argument("--effort", choices=("minimal", "low", "medium", "high", "xhigh"), default="low")
    command.add_argument("--answer-policy", choices=("last_agent_message", "all_agent_messages"), default="last_agent_message")
    command.add_argument("--format", choices=("free_text", "json"), default="free_text")
    for flag in ("mcp-arg", "setup-arg", "server-arg"):
        command.add_argument("--" + flag, action="append", default=[], help="Explicit allowlisted option/value; use --FLAG=--option")
    for flag, default in (("session-seconds", 120), ("wall-seconds", 1800), ("gross-token-stop", 500000),
                          ("disk-bytes", 1 << 30), ("min-free-bytes", 2 << 30), ("research-calls", 6)):
        command.add_argument("--" + flag, type=int, default=default)
    command = commands.add_parser("prepare", help="Copy and hash fixtures into a new private run directory")
    command.add_argument("--manifest", required=True)
    command.add_argument("--output", required=True)
    for name, help_text in (("preflight", "Provider-free actual runtime/MCP/configuration checks"),
                            ("inventory", "Retain known costs even for incomplete collections")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--run", required=True)
    command = commands.add_parser("run", help="ONLY after separately authorized bounded native collection")
    command.add_argument("--run", required=True)
    command.add_argument("--execute-native", action="store_true", required=True)
    command.add_argument("--authorization", required=True)
    command.add_argument("--auth-home", required=True)
    command = commands.add_parser("mask", help="Create arm-masked answers plus a private binding map")
    command.add_argument("--saved-findings", action="store_true", help="Separately mask acknowledged task findings and their selected source spans")
    command.add_argument("--run", required=True)
    command.add_argument("--output", required=True)
    command = commands.add_parser("quality-template", help="Public-only independent-review template with unset semantic judgments")
    command.add_argument("--packet", required=True)
    command.add_argument("--output", required=True)
    command.add_argument("--slot", choices=review_policy()["slots"])
    command = commands.add_parser("combine-reviews", help="Combine two independent responses; never alter judgments")
    for flag in ("packet", "first", "second", "output"):
        command.add_argument("--" + flag, required=True)
    command = commands.add_parser("bind-quality", help="Bind independent semantic judgments to frozen subjects")
    command.add_argument("--packet", required=True)
    command.add_argument("--review", required=True)
    command.add_argument("--output", required=True)
    command = commands.add_parser("human-template", help="Create nonbinding human note template")
    command.add_argument("--packet", required=True)
    command.add_argument("--output", required=True)
    command = commands.add_parser("bind-human-notes", help="Retain additive notes; never change grades")
    command.add_argument("--packet", required=True)
    command.add_argument("--notes", required=True)
    command.add_argument("--output", required=True)
    command = commands.add_parser("human-review", help="Offline masked HTML inspection; launches nothing")
    command.add_argument("--packet", required=True)
    command.add_argument("--review", required=True)
    command.add_argument("--notes")
    command.add_argument("--output", required=True)
    command = commands.add_parser("balanced-report", help="Replay four matched rotations and assess consistency")
    command.add_argument("--input", nargs=2, action="append", required=True, metavar=("RUN", "QUALITY"),
                         help="Repeat once per offset. For a stopped collection supply - instead of QUALITY.")
    command.add_argument("--output", required=True)
    command = commands.add_parser("report", help="Verify complete accounting and mechanical checks; unresolved semantics block acceptance")
    command.add_argument("--run", required=True)
    command.add_argument("--quality", required=True)
    command.add_argument("--output", required=True)
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        from . import report, runner
        if args.command == "template":
            value = template(args)
        elif args.command == "prepare":
            value = {"run": str(runner.prepare(args.manifest, args.output))}
        elif args.command == "preflight":
            value = runner.preflight(args.run)
        elif args.command == "inventory":
            value = runner.inventory(args.run)
        elif args.command == "run":
            value = runner.execute(args.run, args.authorization, args.auth_home, args.execute_native)
        elif args.command == "mask":
            value = report.mask(args.run, args.output, saved_findings=args.saved_findings)
        elif args.command == "quality-template":
            value = {"quality_template": quality_template(args.packet, args.output, args.slot)}
        elif args.command == "combine-reviews":
            value = {"reviews": combine_reviews(args.packet, args.first, args.second, args.output)}
        elif args.command == "bind-quality":
            value = {"quality": bind_quality(args.packet, args.review, args.output)}
        elif args.command == "human-template":
            value = {"human_template": _write(args.output, notes_template(_read(Path(args.packet) / "answers.json")))}
        elif args.command == "bind-human-notes":
            value = {"human_notes": bind_human_notes(args.packet, args.notes, args.output)}
        elif args.command == "human-review":
            value = {"human_review": human_review(args.packet, args.review, args.output, args.notes)}
        elif args.command == "balanced-report":
            from .repetitions import balanced_report
            value = balanced_report(args.input)
            _write(args.output, value)
        else:
            value = report.report(args.run, args.quality, args.output)
        print(json.dumps(value, indent=2, ensure_ascii=False))
        return 1 if value.get("ok") is False or value.get("status") == "partial" else 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": type(exc).__name__ + ": " + str(exc)}, ensure_ascii=False))
        return 1
