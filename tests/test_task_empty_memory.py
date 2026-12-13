import asyncio
import json

import httpx
import pytest
from conftest import auth
from test_workflow import identity as identity

from colony.models import Scope
from colony.security import issue
from colony.task_mcp import TaskMCP
from colony.workflow import Workflow


def test_availability_auth_scope_repository_and_no_retrieval(team, monkeypatch):
    app, api, _, admin, key = team
    monkeypatch.setattr(app.state.store, "ask", lambda *a, **k: pytest.fail("ranking"))

    def check(body=None, headers=None):
        return api.post(
            "/memory/availability",
            json=body or {"namespace": "team"},
            headers=auth(key) if headers is None else headers,
        )

    assert check().json() == {
        "contract": "colony.memory-availability/1",
        "namespace": "team",
        "repository_id": None,
        "state": "empty",
    }
    assert check(headers={}).status_code == 401
    assert check({"namespace": "private"}).status_code == 403
    assert check({"namespace": "team", "repository_id": "other"}).status_code == 409
    assert check({"namespace": "team", "question": "forbidden"}).status_code == 422
    expired = issue(admin / "issuer.pem", key.grant.model_copy(update={"expires_at": 1}))
    assert check(headers=auth(expired)).status_code == 401
    push_only = issue(
        admin / "issuer.pem",
        key.grant.model_copy(update={"scopes": [Scope(namespace="team", push=True)]}),
    )
    assert check(headers=auth(push_only)).status_code == 403
    # Insert lifecycle rows without invoking embedding/model code. A stale active
    # record counts as present; a retired one does not. Other namespaces stay private.
    with app.state.store.connect() as db:
        db.execute(
            "INSERT INTO trails VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                "a",
                "team",
                "q",
                "blob",
                "a",
                1,
                "stale",
                1,
                None,
                "h",
            ),
        )
        db.execute("INSERT INTO memory_state_v1(trail_id,state,revision) VALUES ('a','active',0)")
    assert check().json()["state"] == "present"
    outsider = issue(
        admin / "issuer.pem",
        key.grant.model_copy(update={"scopes": [Scope(namespace="private", pull=True)]}),
    )
    assert check({"namespace": "private"}, auth(outsider)).json()["state"] == "empty"
    with app.state.store.connect() as db:
        db.execute("UPDATE memory_state_v1 SET state='retracted' WHERE trail_id='a'")
    assert check().json()["state"] == "empty"


@pytest.mark.parametrize(
    "change", ["wrong_namespace", "wrong_repo", "missing", "extra", "miss", "outage"]
)
def test_client_fails_open_to_normal_research_on_invalid_availability(
    identity, monkeypatch, change
):
    client, _, _ = identity
    value = {
        "contract": "colony.memory-availability/1",
        "namespace": "team",
        "repository_id": "repo",
        "state": "empty",
    }
    if change == "wrong_namespace":
        value["namespace"] = "private"
    if change == "wrong_repo":
        value["repository_id"] = "other"
    if change == "missing":
        del value["state"]
    if change == "extra":
        value["private"] = "secret"
    if change == "miss":
        value = {"hit": False, "reason": "no_relevant_trail"}

    def post(url, **kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["timeout"] == 1
        if change == "outage":
            raise httpx.ConnectError("private details")
        return httpx.Response(200, json=value, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    assert client.memory_availability("team", "repo") == "unknown"


def test_client_checks_credentials_and_never_sends_to_changed_endpoint(identity, monkeypatch):
    client, _, _ = identity

    def post(url, **kwargs):
        return httpx.Response(
            200,
            json={
                "contract": "colony.memory-availability/1",
                "namespace": "team",
                "repository_id": None,
                "state": "empty",
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx, "post", post)
    assert client.memory_availability("team") == "empty"
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("credential leak"))
    assert client.memory_availability("private") == "unknown"
    client.url = "https://wrong.invalid"
    assert client.memory_availability("team") == "unknown"


def test_snapshot_expires_and_explicit_lookup_never_uses_cached_empty(identity, monkeypatch):
    client, repo, _ = identity
    state, probes, asks = ["empty"], [], []
    monkeypatch.setattr(client, "memory_availability", lambda *a: probes.append(a) or state[0])
    monkeypatch.setattr(client, "ask", lambda *a, **k: asks.append(a) or {"hit": True})
    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior")
    server._availability_enabled = True

    async def check():
        first = await server.list_tools()
        assert "Previously empty" in next(t.description for t in first if t.name == "research")
        assert len(probes) == 1 and not asks
        state[0] = "present"  # Concurrent publication after snapshot, before TTL.
        result = json.loads((await server.call_tool("research", {}))[0].text)
        assert result["hit"] and len(asks) == 1
        server._availability_until = 0
        second = await server.list_tools()
        assert "Previously empty" not in next(
            t.description for t in second if t.name == "research"
        )
        assert len(probes) == 2
        state[0] = "unknown"
        server._availability_until = 0
        assert {t.name for t in await server.list_tools()} == {"read", "research"}
        assert json.loads((await server.call_tool("read", {"path": "settings.py"}))[0].text)[
            "content"
        ]

    asyncio.run(check())


def test_write_invalidates_hint_even_when_outcome_unknown(identity, monkeypatch):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *a: "empty")
    monkeypatch.setattr(client, "push", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior")
    server._availability_enabled = True

    async def check():
        page = json.loads((await server.call_tool("read", {"path": "settings.py"}))[0].text)
        result = json.loads(
            (
                await server.call_tool(
                    "publish",
                    {
                        "content": "Behavior",
                        "applicability": "settings",
                        "evidence_refs": [page["evidence_ref"]],
                    },
                )
            )[0].text
        )
        assert result["answer_unblocked"] and server._availability_state == "unknown"
        assert server._availability_until == 0
        assert json.loads((await server.call_tool("read", {"path": "settings.py"}))[0].text)[
            "content"
        ]

    asyncio.run(check())


def test_inflight_snapshot_cannot_restore_hint_after_write_invalidation(identity, monkeypatch):
    import threading

    client, repo, _ = identity
    started, release = threading.Event(), threading.Event()

    def probe(*args):
        started.set()
        assert release.wait(3)
        return "empty"

    monkeypatch.setattr(client, "memory_availability", probe)
    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior")
    server._availability_enabled = True

    async def check():
        pending = asyncio.create_task(server._refresh_availability())
        assert await asyncio.to_thread(started.wait, 3)
        server._availability_generation += 1
        server._availability_state = "unknown"
        server._availability_until = 0
        release.set()
        await pending
        assert server._availability_state == "unknown" and server._availability_until == 0

    asyncio.run(check())


def test_probe_failure_and_identity_change_never_preserve_empty_hint(identity, monkeypatch):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *a: "empty")
    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior")
    server._availability_enabled = True

    async def check():
        await server._refresh_availability()
        assert server._availability_state == "empty"
        server._availability_until = 0
        monkeypatch.setattr(
            client, "memory_availability", lambda *a: (_ for _ in ()).throw(RuntimeError())
        )
        await server._refresh_availability()
        assert server._availability_state == "unknown"
        server._availability_state = "empty"
        client.keyfile.grant.member_id = "changed"
        await server._refresh_availability()
        assert server._availability_state == "unknown"

    asyncio.run(check())


def test_newer_probe_wins_and_catalog_hints_do_not_accumulate(identity, monkeypatch):
    import threading

    client, repo, _ = identity
    first_started, release = threading.Event(), threading.Event()
    calls = []

    def probe(*args):
        calls.append(1)
        if len(calls) == 1:
            first_started.set()
            assert release.wait(3)
            return "empty"
        return "present"

    monkeypatch.setattr(client, "memory_availability", probe)
    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior")
    server._availability_enabled = True

    async def check():
        first = asyncio.create_task(server._refresh_availability())
        assert await asyncio.to_thread(first_started.wait, 3)
        await server._refresh_availability()
        release.set()
        await first
        assert server._availability_state == "present"
        monkeypatch.setattr(client, "memory_availability", lambda *a: "empty")
        server._availability_until = 0
        a = await server.list_tools()
        b = await server.list_tools()
        assert [t.model_dump() for t in a] == [t.model_dump() for t in b]
        assert (
            next(t.description for t in b if t.name == "research").count("Previously empty") == 1
        )

    asyncio.run(check())


def test_explicit_lookup_skips_probe_and_outage_checks_back_off(identity, monkeypatch):
    client, repo, _ = identity
    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior")
    server._availability_enabled = True
    probes = []
    monkeypatch.setattr(client, "memory_availability", lambda *a: probes.append(1) or "unknown")
    monkeypatch.setattr(
        client, "ask", lambda *a, **k: {"hit": False, "reason": "no_relevant_trail"}
    )

    async def check():
        await server.call_tool("research", {})
        assert not probes and server._availability_state == "unknown"
        server._availability_until = 0
        await server.list_tools()
        await server.list_tools()
        await server.call_tool("read", {"path": "settings.py"})
        assert len(probes) == 1

    asyncio.run(check())


@pytest.mark.parametrize("name,arguments", [
    ("read", {"path": "missing.py"}),
    ("read", {"offset": "invalid"}),
    ("unknown_tool", {}),
])
def test_failed_tool_still_notifies_changed_availability(identity, monkeypatch, name, arguments):
    from types import SimpleNamespace

    from mcp.server.fastmcp.exceptions import ToolError

    client, repo, _ = identity
    state, notifications = ["empty"], []
    monkeypatch.setattr(client, "memory_availability", lambda *a: state[0])
    server = TaskMCP(Workflow(client, "team", repo, read_only=True), "Explain behavior")
    server._availability_enabled = True

    class Session:
        async def send_tool_list_changed(self):
            notifications.append(1)

    monkeypatch.setattr(server, "get_context", lambda: SimpleNamespace(
        request_context=SimpleNamespace(session=Session())))

    async def check():
        await server.list_tools()
        state[0] = "present"
        server._availability_until = 0
        with pytest.raises(ToolError, match="Task tool failed"):
            await server.call_tool(name, arguments)
        assert notifications == [1]
        assert not any("Previously empty" in (t.description or "")
                       for t in await server.list_tools())
        await server.call_tool("read", {"path": "settings.py"})
        assert notifications == [1]  # No redundant catalog event for unchanged state.

    asyncio.run(check())


def test_notification_failure_preserves_tool_error_and_publication_invalidation(identity, monkeypatch):
    from types import SimpleNamespace

    from mcp.server.fastmcp.exceptions import ToolError

    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *a: "empty")
    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior")
    server._availability_enabled = True
    notifications = []

    class Session:
        async def send_tool_list_changed(self):
            notifications.append(1)
            raise RuntimeError("transport failure")

    monkeypatch.setattr(server, "get_context", lambda: SimpleNamespace(
        request_context=SimpleNamespace(session=Session())))

    async def check():
        await server.list_tools()
        with pytest.raises(ToolError, match="Task tool failed"):
            await server.call_tool("publish", {})
        assert server._availability_state == "unknown"
        assert server._availability_until == 0
        assert notifications == [1]
        assert not server._publication_attempted
        result = await server.call_tool("read", {"path": "settings.py"})
        assert json.loads(result[0].text)["content"]

    asyncio.run(check())


@pytest.mark.parametrize("states,expected", [
    (["empty"], True), (["transient", "empty"], True), (["transient", "present"], False),
    (["transient", "transient"], False), (["present"], False), (["invalid_response"], False),
    (["unauthorized"], False), (["unavailable"], False), (["invalidated"], False),
    (["deadline"], False), (["revoked"], False),
])
def test_guided_writer_retries_only_a_transient_probe(identity, monkeypatch, states, expected):
    from types import SimpleNamespace

    client, repo, _ = identity
    files = ["dispatcher.py", "policy.py", "executor.py"]
    (repo / files[0]).write_text("from executor import run\nfrom policy import config\n")
    (repo / files[1]).write_text("config = 4\n")
    (repo / files[2]).write_text("def run(): pass\n")
    now = [0.0]
    monkeypatch.setattr("colony.task_mcp.time", SimpleNamespace(monotonic=lambda: now[0]))
    charges, probes = [], []
    server = TaskMCP(
        Workflow(client, "team", repo), "How many submissions occur?",
        startup_files=files, startup_file_unit_limit=6, startup_file_admission=lambda: charges.append("list") or 5,
        read_admission=lambda: charges.append("file") or True, read_path_allowed=files.__contains__,
        read_remaining=lambda: 6 - len(charges), prepared_read_guidance=True,
    )

    def post(url, **kwargs):
        assert url.endswith("/memory/availability") and not charges
        probes.append(1)
        result = states[len(probes) - 1]
        if result == "transient":
            raise httpx.ReadTimeout("private diagnostic")
        if result == "revoked":
            server.evidence.close()
        if result == "invalidated":
            server._availability_generation += 1
        if result == "deadline":
            now[0] += 3
        body = {"contract": "colony.memory-availability/1", "namespace": "team", "repository_id": None,
                "state": "present" if result == "present" else "empty"}
        if result == "invalid_response":
            body["namespace"] = "private"
        return httpx.Response(403 if result == "unavailable" else 200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    if states == ["unauthorized"]:
        client.url = "https://wrong.invalid"
    trace = asyncio.run(server.prepare_initial_caller_trace(terminal=True))
    assert bool(trace) == server.terminal_writer_ready == expected
    assert len(probes) == (0 if states == ["unauthorized"] else len(states))
    assert charges == (["list", "file", "file", "file"] if expected else [])
    assert server.writer_probe["attempts"] == (["unauthorized"] if states == ["revoked"] else states)
    assert "private" not in json.dumps(server.writer_probe)
    if expected:
        assert server._read_remaining() == server.writer_remaining == 2
        assert server._startup_files.receipt["remaining_units"] == 5
        assert "2 left." in asyncio.run(server._initialization_instructions(""))
        assert "left." not in asyncio.run(server._initialization_instructions("reconnected"))
        assert server.reserve_terminal_publication()
        assert server.finish_terminal_writer(None)["reason"] == "writer_skipped"
        assert not server.finish_terminal_writer(None)["stored"]
    else:
        assert not server.reserve_terminal_publication()
