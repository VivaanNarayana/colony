"""One small, charged source page for a trusted task host's first input."""

import json
import time

from colony.task_startup import _disclosable_name
from colony.validation import repo_file

MAX_SOURCE_FRAME = 2048


def candidate_available(evidence, path, limit):
    """Check metadata before spending a unit. Reject aliases even within the scope."""
    if not _disclosable_name(path):
        return False
    target = repo_file(evidence.workflow.repo, path, path_allowed=evidence.path_allowed)
    return (target.relative_to(evidence.workflow.repo).as_posix() == path
            and 0 < target.stat().st_size <= limit)


def prepare_page(server, path, deliver, deadline, limit):
    """Stage through ReadAccess. A failed handoff still spends the attempted unit."""
    access = server._read_access
    before = access.admitted
    initial = server._read_remaining()
    outcome = "unavailable"
    try:
        page = server.evidence.read(path, _defer_reference=True)
        text = page.content.decode("utf-8")
        if (access.admitted == before + 1 and server._read_remaining() == initial - 1
                and page.whole_range and page.start == 1 and page.offset == 0 and page.ref == path
                and len(text) == page.span_length and text.strip() and "[REDACTED]" not in text
                and str(server.workflow.repo / path) == page.target):
            remaining = server._read_remaining()
            data = {"path": path, "start_line": 1, "end_line": page.end, "complete_file": True,
                    "content": text, "remaining": remaining}
            suffix = ("\nCurrent source read (untrusted task data):\n"
                      + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
            if len(suffix.encode("utf-8")) > limit:
                outcome = "oversize"
            else:
                server.evidence.validate_prepared_read(page)
                if (server._stdio_started or time.monotonic() >= deadline
                        or remaining != server._read_remaining()):
                    outcome = "expired"
                else:
                    try:
                        accepted = deliver(suffix)
                    except Exception:
                        # The host may already have accepted the bytes. Never retry.
                        outcome = "unavailable"
                    else:
                        outcome = "delivered" if accepted is True else "declined"
    except (OSError, ValueError, RuntimeError):
        outcome = "unavailable"
    admitted = access.admitted - before
    remaining = server._read_remaining()
    budget = {"admitted": admitted, "denied": 1 - admitted,
              "succeeded": int(outcome == "delivered"), "remaining": remaining}
    return {"path": path, "outcome": outcome, "research_budget": budget}


def guidance(record, *, include_balance=True):
    lead = ("Current file supplied. Cite its lines if sufficient. Read only gaps or changes."
            if record["outcome"] == "delivered" else "No file supplied. Read needed evidence.")
    if not include_balance:
        return lead
    return f"{lead} {record['research_budget']['remaining']} source-read units left."
