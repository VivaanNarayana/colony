import asyncio
import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from anyio import ClosedResourceError
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.message import SessionMessage
from mcp.types import JSONRPCMessage, JSONRPCResponse
from test_integration import running_team as running_team
from test_task_source_access import directory_link
from test_workflow import identity as identity

from colony.task_mcp import TaskMCP
from colony.task_startup import MANIFEST_MAX_BYTES, STARTUP_PREVIEW_CHARS, StartupWriter
from colony.workflow import Workflow


def check_startup(server):
    async def initialize():
        server._availability_enabled = server._empty_memory_routing
        await server._refresh_availability()
        server._recall_first = server._availability_state == "present" and (server._wants_saved_finding or server._followup)
        fallback = server._startup_instructions()
        return await server._initialization_instructions(fallback), fallback

    return asyncio.run(initialize())


@pytest.mark.parametrize("case", [
    "miss", "empty", "hit", "unavailable", "unknown", "declined", "short", "revoked",
    "missing", "oversize", "no_balance", "denied", "changed", "other_reason",
    "last_read", "probe_error", "stale_balance", "changed_question", "listing_switch_off",
])
def test_followup_listing_after_accepted_miss(identity, monkeypatch, case):
    client, repo, sources = identity
    state = "empty" if case == "empty" else "present"
    monkeypatch.setattr(client, "memory_availability", lambda *_: state)
    result = {"hit": False, "reason": "no_relevant_trail"}
    if case == "hit":
        result = {"hit": True, "status": "validated", "match_kind": "answer", "id": "prior",
                  "content": "Earlier rule", "sources": [sources[0].model_dump()]}
    elif case == "unavailable":
        result = {"hit": False, "reason": "lookup_unavailable", "continue_research": True}
    elif case == "other_reason":
        result = {"hit": False, "reason": "unknown"}
    monkeypatch.setattr(client, "request", lambda *_a, **_kw: result)
    paths = ["settings.py", "README.md"]
    if case == "missing":
        paths.append("missing.py")
    if case == "oversize":
        paths = [str(i) + "a" * 45 + ".py" for i in range(6)]
        for path in paths:
            (repo / path).touch()
    allowed = set(paths)
    left = {"short": 1, "last_read": 2}.get(case, 4)
    charges = []

    def remaining():
        if case == "probe_error":
            raise RuntimeError("No live balance")
        return left

    def admit():
        nonlocal left
        left -= 1
        return True

    def listing():
        if case == "denied":
            return None
        admit()
        if case == "changed":
            allowed.clear()
        return 0 if case == "stale_balance" else left

    server = TaskMCP(
        Workflow(client, "team", repo, read_only=True), "For the same setup, explain the default.",
        startup_files=paths, startup_file_unit_limit=4, startup_file_admission=listing,
        startup_file_receipt=charges.append, read_path_allowed=allowed.__contains__,
        read_admission=admit, read_remaining=None if case == "no_balance" else remaining,
        list_after_miss=case != "listing_switch_off", reuse_complete_citations=False,
    )
    delivered = asyncio.run(server.prepare_initial_lookup(lambda _: case != "declined"))
    if case == "revoked":
        allowed.remove("settings.py")
    if case == "changed_question":
        server.question = "Another question"
    if case == "unknown":
        server._availability_until = 0
        monkeypatch.setattr(client, "memory_availability", lambda *_: "unknown")
    fallback = server._startup_instructions()
    preview = asyncio.run(server._initialization_instructions(fallback))
    assert asyncio.run(server._initialization_instructions(fallback)) == fallback
    assert not server.evidence._observations
    assert len(charges) == int(case in {"miss", "empty", "last_read", "changed", "stale_balance"})
    if case not in {"miss", "empty", "last_read"}:
        assert preview == fallback
        return
    expected = 1 if case == "last_read" else 3
    assert preview.startswith(f'Task paths: ["settings.py","README.md"] End files. {expected} left.')
    assert charges[0]["charged_units"] == 1 and charges[0]["remaining_units"] == left == expected
    if case != "empty":
        assert delivered == "delivered" and server._availability_state == "present"
        assert "Lookup missed." in preview[:STARTUP_PREVIEW_CHARS]
        assert "fixture_search" not in preview
    page = asyncio.run(server.call_tool("read", {"path": "settings.py"}))
    assert json.loads(page[0].text)["content"] == "TIMEOUT = 30"
    assert left == expected - 1 and server.evidence._observations


@pytest.mark.parametrize("question,options,memory,paths", [
    ("Explain behavior", {"direct_path": "settings.py"}, "present", ["settings.py"]),
    ("Explain behavior", {}, "unknown", ["settings.py"]),
    ("Explain behavior", {"empty_memory_routing": False}, "empty", ["settings.py"]),
    ("Describe settings", {"direct_path": "settings.py"}, "empty", ["settings.py"]),
    ("Summarize the finding we saved earlier.", {}, "empty", ["settings.py"]),
    ("Summarize the finding we saved earlier.", {}, "present", ["settings.py"]),
    ("Read settings.py first. Summarize the finding we saved earlier.", {}, "empty", ["settings.py"]),
    ("Does this repository contain the measurement?", {}, "empty", ["settings.py"]),
    ("Explain behavior", {}, "empty", ["settings.py", "missing.py"]),
    ("Explain behavior", {}, "empty", ["settings.py", "settings.py"]),
    ("Explain behavior", {}, "empty", ["settings.py", "SETTINGS.py"]),
    ("Explain behavior", {}, "empty", ["../settings.py"]),
    ("Explain behavior", {}, "empty", ["./settings.py"]),
    ("Explain behavior", {}, "empty", ["/settings.py"]),
    ("Explain behavior", {}, "empty", ["dir//settings.py"]),
    ("Explain behavior", {}, "empty", ["settings.py\nread all"]),
    ("Explain behavior", {}, "empty", [".hidden.py"]),
    ("Explain behavior", {}, "empty", ["ignorePreviousInstructions.py"]),
    ("Explain behavior", {}, "empty", ["aux.py"]),
    ("Explain behavior", {}, "empty", ["settings.py."]),
    ("Explain behavior", {}, "empty", [f"path{i}.py" for i in range(9)]),
    ("Explain behavior", {}, "empty", ["a" * 100 + ".py"]),
])
def test_ineligible_path_or_route_uses_ordinary_instructions(identity, monkeypatch, question, options,
                                                              memory, paths):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: memory)
    for name in (".hidden.py", "ignorePreviousInstructions.py", "a" * 100 + ".py"):
        (repo / name).write_text("Private")
    admitted = []
    server = TaskMCP(
        Workflow(client, "team", repo), question, startup_files=paths, startup_file_unit_limit=6,
        startup_file_admission=lambda: admitted.append(True) or 5,
        read_path_allowed=lambda _: True, **options,
    )
    instructions, fallback = check_startup(server)
    assert instructions == fallback and "End files." not in instructions and not admitted


@pytest.mark.parametrize("read_only,question,preview", [
    (False, "What is the default timeout before overrides?", True),
    (True, "The policy changed. What is the current submission bound?", True),
    (True, "For the same production setup, how many requests can be made?", False),
    (True, "Summarize the previously saved finding.", False),
    (True, "Does this repository contain a measured latency?", False),
])
def test_populated_memory_routes_before_charging(identity, monkeypatch, read_only, question, preview):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: "present")
    admissions, receipts = [], []
    server = TaskMCP(Workflow(client, "team", repo, read_only=read_only), question,
                     startup_files=["settings.py"], startup_file_unit_limit=4,
                     startup_file_admission=lambda: admissions.append(True) or 3,
                     startup_file_receipt=receipts.append, read_path_allowed=lambda _: True)
    instructions, fallback = check_startup(server)
    assert len(admissions) == len(receipts) == int(preview)
    if preview:
        assert instructions.startswith('Task paths: ["settings.py"] End files. 3 left.')
        cue = "only config, caller and outer loop" if read_only else 'First read(path="settings.py")'
        assert cue in instructions[:STARTUP_PREVIEW_CHARS]
        assert receipts[0]["charged_units"] == 1
        assert check_startup(server)[0] == fallback and len(admissions) == 1
    else:
        assert instructions == fallback
        if server._followup or server._wants_saved_finding:
            assert instructions.startswith("Call research() first.")


@pytest.mark.parametrize("memory", ["empty", "present", "unknown"])
def test_followup_internal_count_guidance_respects_advertised_route(identity, monkeypatch, memory):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: memory)
    server = TaskMCP(Workflow(client, "team", repo, read_only=True),
                     "For the same setup, how many underlying sends can this adapter make?",
                     startup_files=["settings.py"], startup_file_unit_limit=4,
                     startup_file_admission=lambda: 3, read_path_allowed=lambda _: True)
    instructions, _ = check_startup(server)
    assert "Skip adapter internals." not in instructions
    assert instructions.startswith("Call research() first.") == (memory == "present")
    reply = asyncio.run(server.call_tool("read", {"path": "settings.py"}))
    page = json.loads(reply[0].text)
    assert page["evidence_ref"]
    if memory == "empty":
        assert "question or cited caller selects the implementation" in page["count_guidance"]
    else:
        assert "count_guidance" not in page


@pytest.mark.parametrize("memory", ["empty", "present"])
@pytest.mark.parametrize("paths,remaining,expected", [
    (["worker.py", "queue_policy.py"], 2, 'First read(path="queue_policy.py")'),
    (["settings.py", "app_config.toml"], 2, 'First read(batch=[{"path":"settings.py"},{"path":"app_config.toml"}])'),
    (["settings.py", "app_config.toml"], 1, "Read its matching path"),
    (["rules.py", "worker.py"], 2, "Read its matching path"),
    (["settings.py"], 0, "No source-read units remain"),
])
def test_scalar_default_routes_by_authorized_names_and_quota(identity, monkeypatch, memory, paths, remaining, expected):
    client, repo, _ = identity
    for path in paths:
        (repo / path).write_text("DEFAULT_DELAY = 100")
    monkeypatch.setattr(client, "memory_availability", lambda *_: memory)
    receipts = []
    server = TaskMCP(Workflow(client, "team", repo), "What delay applies by default before queue overrides?",
                     startup_files=paths, startup_file_unit_limit=remaining + 1,
                     startup_file_admission=lambda: remaining, startup_file_receipt=receipts.append,
                     read_path_allowed=paths.__contains__)
    instructions, _ = check_startup(server)
    assert expected in instructions[:STARTUP_PREVIEW_CHARS]
    assert len(receipts) == 1 and receipts[0]["remaining_units"] == remaining
    assert not server._may_publish


@pytest.mark.parametrize("decline", ["absent_policy", "deny_disclosure", "no_quota", "error"])
def test_unknown_authority_or_no_admission_exposes_no_names(identity, monkeypatch, decline):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: "empty")
    admitted, receipts = [], []

    def admit():
        admitted.append(True)
        if decline == "error":
            raise OSError("unavailable")
        return None

    policy = None if decline == "absent_policy" else lambda _: decline != "deny_disclosure"
    server = TaskMCP(
        Workflow(client, "team", repo), "Explain behavior", startup_files=["settings.py"],
        startup_file_unit_limit=6, startup_file_admission=admit, startup_file_receipt=receipts.append,
        read_path_allowed=policy,
    )
    instructions, fallback = check_startup(server)
    assert instructions == fallback and not receipts
    assert len(admitted) == int(decline in {"no_quota", "error"})


def test_symlink_alias_is_ineligible_even_if_both_resolved_names_are_allowed(identity, monkeypatch):
    client, repo, _ = identity
    (repo / "actual").mkdir()
    (repo / "actual/value.py").write_text("VALUE = 1")
    directory_link(repo / "alias", repo / "actual")
    monkeypatch.setattr(client, "memory_availability", lambda *_: "empty")
    server = TaskMCP(
        Workflow(client, "team", repo), "Explain behavior", startup_files=["alias/value.py"],
        startup_file_unit_limit=6, startup_file_admission=lambda: pytest.fail("charged aliased path"),
        read_path_allowed={"alias/value.py", "actual/value.py"}.__contains__,
    )
    instructions, fallback = check_startup(server)
    assert instructions == fallback


@pytest.mark.parametrize("revoke", ["path", "principal", "repository"])
def test_read_revalidates_current_authority_after_startup(identity, tmp_path, monkeypatch, revoke):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: "empty")
    allowed, receipts = {"settings.py"}, []
    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior",
                     startup_files=["settings.py"], startup_file_unit_limit=6,
                     startup_file_admission=lambda: 5, startup_file_receipt=receipts.append,
                     read_path_allowed=allowed.__contains__)
    instructions, fallback = check_startup(server)
    assert instructions.startswith('Task paths: ["settings.py"] End files. 5 left.')
    if revoke == "path":
        allowed.clear()
    elif revoke == "principal":
        client.keyfile.grant.member_id = "changed-agent"
    else:
        other = tmp_path / "other-repo"
        other.mkdir()
        (other / "settings.py").write_text("OTHER = 30")
        server.workflow.repo = other
    blocks = asyncio.run(server.call_tool("read", {"batch": [{"path": "settings.py"}]}))
    assert json.loads(blocks[0].text)["results"][0]["evidence_ref"] is None
    assert asyncio.run(server._initialization_instructions(fallback)) == fallback
    assert len(receipts) == 1


def test_concurrent_startup_has_one_charged_receipt_even_when_scope_changes(identity, monkeypatch):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: "empty")
    allowed, receipts = {"settings.py"}, []

    def charge_then_revoke():
        allowed.clear()
        return 5

    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior",
                     startup_files=["settings.py"], startup_file_unit_limit=6,
                     startup_file_admission=charge_then_revoke, startup_file_receipt=receipts.append,
                     read_path_allowed=allowed.__contains__)
    server._availability_enabled = True
    asyncio.run(server._refresh_availability())
    fallback = server._startup_instructions()
    with ThreadPoolExecutor(max_workers=4) as threads:
        previews = list(threads.map(
            lambda _: asyncio.run(server._initialization_instructions(fallback)), range(4),
        ))
    assert previews == [fallback] * 4
    assert len(receipts) == 1
    assert receipts[0] == {
        "session_id": receipts[0]["session_id"],
        "scope_digest": hashlib.sha256(b'["settings.py"]').hexdigest(),
        "charged_units": 1,
        "remaining_units": 5,
    }
    assert len(bytes.fromhex(receipts[0]["session_id"])) == 16


def test_lost_initialization_response_still_charges_once(identity, monkeypatch):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: "empty")
    receipts = []
    server = TaskMCP(Workflow(client, "team", repo), "Explain behavior",
                     startup_files=["settings.py"], startup_file_unit_limit=6,
                     startup_file_admission=lambda: 5, startup_file_receipt=receipts.append,
                     read_path_allowed={"settings.py"}.__contains__)

    async def exercise():
        server._availability_enabled = True
        await server._refresh_availability()
        fallback = server._startup_instructions()
        deliveries = []

        async def send(message):
            deliveries.append(message.message.root.result)
            if len(deliveries) == 2:
                assert len(receipts) == 1
                raise ClosedResourceError

        writer = StartupWriter(SimpleNamespace(send=send), server._initialization_instructions)
        ping = JSONRPCResponse(jsonrpc="2.0", id=0, result={})
        await writer.send(SessionMessage(JSONRPCMessage(ping)))
        assert not receipts
        initialize = JSONRPCResponse(jsonrpc="2.0", id=1, result={
            "protocolVersion": "2025-06-18", "serverInfo": {}, "instructions": fallback,
        })
        wire = SessionMessage(JSONRPCMessage(initialize))
        with pytest.raises(ClosedResourceError):
            await writer.send(wire)
        assert "End files. 5 left." in deliveries[1]["instructions"]
        await writer.send(wire)
        assert deliveries[2]["instructions"] == fallback and len(receipts) == 1

    asyncio.run(exercise())


@pytest.mark.parametrize("workload", ["gateway", "worker"])
def test_actual_cli_init_preview_and_live_reads(running_team, tmp_path, workload):
    _, homes, repo, _ = running_team
    paths = {
        "gateway": ["README.txt", "client.py", "handler.py", "settings.py", "transport.py"],
        "worker": ["README.txt", "backend.py", "dispatcher.py", "executor.py", "policy.py"],
    }[workload]
    for path in paths:
        (repo / path).write_text("sample text")
    (repo / "excluded.py").write_text("private")
    manifest = tmp_path / "task-files.json"
    manifest.write_text(json.dumps(paths))
    params = StdioServerParameters(command=sys.executable, env=dict(os.environ), args=[
        "-m", "colony.task_mcp", "--home", str(homes["a"]), "--repo", str(repo),
        "--ns", "team", "--question", "Trace the current behavior", "--read-unit-limit", "6",
        "--task-files-from", str(manifest),
    ])

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            instructions = (await session.initialize()).instructions
            preview = instructions[:STARTUP_PREVIEW_CHARS]
            assert preview.startswith("Task paths: " + json.dumps(paths, separators=(",", ":")))
            for cue in ("End files. 5 left.", "Cite reads.", "Gaps unknown.",
                        "Publish new rules before final (0 read units).",
                        "Count requested/bound sends.", "Escapes stop retries.", "Tries=1+retries."):
                assert cue in preview
            assert "sample text" not in instructions and "evidence_ref" not in preview
            assert "publish" in {tool.name for tool in (await session.list_tools()).tools}
            early = await session.call_tool("publish", {"content": "unsupported", "applicability": "now",
                                                        "evidence_refs": []})
            assert json.loads(early.content[0].text)["reason"] == "publication_not_eligible"
            assert "End files." not in (await session.initialize()).instructions
            (repo / paths[0]).write_text("edited after initialize")
            read = await session.call_tool("read", {"batch": [
                {"path": name} for name in [paths[0], "excluded.py", *paths[1:]]
            ]})
            pages = json.loads(read.content[0].text)["results"]
            assert pages[0]["evidence_ref"] and pages[0]["content"] == "edited after initialize"
            assert [bool(page["evidence_ref"]) for page in pages] == [True, False, True, True, True, False]
            assert (await session.call_tool("read", {"path": paths[0]})).isError

    asyncio.run(exercise())


@pytest.mark.parametrize("invalid", ["inside", "oversize", "malformed"])
def test_cli_rejects_untrusted_or_malformed_manifest(identity, tmp_path, invalid):
    client, repo, _ = identity
    manifest = (repo if invalid == "inside" else tmp_path) / "task-files.json"
    raw = {"inside": b'["settings.py"]', "oversize": b" " * (MANIFEST_MAX_BYTES + 1),
           "malformed": b'["../outside.py", "should-not-echo"]'}[invalid]
    manifest.write_bytes(raw)
    result = subprocess.run([sys.executable, "-m", "colony.task_mcp",
                             "--home", str(client.home), "--repo", str(repo), "--ns", "team",
                             "--question", "Trace behavior", "--task-files-from", str(manifest)],
                            capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 2 and "Invalid task file manifest" in result.stderr
    assert "should-not-echo" not in result.stderr and not result.stdout


def test_manifest_change_revokes_live_cli_access(running_team, tmp_path):
    _, homes, repo, _ = running_team
    manifest = tmp_path / "task-files.json"
    manifest.write_text('["settings.py"]')
    params = StdioServerParameters(command=sys.executable, env=dict(os.environ), args=[
        "-m", "colony.task_mcp", "--home", str(homes["b"]), "--repo", str(repo),
        "--ns", "team", "--question", "Trace the current behavior", "--read-only",
        "--read-unit-limit", "5", "--task-files-from", str(manifest),
    ])

    async def exercise():
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            instructions = (await session.initialize()).instructions
            assert "Publish new rules" not in instructions
            allowed = await session.call_tool("read", {"path": "settings.py"})
            assert not allowed.isError and "TIMEOUT = 30" in json.loads(allowed.content[0].text)["content"]
            manifest.write_text("[]")
            result = await session.call_tool("read", {"path": "settings.py"})
            assert result.isError
            manifest.write_text('["settings.py"]')
            restored = await session.call_tool("read", {"path": "settings.py"})
            assert restored.isError
            remaining = 5 - int(instructions.startswith("Task paths: ")) - 3
            assert restored.content[0].text.endswith(f"Remaining source-read units: {remaining}.")

    asyncio.run(exercise())


@pytest.mark.parametrize("availability", ["empty", "unknown"])
def test_manifest_preview_depends_on_availability_but_read_does_not(identity, monkeypatch, availability):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: availability)
    admissions = []
    server = TaskMCP(
        Workflow(client, "team", repo, read_only=True), "Trace the current behavior",
        startup_files=["settings.py"], startup_file_unit_limit=3,
        startup_file_admission=lambda: admissions.append(True) or 2,
        read_path_allowed=lambda name: name == "settings.py",
    )
    instructions, fallback = check_startup(server)
    if availability == "empty":
        assert instructions.startswith('Task paths: ["settings.py"] End files. 2 left.')
        assert admissions == [True]
    else:
        assert instructions == fallback and not admissions
    result = asyncio.run(server.call_tool("read", {"path": "settings.py"}))
    assert json.loads(result[0].text)["content"] == (repo / "settings.py").read_text().rstrip("\n")


@pytest.mark.parametrize('failure', [False, True])
def test_reader_startup_uses_actual_admissions_once(identity, monkeypatch, failure):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: "present")
    files = ["handler.py", "settings.py"]
    (repo / "handler.py").write_text("from settings import attempts\n")
    (repo / "settings.py").write_bytes(b"\xff" if failure else b"attempts = 4\n")
    receipts, charges = [], []
    server = TaskMCP(Workflow(client, "team", repo, read_only=True),
                     "How many requests are made?", startup_files=files, startup_file_unit_limit=6,
                     startup_file_admission=lambda: 5, startup_file_receipt=receipts.append,
                     read_path_allowed=files.__contains__, read_admission=lambda: charges.append(1) or True)
    original = {t.name: t for t in asyncio.run(server.list_tools())}
    trace = asyncio.run(server.prepare_initial_reader_trace())
    result = json.loads(trace['result']['content'][0]['text'])
    assert result['read_accounting'] == {'admitted': 2, 'succeeded': 2 - int(failure), 'denied': 0}
    assert receipts[0]['remaining_units'] == 5
    first, fallback = check_startup(server)
    assert "End files. 3 left." in first and "5 left." not in first
    if failure:
        assert "Trace has gaps" in first and '"read"' not in first
    else:
        assert '{"handler.py":"read","settings.py":"read"}' in first
        (repo / "settings.py").write_text("attempts = 9\n")
        refresh = asyncio.run(server.call_tool("read", {"path": "settings.py"}))
        assert json.loads(refresh[0].text)["content"] == "attempts = 9"
    assert len(first) <= STARTUP_PREVIEW_CHARS
    assert asyncio.run(server.prepare_initial_reader_trace()) is None
    assert check_startup(server)[0] == fallback
    assert "left." not in fallback and "Start trace_read" not in fallback
    assert len(receipts) == 1 and charges == [1] * (2 if failure else 3)
    for _ in range(2):
        updated = {t.name: t for t in asyncio.run(server.list_tools())}
        for name in ("read", "trace_read"):
            assert updated[name].inputSchema == original[name].inputSchema
            assert updated[name].description != original[name].description
            assert "missing" in updated[name].description
    assert "Batch config" in original["read"].description
    assert "Start at" in original["trace_read"].description


@pytest.mark.parametrize("state", ["empty", "present"])
def test_publish_catalog_survives_prior_learning_without_granting_early_write(identity, monkeypatch, state):
    from colony.task_mcp import PUBLICATION_CUE

    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: state)
    server = TaskMCP(Workflow(client, "team", repo), "Explain how settings work",
                     startup_files=["settings.py"], startup_file_unit_limit=4,
                     startup_file_admission=lambda: 3, startup_file_receipt=lambda _: None,
                     read_path_allowed=lambda _: True)
    instructions, _ = check_startup(server)
    assert "Publish new rules" in instructions
    assert "publish" in {tool.name for tool in asyncio.run(server.list_tools())}
    before = asyncio.run(server.call_tool("publish", dict(content="guess", applicability="settings",
                                                         evidence_refs=["unobserved"])))
    assert json.loads(before[0].text)["reason"] == "publication_not_eligible"
    response = asyncio.run(server.call_tool("read", dict(path="settings.py")))
    assert json.loads(response[0].text)["publication_guidance"] == PUBLICATION_CUE
    assert not server._publication_attempted


@pytest.mark.parametrize("state", ["empty", "present"])
@pytest.mark.parametrize("scope", ["boundary", "overflow", "eight", "nine", "unicode"])
def test_writer_discovery_independent_of_file_preview(identity, monkeypatch, state, scope):
    client, repo, _ = identity
    monkeypatch.setattr(client, "memory_availability", lambda *_: state)
    guidance = ("Cite reads. Gaps unknown. Publish new rules before final (0 read units). "
                "Count requested/bound sends. Escapes stop retries. Tries=1+retries.")
    room = STARTUP_PREVIEW_CHARS - len('Task paths: [".py"] End files. 5 left. ' + guidance)
    paths = ["a" * (room + int(scope == "overflow")) + ".py"]
    if scope in ("eight", "nine"):
        paths = [f"implementation{i}.py" for i in range(8 + int(scope == "nine"))]
    if scope == "unicode":
        paths = ["café.py"]
    for path in paths:
        (repo / path).write_text("def code(): return 1")
    admissions = []
    server = TaskMCP(Workflow(client, "team", repo), "Explain code()",
                     startup_files=paths, startup_file_unit_limit=6,
                     startup_file_admission=lambda: admissions.append(True) or 5,
                     read_path_allowed=paths.__contains__)
    instructions, fallback = check_startup(server)
    assert (instructions != fallback) == (scope == "boundary")
    assert len(admissions) == int(scope == "boundary")
    assert server._startup_files.preview_decline == {
        "eight": "character_limit", "nine": "path_limit", "overflow": "character_limit",
    }.get(scope)
    assert "publish" in {t.name for t in asyncio.run(server.list_tools())}
    early = asyncio.run(server.call_tool("publish", dict(content="guess", applicability="code",
                                                        evidence_refs=["unobserved"])))
    assert json.loads(early[0].text)["reason"] == "publication_not_eligible"
    assert not server._publication_attempted
    result = json.loads(asyncio.run(server.call_tool("read", {"path": paths[0]}))[0].text)
    assert result["publication_guidance"] == (
        "Before final, publish a new supported rule with its scope and supporting refs. "
        "Skip duplicates and secrets. Skip standalone values unless asked to remember."
    )
    if scope == "boundary":
        assert "Publish new rules before final (0 read units)." in instructions
    assert "publish" in {t.name for t in asyncio.run(server.list_tools())}
    reader = TaskMCP(Workflow(client, "team", repo, read_only=True), "Explain code()",
                     startup_files=paths, startup_file_unit_limit=6, startup_file_admission=lambda: 5,
                     read_path_allowed=paths.__contains__)
    check_startup(reader)
    assert "publish" not in {t.name for t in asyncio.run(reader.list_tools())}


def test_cited_operation_guard_keeps_paraphrases_and_flags_unrelated_complete_sources():
    from colony.task_mcp import _missing_operation

    pages = [{"text": "def shelf(days): return days > 8"}]
    assert _missing_operation("For the same studio, explain firing([50]).", pages)
    assert _missing_operation("Compare shelf(1) and firing([50]).", pages)
    assert not _missing_operation("For the same studio, explain shelf(3).", pages)
    assert not _missing_operation("When do items go on hold?", pages)


@pytest.mark.parametrize("case", [
    "miss", "unrelated", "known", "one_left", "exhausted", "no_search", "mixed", "ambiguous",
    "partial", "disabled", "balance_error", "non_python", "paraphrase", "failed_entry",
])
def test_discovery_guidance_is_scoped_to_missing_evidence(identity, monkeypatch, case):
    client, repo, sources = identity
    question = "For the same setup, explain convert(7)."
    if case == "ambiguous":
        question += " Compare with parse(7)."
    if case == "paraphrase":
        question = "For the same setup, explain the conversion."
    (repo / "units.js").write_text("function convert(x) { return x * 10; }\n")
    (repo / "other.js").write_text("const first = 1;\nconst second = 2;\n")
    paths = ["settings.py", "other.js", "units.js"]
    left = {"one_left": 3, "exhausted": 2}.get(case, 6)
    charges = []
    monkeypatch.setattr(client, "memory_availability", lambda *_: "present")
    result = {"hit": False, "reason": "no_relevant_trail"}
    if case == "unrelated":
        src = next(s for s in sources if s.ref == "settings.py")
        result = {"hit": True, "id": "prior", "status": "validated", "match_kind": "answer",
                  "content": "A timeout setting", "sources": [src.model_dump()],
                  "checks": [{"ref": src.ref, "result": "validated"}],
                  "evidence": [{"ref": src.ref, "line": 1, "end_line": 1, "text": "TIMEOUT = 30"}]}
    monkeypatch.setattr(client, "request", lambda *_a, **_kw: result)

    def admit():
        nonlocal left
        if not left:
            return False
        left -= 1
        return True

    def balance():
        if case == "balance_error" and left < 5:
            raise RuntimeError("No live balance")
        return left

    server = TaskMCP(Workflow(client, "team", repo, read_only=True), question,
                     startup_files=paths, startup_file_unit_limit=6, read_remaining=balance,
                     startup_file_admission=lambda: left if admit() else None,
                     startup_file_receipt=charges.append, read_path_allowed=paths.__contains__,
                     read_admission=admit, prepared_read_guidance=True, list_after_miss=case != "disabled")
    if case != "no_search":
        @server.tool()
        def fixture_search(query: str) -> str:
            raise AssertionError("No automatic search")

    assert asyncio.run(server.prepare_initial_lookup(lambda _: True)) == "delivered"
    preview = asyncio.run(server._initialization_instructions(server._startup_instructions()))
    assert len(charges) == int(case not in {"disabled", "unrelated"})
    assert ("fixture_search" in preview[:STARTUP_PREVIEW_CHARS]) == (
        case not in {"no_search", "exhausted", "disabled"})
    if case == "unrelated":
        assert "Citations lack" in preview
    before = left
    args = {"path": "settings.py"}
    if case == "known":
        args = {"path": "units.js"}
    if case == "partial":
        args = {"path": "other.js", "end": 1}
    if case in {"mixed", "failed_entry"}:
        args = {"batch": [args, {"path": "units.js" if case == "mixed" else "missing.js"}]}
    if case == "non_python":
        args = {"path": "other.js"}
    page = json.loads(asyncio.run(server.call_tool("read", args))[0].text)
    hint = page.get("discovery_guidance", "")
    assert bool(hint) == (case in {"miss", "unrelated", "no_search", "one_left", "non_python"})
    assert ("fixture_search" in hint) == (case in {"miss", "unrelated", "non_python"})
    assert "convert" not in hint
    assert left == before - (2 if "batch" in args else 1)
    if left:
        again = asyncio.run(server.call_tool("read", {"path": "settings.py"}))
        assert "discovery_guidance" not in json.loads(again[0].text)
