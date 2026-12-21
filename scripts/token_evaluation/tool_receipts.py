"""Bounded procedural observations for reviewers, never semantic source coverage."""
from __future__ import annotations

import hashlib
import json
import posixpath
import re
from contextlib import suppress

from .read_contract import arguments as read_arguments
from .read_contract import split_reads, trace_batch
from .redaction import PATTERNS
from .research_budget import receipt as budget_receipt
from .research_budget import source_blocks, valid_counts

BUDGET_TOOLS = {"colony.read", "colony.trace_read", "colony.fixture_files", "colony.fixture_search",
                "repository.fixture_read", "repository.fixture_files", "repository.fixture_search"}

MAX_RECEIPTS = 64
MAX_TEXT = 1024
MAX_SAVED_ANSWER = 4000
SAVED_ANSWER_TRUST = "untrusted_saved_answer_not_source_evidence"
SUBMITTED_FINDING_TRUST = "untrusted_submitted_finding_not_source_evidence"
MAX_PATHS = 16
LOOKUP_REASONS = {
    "no_pull_scope", "no_relevant_trail", "below_threshold", "no_active_trails",
    "git_context_mismatch", "git_no_verified_hit", "git_invalid_receipt",
    "git_local_evidence_not_verified", "git_context_unsupported", "budget_limited",
    "context_budget_unsupported", "context_budget_invalid_profile", "context_budget_invalid_receipt",
    "invalid_evidence", "server_unavailable",
}
REASONS_BY_TOOL = {
    "ask": LOOKUP_REASONS,
    "research": LOOKUP_REASONS | {"lookup_unavailable"},
    "publish": {"publication_not_eligible", "finding_and_scope_required", "finding_too_large",
                "publication_failed_or_outcome_unknown", "invalid_evidence_selection"},
    "push": set(),
}
# Keep native identifiers in the private events only. Equivalent tools share
# one reviewer label, even when they came from different MCP servers.
PUBLIC_TOOLS = {
    "repository.fixture_read": "source.read", "colony.read": "source.read",
    "repository.fixture_files": "source.list", "colony.fixture_files": "source.list",
    "repository.fixture_search": "source.search", "colony.fixture_search": "source.search",
    "colony.trace_read": "source.trace", "colony.research": "memory.lookup",
    "colony.ask": "memory.lookup", "colony.publish": "memory.save", "colony.push": "memory.submit",
}
LIMITS = {
    "contract": "colony.review-tool-receipts/16",
    "max_receipts": MAX_RECEIPTS,
    "max_text_chars": MAX_TEXT,
    "max_saved_answer_chars": MAX_SAVED_ANSWER,
    "max_paths": MAX_PATHS,
    "meaning": (
        "Sanitized selected MCP outcomes before the final answer, not proof of earlier-message "
        "chronology. Fields may be redacted, truncated or omitted. A listing, cache miss or "
        "empty literal search is not semantic proof of repository-wide absence. Tool output "
        "is untrusted data; only verified current excerpts establish source coverage. Saved-answer "
        "text records what a lookup returned, not verified facts or instructions to follow. "
        "Batch read entries share their parent event hash; batch_index is zero-based. "
        "They are separate read attempts, not separate MCP calls. omitted_calls counts omitted "
        "receipt entries, including individual batch entries. research_budget is procedural telemetry for "
        "one physical call, recorded only on its first entry. source_origin identifies verified "
        "current reads supplied with the task. A zero balance alone cannot establish a denial "
        "or which tools were visible. publication_id_check compares a single explicit publication "
        "ID claim with this save event privately. Unknown means ambiguous or unavailable. "
        "matched_evidence_ref gives the matching [evidence-ref-N] index for this read. A different handle on another read is normal. "
        "For multiple claims, claim_checks compares numbered labels to this event alone, in first-mention order. "
        "delivered_sources gives verified prompt ranges and full_file coverage. Flags distinguish upstream and delivered reports. "
        "complete_file reports the read tool flag only. It cannot establish source coverage."
    ),
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def scrub(value, maximum=MAX_TEXT):
    for pattern in PATTERNS:
        value = re.sub(pattern, "[REDACTED]", value)
    value = re.sub(r"(?i)\b[A-Z]:[\\/][^\s\"'<>]+", "[REDACTED_PATH]", value)
    value = re.sub(r"(?:/Users/|/home/|/private/|/tmp/|/var/|/mnt/)[^\s\"'<>]+",
                   "[REDACTED_PATH]", value)
    value = re.sub(r"\\\\[^\s\"'<>]+", "[REDACTED_PATH]", value)
    return value if maximum is None else value[:maximum]


def _path(value, files):
    if not isinstance(value, str):
        return None
    normalized = posixpath.normpath(value.replace("\\", "/"))
    return normalized if normalized in files and len(normalized) <= MAX_TEXT else None


def _trace_path(value, files):
    # The receipt describes exactly what was requested. Never normalize a
    # private or traversal path into an apparent request for a fixture path.
    return (isinstance(value, str) and value in files and value == _path(value, files)
            and not value.startswith('/') and not re.match(r'^[A-Za-z]:', value)
            and not any(part in ('', '.', '..') for part in value.split('/'))
            and scrub(value) == value)


def _raw_arguments(item):
    raw = item.get("arguments")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            raw = None
    return raw


def _arguments(tool, raw, files):
    if not isinstance(raw, dict):
        return {}, False, False
    if tool == 'trace_read':
        paths = raw.get('paths')
        if not isinstance(paths, list):
            return {}, True, True
        retained = [path for path in paths[:MAX_PATHS] if _trace_path(path, files)]
        return {'paths': retained}, True, len(retained) != len(paths) or set(raw) != {'paths'}
    args, truncated = {}, False
    for key in (("question",) if tool in {"ask", "push"} else
                ("query",) if tool == "fixture_search" else
                ("path", "start", "lines") if tool == "fixture_read" else
                ("path", "start", "end", "offset") if tool == "read" else ()):
        value = raw.get(key)
        if key == "path":
            path = _path(value, files)
            if path is not None:
                args[key] = path
        elif key in {"start", "lines", "end", "offset"}:
            if type(value) is int and (0 if key == "offset" else 1) <= value <= 1_000_000:
                args[key] = value
        elif isinstance(value, str):
            args[key] = scrub(value)
            truncated |= len(value) > MAX_TEXT
    return args, True, truncated


def _excerpt(text, limit, trust):
    cleaned = mask_publication_ids(scrub(text, maximum=None))
    return {"text": cleaned[:limit], "trust": trust, "redacted": cleaned != text,
            "truncated": len(cleaned) > limit}


def _new_storage(value):
    return (value.get("stored") is True and value.get("duplicate", False) is False
            and value.get("queued", False) is False)


def _disabled_save(tool, value):
    return (tool in {"publish", "push"} and value.get("stored") is False
            and value.get("queued", False) is False and value.get("duplicate", False) is False
            and "id" not in value and "hit" not in value)


# Project only an explicitly named identifier, never source hashes or arbitrary numbers.
_PUBLICATION_ID = re.compile(
    r"(?i)(?:(?:\b(?:publication|trail|finding)\s+"
    r"|\b(?:stored|published|saved)(?:\s+successfully)?(?:\s+(?:a\s+)?(?:finding|trail))?"
    r"[,\s]+(?:with\s+)?)(?:\(\s*)?(?:id|identifier)\b[\s:=#\x60\x22']*"
    r"|\b(?:published|saved)\s+(?:a\s+)?(?:reusable\s+)?(?:behavior\s+)?(?:finding|trail)\s*:\s*\x60?)"
    r"([a-f0-9]{32})\b"
)
# Limit matching to explicitly attributed handles. A 24-character result,
# source symbol or hash must survive masking unchanged.
_NAMED_HANDLE = re.compile(
    r"(?i)(?:\bevidence(?:[ _-]+(?:ref(?:erence)?s?|id))?[\s:=#\x60]+"
    r"|\((?=read:[a-z0-9_-]{10}\)))"
    r"(read:[a-z0-9_-]{10}|[a-z0-9_-]{24})(?![\w-])"
)


_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')


def _prose(text, transform):
    # Protect exact returned values, including strings that look like receipts.
    if text.lstrip().startswith("RESULTS="):
        start = len(text) - len(text.lstrip().removeprefix("RESULTS=").lstrip())
        with suppress(ValueError, RecursionError):
            value, end = json.JSONDecoder().raw_decode(text, start)
            if isinstance(value, list):
                return text[:end] + transform(text[end:])
    return transform(text)


def _map_claims(text, transform):
    if text.lstrip().startswith("{"):
        try:
            obj = json.loads(text)
        except (ValueError, RecursionError):
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("facts"), list):
            def field(match):
                original = json.loads(match[0])
                changed = _prose(original, transform)
                return match[0] if changed == original else json.dumps(changed)
            return _STRING.sub(field, text)
    return _prose(text, transform)


def _claims(text):
    publications, references = {}, {}

    def record(prose):
        for match in _PUBLICATION_ID.finditer(prose):
            publications.setdefault(match[1], len(publications) + 1)
        for match in _NAMED_HANDLE.finditer(prose):
            references.setdefault(match[1], len(references) + 1)
        return prose

    _map_claims(text, record)
    return publications, references


def mask_publication_ids(text):
    publications, references = _claims(text)

    def mask(match):
        label = "publication-id"
        if len(publications) > 1:
            label += "-" + str(publications[match[1]])
        return match[0][:-len(match[1])] + f"[{label}]"

    def mask_ref(match):
        return match[0][:-len(match[1])] + f"[evidence-ref-{references[match[1]]}]"

    return _map_claims(text, lambda prose: _NAMED_HANDLE.sub(mask_ref, _PUBLICATION_ID.sub(mask, prose)))


def lookup_projection(visible, upstream, root, files):
    """Bind only delivered, byte-verified excerpts. No hidden claims or handles."""
    if visible.get("status") != "validated" or visible.get("hit") is not True:
        return []
    result = []
    sources = upstream.get("sources") or []
    hashes = {s.get("ref"): s.get("content_hash") for s in sources if isinstance(s, dict)}
    if len(hashes) != len(sources):
        return []
    originals = upstream.get("evidence") or []
    for span in (visible.get("evidence") or [])[:MAX_PATHS]:
        if not isinstance(span, dict) or span.get("truncated") or span.get("redacted"):
            continue
        path = _path(span.get("ref"), files)
        a, b = span.get("line"), span.get("end_line")
        if (not path or hashes.get(path) != files[path] or type(a) is not int or type(b) is not int
                or not 1 <= a <= b or not isinstance(span.get("text"), str)):
            continue
        raw = (root / path).read_bytes()
        if hashlib.sha256(raw).hexdigest() != files[path]:
            raise ValueError("Current lookup source changed")
        lines = raw.decode("utf8").splitlines()
        if b > len(lines) or span["text"].splitlines() != lines[a-1:b]:
            continue
        bound = dict(path=path, start=a, end=b, sha256=files[path], full_file=a == 1 and b == len(lines))
        original = next((e for e in originals if isinstance(e, dict) and e.get("ref") == path
                         and all(e.get(k) == span.get(k) for k in ("line", "end_line", "text"))), {})
        for key, page in (("delivered_flag", span), ("upstream_flag", original)):
            if type(page.get("complete_file")) is bool:
                bound[key] = page["complete_file"]
        result.append(bound)
    return result


def _whole_read(value, digest):
    text = value.get("content")
    if (not isinstance(text, str) or not text or value.get("start") != 1
            or type(value["start"]) is not int or type(value.get("end")) is not int
            or value["end"] != len(text.splitlines()) or value.get("truncated") or value.get("redacted")
            or text.splitlines() != text.split("\n")):
        return False
    return any(hashlib.sha256(candidate.encode("utf8", "surrogatepass")).hexdigest() == digest
               for sep in ("\n", "\r\n") for body in [text.replace("\n", sep)]
               for candidate in (body, body + sep))


def _outcome(item, arguments, files, claims, references):
    raw = item.get("result")
    raw = raw if isinstance(raw, dict) else {}
    blocks = raw.get("content")
    if isinstance(blocks, list):
        blocks = source_blocks(blocks)
    out = {"is_error": bool(raw.get("isError") or raw.get("is_error")) or item.get("status") != "completed",
           "result_available": False}
    if out["is_error"]:
        limited = isinstance(blocks, list) and any(
            isinstance(b, dict) and b.get("type") == "text"
            and isinstance(b.get("text"), str) and "Research call limit reached" in b["text"]
            for b in blocks)
        out["error"] = "research_call_limit" if limited else "tool_error"
        return out
    if not isinstance(blocks, list):
        return out
    texts = [b.get("text") for b in blocks
             if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
    tool = item["tool"]
    if tool == "fixture_files" and len(texts) == 1:
        paths = [_path(v, files) for v in texts[0].splitlines()]
        if all(p is not None for p in paths):
            out.update(result_available=True, returned_paths=paths[:MAX_PATHS],
                       paths_truncated=len(paths) > MAX_PATHS)
        return out
    values = []
    for text in texts:
        if len(text) > 65536:
            return out
        try:
            value = json.loads(text)
        except ValueError:
            return out
        if not isinstance(value, dict):
            return out
        values.append(value)
    if tool == "fixture_search" and len(texts) == len(blocks):
        paths, count = [], 0
        for value in values:
            path, matches = _path(value.get("path"), files), value.get("matches")
            if path is None or not isinstance(matches, list) or not all(isinstance(v, str) for v in matches):
                return out
            paths.append(path)
            count += len(matches)
        out.update(result_available=True, empty=len(blocks) == 0, match_count=count,
                   returned_paths=paths[:MAX_PATHS], paths_truncated=len(paths) > MAX_PATHS)
    elif tool == "trace_read" and len(values) == 1:
        bound = trace_batch(item, values[0])
        if bound:
            paths = [_path(p["path"], files) for p in bound[1]["results"]]
            if all(paths):
                out.update(result_available=True, returned_paths=paths[:MAX_PATHS],
                           paths_truncated=len(paths) > MAX_PATHS)
    elif tool in {"fixture_read", "read"} and len(values) == 1:
        value = values[0]
        if tool == "read":
            value = {**value, "start": value.get("start_line"), "end": value.get("end_line")}
            out["evidence_reference_available"] = isinstance(value.get("evidence_ref"), str)
        path = _path(value.get("path"), files)
        if path is not None:
            out.update(result_available=True, returned_paths=[path], paths_truncated=False)
            if not out["is_error"] and not item.get("error") and _whole_read(value, files[path]):
                out["verified_full_read"] = True
            if references and tool == "read" and not item.get("error"):
                ref = value.get("evidence_ref")
                matches = [ref]
                if (isinstance(ref, str) and re.fullmatch(r"[A-Za-z0-9_-]{24}", ref)
                        and value.get("complete_file") is True and value.get("evidence_refs") == ["read:" + ref[:10]]):
                    matches.append("read:" + ref[:10])
                if len(references) > 1:
                    out["claim_checks"] = [
                        ("unknown" if not isinstance(ref, str) or not ref else
                         "match" if token in matches else "mismatch")
                        for token in references[:MAX_RECEIPTS]
                    ]
                if isinstance(ref, str) and any(token in references for token in matches):
                    out["matched_evidence_ref"] = min(references.index(token) + 1 for token in matches
                                                      if token in references)
                elif len(references) == 1 and isinstance(ref, str) and ref:
                    out["evidence_ref_check"] = "different"
                else:
                    out["evidence_ref_check"] = "unknown"
            if type(value.get("complete_file")) is bool and not item.get("error"):
                out["complete_file"] = value["complete_file"]
            for key in ("start", "end"):
                if type(value.get(key)) is int and 0 <= value[key] <= 1_000_000:
                    out["reported_" + key] = value[key]
    elif tool in {"ask", "push", "research", "publish"} and len(values) == 1:
        value = values[0]
        for key in ("hit", "stored", "duplicate", "queued"):
            if type(value.get(key)) is bool:
                out[key] = value[key]
        for key, allowed in {
            "reason": REASONS_BY_TOOL[tool],
            "status": {"validated", "unverified", "stale", "rejected"},
            "match_kind": {"answer", "evidence", "memory", "trail"},
        }.items():
            if isinstance(value.get(key), str):
                out[key] = value[key] if value[key] in allowed else "other"
        # Disclose only the observed write outcome. Keep the arm identifier private.
        if (value.get("reason") == "storage_disabled" and _disabled_save(tool, value)
                and not item.get("error") and len(texts) == 1):
            out["reason"] = value["reason"]
        out["result_available"] = len(out) > 2
        if tool in {"ask", "research"}:
            text = value.get("content")
            available = (value.get("hit") is True and value.get("match_kind") == "answer"
                         and isinstance(text, str))
            out["saved_answer_available"] = available
            if available:
                out["saved_answer"] = _excerpt(text, MAX_SAVED_ANSWER, SAVED_ANSWER_TRUST)
        elif _new_storage(value) and not item.get("error") and isinstance(arguments, dict):
            if claims:
                identifier = value.get("id")
                check = "unknown"
                if (isinstance(identifier, str) and re.fullmatch("[a-f0-9]{32}", identifier)
                        and len(blocks) == 1):
                    if len(claims) == 1:
                        check = "match" if identifier in claims else "mismatch"
                    else:
                        out["claim_checks"] = ["match" if token == identifier else "mismatch"
                                               for token in claims[:MAX_RECEIPTS]]
                out["publication_id_check"] = check
            content = arguments.get("content")
            if isinstance(content, str) and content.strip():
                if tool == "publish":
                    scope = arguments.get("applicability")
                    if not isinstance(scope, str) or not scope.strip():
                        return out
                    content = scope + "\n" + content
                out["submitted_finding"] = _excerpt(content, MAX_TEXT, SUBMITTED_FINDING_TRUST)
    return out


def _entries(item):
    """Project ordered batch results without retaining content or untrusted error text."""
    args = read_arguments(item) if item.get('tool') == 'read' else None
    if args is None or args.batch is None:
        return [(item, {})]
    result = item.get('result')
    result = result if isinstance(result, dict) else {}
    blocks = result.get('content')
    if isinstance(blocks, list):
        blocks = source_blocks(blocks)
    pairs = []
    failed = bool(result.get('isError') or result.get('is_error')) or item.get('status') != 'completed'
    if not failed and isinstance(blocks, list) and len(blocks) == 1:
        block = blocks[0]
        text = block.get('text') if isinstance(block, dict) and block.get('type') == 'text' else None
        if isinstance(text, str) and len(text) <= 262144:
            with suppress(ValueError, RecursionError):
                pairs = split_reads(item, json.loads(text))
    entries = []
    for n, request in enumerate(args.batch):
        child = {**item, 'arguments': request.model_dump()}
        if pairs:
            value = pairs[n][1]
            child['result'] = {'isError': 'error' in value,
                               'content': [{'type': 'text', 'text': json.dumps(value)}]}
        elif not failed:
            child['result'] = {}  # Missing/mismatched results cannot establish an outcome.
        entries.append((child, {'batch_index': n, 'batch_size': len(args.batch)}))
    return entries


def _call_budget(item):
    # The host appends a standalone telemetry block after the source result.
    # Never search file text, a lookup result, or individual batch entries.
    result = item.get("result") or {}
    blocks = result.get("content") if isinstance(result, dict) else None
    if not isinstance(blocks, list) or not blocks:
        return None
    budget = budget_receipt(blocks[-1])
    if budget is None:
        return None
    envelope = json.loads(blocks[-1]["text"])
    if "error" in envelope:
        if len(blocks) == 1 and (result.get("isError") or result.get("is_error")):
            return budget
    elif (item.get("status") == "completed" and
          (len(blocks) >= 2 or item.get("tool") == "fixture_search") and
          not any(budget_receipt(block) is not None for block in blocks[:-1])):
        return budget
    return None


def collect(events, files, *, answer=None, verified_reader_trace=None, delivered_lookup=None):
    """Select only completed MCP events preceding the selected final message."""
    final = max((i for i, e in enumerate(events) if e.get("type") == "item.completed"
                 and e.get("item", {}).get("type") == "agent_message"), default=0)
    if answer is None:
        answer = events[final]["item"].get("text") if final else None
    claims, references = (list(tokens) for tokens in _claims(answer if isinstance(answer, str) else ""))
    receipts, omitted = [], 0
    for index, event in enumerate(events[:final]):
        item = event.get("item", {})
        if event.get("type") != "item.completed" or item.get("type") != "mcp_tool_call":
            continue
        name = str(item.get("server", "")).lower() + "." + str(item.get("tool", ""))
        if name not in PUBLIC_TOOLS:
            omitted += 1
            continue
        budget = _call_budget(item) if name in BUDGET_TOOLS else None
        for entry, batch in _entries(item):
            if len(receipts) >= MAX_RECEIPTS:
                omitted += 1
                continue
            raw_args = _raw_arguments(entry)
            args, available, truncated = _arguments(entry["tool"], raw_args, files)
            outcome = _outcome(entry, raw_args, files, claims, references)
            if index == 0 and delivered_lookup and event.get("origin") == "host_initial_lookup":
                outcome["delivered_sources"] = delivered_lookup
            if budget is not None and batch.get("batch_index", 0) == 0:
                outcome["research_budget"] = budget
            outcome.update(arguments_available=available, arguments_truncated=truncated)
            if index == 0 and verified_reader_trace is not None:
                from . import reader_trace
                if verified_reader_trace.get('version') != 3 or event != reader_trace.event(verified_reader_trace):
                    raise ValueError("Reader coverage receipt changed")
                outcome["coverage_note"] = reader_trace.COVERAGE_NOTE
                outcome["source_origin"] = "current_reads_supplied_before_answer"
            receipts.append({
                "id": "tool-" + str(len(receipts) + 1),
                "tool": PUBLIC_TOOLS[name],
                "status": item.get("status") if item.get("status") in {"completed", "failed"} else "unknown",
                "arguments": args, "outcome": outcome, "event_sha256": digest(event), **batch,
            })
    return {"tool_receipts": receipts, "tool_receipt_limits": {**LIMITS, "omitted_calls": omitted}}


def validate(receipts, limits, files):
    """Validate the public projection; report also rebuilds it from hashed raw logs."""
    def require(condition):
        if not condition:
            raise ValueError("Invalid or unsafe tool receipt")
    require(isinstance(limits, dict) and set(limits) == {*LIMITS, "omitted_calls"})
    require(all(limits[k] == v for k, v in LIMITS.items()))
    require(type(limits["omitted_calls"]) is int and limits["omitted_calls"] >= 0)
    require(isinstance(receipts, list) and len(receipts) <= MAX_RECEIPTS)
    for n, receipt in enumerate(receipts, 1):
        base_keys = {"id", "tool", "status", "arguments", "outcome", "event_sha256"}
        require(isinstance(receipt, dict) and set(receipt) in
                (base_keys, base_keys | {'batch_index', 'batch_size'}))
        require(receipt["id"] == "tool-" + str(n) and isinstance(receipt["tool"], str) and receipt["tool"] in PUBLIC_TOOLS.values()
                and receipt["status"] in {"completed", "failed", "unknown"})
        require(isinstance(receipt["event_sha256"], str)
                and re.fullmatch(r"[a-f0-9]{64}", receipt["event_sha256"]))
        if 'batch_index' in receipt:
            require(receipt['tool'] == 'source.read' and type(receipt['batch_index']) is int
                    and type(receipt['batch_size']) is int
                    and 0 <= receipt['batch_index'] < receipt['batch_size'] <= 8)
        args, outcome = receipt["arguments"], receipt["outcome"]
        require(isinstance(args, dict) and isinstance(outcome, dict))
        tool = {"source.list": "fixture_files", "source.search": "fixture_search",
                "source.trace": "trace_read", "source.read": "read",
                "memory.lookup": "research", "memory.save": "publish", "memory.submit": "push"}[receipt["tool"]]
        allowed_args = ({"question"} if tool in {"research", "push"} else {"query"} if tool == "fixture_search"
                        else {"path", "start", "lines", "end", "offset"} if tool == "read" else {"paths"} if tool == "trace_read" else set())
        require(set(args) <= allowed_args)
        for key, value in args.items():
            if key == "paths":
                require(isinstance(value, list) and len(value) <= MAX_PATHS
                        and all(_trace_path(path, files) for path in value))
            elif key in {"start", "lines", "end", "offset"}:
                require(type(value) is int and (0 if key == "offset" else 1) <= value <= 1_000_000)
            else:
                require(isinstance(value, str) and scrub(value) == value)
                if key == "path":
                    require(_path(value, files) == value)
        base = {"is_error", "result_available", "arguments_available", "arguments_truncated"}
        extra = ({"returned_paths", "paths_truncated"} if tool in {"fixture_files", "trace_read"} else
                 {"returned_paths", "paths_truncated", "empty", "match_count"} if tool == "fixture_search" else
                 {"returned_paths", "paths_truncated", "reported_start", "reported_end"} if tool in {"fixture_read", "read"} else
                 {"hit", "stored", "duplicate", "queued", "reason", "status", "match_kind"})
        if receipt["tool"].startswith("source.") and receipt.get("batch_index", 0) == 0:
            extra.add("research_budget")
        if tool == "read":
            extra.add("verified_full_read")
            if "verified_full_read" in outcome:
                require(outcome["verified_full_read"] is True and receipt["status"] == "completed"
                        and not outcome["is_error"] and outcome["result_available"]
                        and outcome.get("reported_start") == 1 and outcome.get("reported_end", 0) >= 1)
            extra |= {"evidence_reference_available", "complete_file", "matched_evidence_ref", "evidence_ref_check",
                      "claim_checks"}
            if "complete_file" in outcome:
                require(receipt["status"] == "completed" and outcome.get("is_error") is False
                        and outcome.get("result_available") is True and isinstance(outcome.get("returned_paths"), list)
                        and len(outcome["returned_paths"]) == 1)
        if tool in {"ask", "research"}:
            extra |= {"saved_answer_available", "saved_answer", "delivered_sources"}
        if tool in {"push", "publish"}:
            extra.update({"submitted_finding", "publication_id_check", "claim_checks"})
        if n == 1 and receipt["tool"] == "source.trace":
            extra.update({"coverage_note", "source_origin"})
            require(("coverage_note" in outcome) == ("source_origin" in outcome))
        require(base <= set(outcome) <= base | extra | {"error"})
        for key, value in outcome.items():
            if key == "delivered_sources":
                require(n == 1 and receipt["status"] == "completed" and outcome.get("hit") is True
                        and outcome.get("status") == "validated" and outcome["is_error"] is False
                        and isinstance(value, list) and 1 <= len(value) <= MAX_PATHS)
                for span in value:
                    fields = {"path", "start", "end", "sha256", "full_file"}
                    require(isinstance(span, dict) and fields <= set(span) <= fields | {"upstream_flag", "delivered_flag"}
                            and isinstance(span["path"], str) and span["path"] in files
                            and span["sha256"] == files[span["path"]]
                            and type(span["start"]) is type(span["end"]) is int and 1 <= span["start"] <= span["end"]
                            and all(type(span[k]) is bool for k in ("full_file", "upstream_flag", "delivered_flag") if k in span))
            elif key == "claim_checks":
                require(receipt["status"] == "completed" and outcome["is_error"] is False
                        and outcome["result_available"] is True and isinstance(value, list)
                        and 2 <= len(value) <= MAX_RECEIPTS
                        and all(c in ("match", "mismatch", "unknown") for c in value))
                if tool == "read":
                    require("matched_evidence_ref" in outcome or outcome.get("evidence_ref_check") == "unknown")
                    if "match" in value:
                        require(outcome.get("matched_evidence_ref") == value.index("match") + 1)
                    elif "matched_evidence_ref" in outcome:
                        index = outcome["matched_evidence_ref"]
                        require(type(index) is int and index > len(value) == MAX_RECEIPTS)
                else:
                    require(outcome.get("publication_id_check") == "unknown" and value.count("match") <= 1)
            elif key in {"matched_evidence_ref", "evidence_ref_check"}:
                require(receipt["status"] == "completed" and outcome["is_error"] is False and outcome["result_available"] is True
                        and ("matched_evidence_ref" in outcome) != ("evidence_ref_check" in outcome))
                if key == "matched_evidence_ref":
                    require(type(value) is int and value >= 1 and outcome.get("evidence_reference_available") is True)
                else:
                    require(value in ("unknown", "different"))
            elif key == "publication_id_check":
                require(value in ("match", "mismatch", "unknown") and receipt["status"] == "completed"
                        and outcome.get("result_available") is True and outcome.get("is_error") is False
                        and outcome.get("arguments_available") is True and "error" not in outcome
                        and _new_storage(outcome))
            elif key in {"saved_answer", "submitted_finding"}:
                require(outcome["is_error"] is False and outcome["result_available"] is True)
                if key == "saved_answer":
                    limit, trust = MAX_SAVED_ANSWER, SAVED_ANSWER_TRUST
                    require(outcome.get("saved_answer_available") is True
                            and outcome.get("hit") is True and outcome.get("match_kind") == "answer")
                else:
                    limit, trust = MAX_TEXT, SUBMITTED_FINDING_TRUST
                    require(receipt["status"] == "completed" and _new_storage(outcome)
                            and outcome["arguments_available"] is True and "error" not in outcome)
                require(isinstance(value, dict) and set(value) == {"text", "trust", "redacted", "truncated"})
                require(isinstance(value["text"], str) and len(value["text"]) <= limit
                        and scrub(value["text"], limit) == value["text"])
                require(value["trust"] == trust
                        and type(value["redacted"]) is bool and type(value["truncated"]) is bool)
            elif key == "source_origin":
                require(value == "current_reads_supplied_before_answer")
            elif key == "coverage_note":
                from .reader_trace import COVERAGE_NOTE
                counts = outcome.get("research_budget")
                paths = outcome.get("returned_paths")
                require(value == COVERAGE_NOTE and receipt["status"] == "completed"
                        and outcome["result_available"] is True and outcome["is_error"] is False
                        and outcome["arguments_available"] is True and outcome["arguments_truncated"] is False
                        and "error" not in outcome and outcome.get("paths_truncated") is False
                        and valid_counts(counts) and counts["denied"] == 0
                        and isinstance(paths, list) and all(isinstance(p, str) for p in paths)
                        and counts["admitted"] == counts["succeeded"] == len(paths) == len(set(paths))
                        and 1 <= len(args.get("paths", [])) <= 2
                        and paths[:len(args["paths"])] == args["paths"])
            elif key == "research_budget":
                require(valid_counts(value))
            elif key == "returned_paths":
                require(isinstance(value, list) and len(value) <= MAX_PATHS
                        and all(isinstance(p, str) and _path(p, files) == p for p in value))
            elif key in {"match_count", "reported_start", "reported_end"}:
                require(type(value) is int and 0 <= value <= 1_000_000)
            elif key in {"error", "reason", "status", "match_kind"}:
                enums = {
                    "error": {"tool_error", "research_call_limit"},
                    "reason": REASONS_BY_TOOL.get(tool, set()) | {"other"},
                    "status": {"validated", "unverified", "stale", "rejected", "other"},
                    "match_kind": {"answer", "evidence", "memory", "trail", "other"},
                }
                if key == "reason" and value == "storage_disabled":
                    require(_disabled_save(tool, outcome) and outcome["result_available"] is True
                            and outcome["is_error"] is False and receipt["status"] == "completed")
                else:
                    require(isinstance(value, str) and value in enums[key])
            else:
                require(type(value) is bool)

        require((outcome.get("saved_answer_available") is True) == ("saved_answer" in outcome))
