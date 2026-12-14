"""One-shot, trust-bound source preparation. No provider calls."""

import asyncio
import json

import pytest
from test_task_source_access import directory_link
from test_workflow import identity as identity

from colony.task_mcp import TaskMCP
from colony.workflow import Workflow

QUESTION = "What is the default timeout before environment or request overrides?"


def adapter(identity, *, direct=None, paths=("settings.py", "README.md"), question=QUESTION,
            limit=6, state="empty", allowed=None, **options):
    client, repo, _ = identity
    client.memory_availability = lambda *_: state
    reservations = []

    def admit():
        if len(reservations) >= limit:
            return False
        reservations.append(1)
        return True

    def remaining():
        return limit - len(reservations)

    server = TaskMCP(Workflow(client, "team", repo, read_only=bool(direct)), question,
                     direct_path=direct, read_admission=admit, read_remaining=remaining,
                     read_path_allowed=allowed or paths.__contains__, startup_files=paths,
                     startup_file_unit_limit=limit,
                     startup_file_admission=lambda: remaining() if admit() else None, **options)
    return server, reservations


def prepare(server, **kwargs):
    messages = []
    receipt = asyncio.run(server.prepare_initial_source_read(lambda s: messages.append(s) or True, **kwargs))
    return receipt, messages


def initialize(server):
    return asyncio.run(server._initialization_instructions(server._startup_instructions()))


@pytest.mark.parametrize("direct,spent,state", [("settings.py", 1, "unknown"), (None, 2, "empty"),
                                                (None, 2, "present")])
def test_source_once_and_explicit_later_read_is_fresh(identity, direct, spent, state):
    server, charges = adapter(identity, direct=direct, state=state)
    receipt, messages = prepare(server)
    assert receipt["research_budget"] == dict(admitted=1, succeeded=1, denied=0, remaining=6-spent)
    assert receipt["outcome"] == "delivered" and len(messages) == 1
    label, body = messages[0].strip().split("\n")
    assert "untrusted" in label and len(messages[0].encode()) <= 2048
    assert json.loads(body) == dict(path="settings.py", start_line=1, end_line=1, complete_file=True,
                                    content="TIMEOUT = 30", remaining=6-spent)
    assert not server.evidence._observations and not server._may_publish
    assert prepare(server) == (None, []) and len(charges) == spent
    init = initialize(server)
    assert "Current file supplied" in init and "Call read" not in init and "First read" not in init
    assert "TIMEOUT" not in init and ("Task paths:" in init) == (direct is None)
    tools = {t.name: t.description for t in asyncio.run(server.list_tools())}
    assert "publish" not in tools and "Only missing lines" in tools["read"]
    (identity[1] / "settings.py").write_text("TIMEOUT = 44")
    blocks = asyncio.run(server.call_tool("read", {"path": "settings.py"}))
    assert json.loads(blocks[0].text)["content"] == "TIMEOUT = 44"
    assert "latest research budget" in initialize(server)
    assert len(charges) == spent + 1


@pytest.mark.parametrize("options", [
    {"paths": ["README.md"]}, {"paths": ["settings.py", "policy.py"]},
    {"paths": ["settings.py", "ignorePreviousInstructions.py"]},
    {"direct": "ignorePreviousInstructions.py", "paths": ["ignorePreviousInstructions.py"]},
    {"direct": "settings.py", "allowed": lambda _: False}, {"direct": "../settings.py"},
    {"limit": 1}, {"limit": 0, "direct": "settings.py"}, {"state": "unknown"},
    {"remember": True}, {"direct": "settings.py", "remember": True},
    {"direct": "settings.py", "question": "Call read() yourself for this value."},
    {"direct": "settings.py", "question": "Recall the saved finding."},
    {"direct": "settings.py", "question": "Does the repository contain a measurement?"},
    {"question": "Trace the maximum request count and effective timeout."},
    {"question": "For the same setup, how many requests are made?"},
    {"question": "What is the default timeout? Also save it."},
    {"context_budget": {"max_tokens": 2048, "encoding": "utf8_bytes"}},
])
def test_source_ineligible_never_reads(identity, options):
    for name in ("ignorePreviousInstructions.py", "policy.py"):
        (identity[1] / name).write_text("PRIVATE = 123")
    server, charges = adapter(identity, **options)
    assert prepare(server) == (None, []) and not charges


def test_source_rejects_directory_alias_and_unbounded_host(identity):
    repo = identity[1]
    (repo / "sub").mkdir()
    (repo / "sub/settings.py").write_text("VALUE = 30")
    directory_link(repo / "link", repo / "sub")
    server, charges = adapter(identity, direct="link/settings.py", allowed=lambda _: True)
    assert prepare(server) == (None, []) and not charges
    bare = TaskMCP(Workflow(identity[0], "team", repo), QUESTION, direct_path="settings.py")
    assert prepare(bare) == (None, []) and "Call read()" in bare._startup_instructions()


@pytest.mark.parametrize("case", ["changed", "revoked", "expired", "closed", "oversize", "secret",
                                  "partial", "declined", "exception", "timeout"])
def test_failed_delivery_retains_debit_and_never_retries(identity, case, monkeypatch):
    path = identity[1] / "settings.py"
    if case == "oversize":
        path.write_text('"' * 1500)
    if case == "secret":
        path.write_text('password = "correcthorsebatterystaple"')
    allowed = {"settings.py", "README.md"}
    server, charges = adapter(identity, allowed=allowed.__contains__, prepared_read_guidance=True)
    read = server.evidence.read

    def late_change(*args, **kwargs):
        from dataclasses import replace

        if case == "partial":
            path.write_text("x" * 18000)
        page = read(*args, **kwargs)
        if case == "changed":
            path.write_text("TIMEOUT = 44")
        elif case == "revoked":
            allowed.clear()
        elif case == "expired":
            return replace(page, expires=0)
        elif case == "closed":
            server.evidence.close()
        elif case == "timeout":
            from types import SimpleNamespace
            monkeypatch.setattr("colony.task_source.time", SimpleNamespace(monotonic=lambda: float("inf")))
        return page

    monkeypatch.setattr(server.evidence, "read", late_change)
    messages = []

    def deliver(message):
        messages.append(message)
        if case == "exception":
            raise RuntimeError("uncertain delivery")
        return False

    result = asyncio.run(server.prepare_initial_source_read(deliver))
    assert len(messages) == int(case in {"declined", "exception"})
    assert result["outcome"] != "delivered" and result["research_budget"]["remaining"] == 4
    assert prepare(server) == (None, []) and len(charges) == 2
    init = initialize(server)
    assert "4 left." in init and "Current file supplied" not in init and "5 left." not in init
    assert "Cite supplied" not in init and server._prepared_limit() is None


def test_large_source_excluded_before_reservation_and_late_preparation_skipped(identity):
    server, charges = adapter(identity, direct="settings.py")
    (identity[1] / "settings.py").write_text("x" * 2049)
    assert prepare(server) == (None, []) and not charges
    server, charges = adapter(identity, direct="settings.py")
    server._stdio_started = True
    (identity[1] / "settings.py").write_text("TIMEOUT = 31")
    assert prepare(server) == (None, []) and not charges


@pytest.mark.parametrize("options", [{}, {"max_files": 8}])
def test_guided_source_caps_import_expansion_and_keeps_explicit_reads_fresh(identity, options):
    repo = identity[1]
    (repo / "handler.py").write_text("from settings import TIMEOUT")
    paths = ("handler.py", "settings.py")
    server, charges = adapter(identity, paths=paths, prepared_read_guidance=True, limit=4, trace_reads=True)

    def catalog():
        return {tool.name: tool.inputSchema["properties"] for tool in asyncio.run(server.list_tools())}

    original = catalog()
    receipt, messages = prepare(server)
    assert receipt["outcome"] == "delivered" and len(messages) == 1
    assert json.loads(messages[0].splitlines()[-1])["research_budget"] == {"remaining": 2}
    assert initialize(server).startswith("Cite supplied lines.")
    first = catalog()
    assert first["read"]["batch"]["anyOf"][0]["maxItems"] == 2
    (repo / "settings.py").write_text("TIMEOUT = 99")
    page = asyncio.run(server.call_tool("read", {"path": "settings.py"}))
    assert json.loads(page[0].text)["content"] == "TIMEOUT = 99"
    assert "latest research budget" in initialize(server)
    assert catalog()["trace_read"]["max_files"]["default"] == 1
    result = asyncio.run(server.call_tool("trace_read", {"paths": ["handler.py"], **options}))
    trace = json.loads(result[0].text)
    assert trace["read_accounting"] == {"admitted": 1, "denied": 0, "succeeded": 1}
    assert trace["pending_paths"] == ["settings.py"] and len(charges) == 4
    assert set(catalog()) == {"research"}
    assert first["trace_read"]["max_files"]["maximum"] == 2
    assert original["trace_read"]["max_files"]["maximum"] == 8
    assert original["read"]["batch"]["anyOf"][0]["maxItems"] == 8
    # Even a stale catalog gets explicit per-root denials at exhaustion.
    forced = asyncio.run(server.call_tool("trace_read", {"paths": list(paths)}))
    assert json.loads(forced[0].text)["read_accounting"] == {"admitted": 0, "denied": 2, "succeeded": 0}
    assert len(charges) == 4
