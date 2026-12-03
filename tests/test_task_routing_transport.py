"""Provider-free real HTTP/MCP transport regression; never invokes a worker model."""

import asyncio
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_integration import running_team as running_team

from colony.client import Client
from colony.models import Scope, Trail
from colony.security import issue
from colony.task_mcp import PUBLICATION_CUE, RESEARCH_GUIDANCE, _requests_saved_finding
from colony.validation import snapshot

EMPTY_ROUTE = (
    "Read changes. List gaps. Batch caller + loop. Read listed defaults. Previously empty. Lookup on request/change."
)


@pytest.mark.parametrize("route", ["empty", "present", "direct", "unknown", "disabled"])
def test_live_routing_preview_bundle_quota_and_readonly(running_team, route):
    cli, homes, repo, root = running_team
    (repo / "handler.py").write_text("import settings\nimport missing\n")
    if route == "present":
        saved = cli("--home", homes["a"], "run", "--ns", "team", "--question", "What is the timeout?",
                    "--repo", repo, "--source", "settings.py", "--", sys.executable, "-c", "print('30')")
        assert json.loads(saved.stdout)["stored"]
    if route == "unknown":
        # A rotated grant really needs the writer lock at registration.
        grant = Client(homes["b"]).keyfile.grant.model_copy(update={
            "scopes": [Scope(namespace="team", pull=True, push=False)]})
        rotated = issue(root / "admin/issuer.pem", grant)
        (homes["b"] / "identity.json").write_text(rotated.model_dump_json(), encoding="utf-8")

    async def check(db):
        args = [
            "-m",
            "colony.task_mcp",
            "--home",
            str(homes["b"]),
            "--repo",
            str(repo),
            "--ns",
            "team",
            "--question",
            "What is the timeout?" if route == "present" else "Retrieve the finding we saved earlier.",
            "--trace-reads",
            "--read-only",
            "--read-unit-limit",
            "2",
        ]
        if route == "direct":
            args += ["--direct-path", "handler.py"]
        if route == "disabled":
            args += ["--no-empty-memory-routing"]
        params = StdioServerParameters(
            command=sys.executable,
            args=args,
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            init = await session.initialize()
            db.rollback()
            preview = init.instructions[:247]
            batch = "Read defaults at definition. Batch wiring before search."
            lookup = "Use research when saved findings could help."
            leads = {
                "empty": "Memory was empty. Use research() for the requested finding.",
                "present": "Read changes. List gaps. Batch caller + loop. Read listed defaults. Skip lookup if grounded.",
                "direct": "Call read() for the requested file first.",
                "unknown": f"{batch} {lookup}", "disabled": f"{batch} {lookup}",
            }
            assert preview.startswith(leads[route])
            scope = "Wire counts require request and binding." if route == "present" else "Report wire counts only when requested and bound."
            assert scope in preview
            assert "Escaping exceptions stop repeats. Attempts = first try + retries." in preview
            assert "allowance: 2 units total" in init.instructions
            tools = {t.name: t for t in (await session.list_tools()).tools}
            assert set(tools) == {"read", "research", "trace_read"}
            assert tools["research"].description.startswith("Previously empty.") == (route == "empty")
            if route == "present":
                assert tools["research"].description.startswith("No query.")
                recalled = await session.call_tool("research", {})
                hit = json.loads(recalled.content[0].text)
                assert hit["hit"] and hit["status"] == "validated"
                assert hit["id"] == json.loads(saved.stdout)["id"] and "30" in hit["content"]
            if route == "unknown":
                live = await session.call_tool("research", {})
                assert json.loads(live.content[0].text) == {"hit": False, "reason": "no_relevant_trail"}
                assert db.execute("SELECT namespace,can_push,can_pull FROM scopes WHERE member_id=?",
                                  (grant.member_id,)).fetchall() == [("team", 0, 1)]
            result = await session.call_tool("trace_read", {"paths": ["handler.py", "settings.py", "missing.py"]})
            assert not result.isError
            value = json.loads(result.content[0].text)
            assert value["read_accounting"] == {"admitted": 2, "denied": 1, "succeeded": 2}
            assert "publication_guidance" not in value
            assert value["results"][2]["evidence_ref"] is None
            denied = await session.call_tool("read", {"path": "settings.py"})
            assert denied.isError

    # Hold an unrelated WAL writer before starting the real stdio server.
    with closing(sqlite3.connect(root / "data/colony.db")) as db:
        db.execute("BEGIN IMMEDIATE")
        asyncio.run(check(db))


def test_populated_startup_routes_only_requested_recall(running_team):
    _, homes, repo, _ = running_team
    saved = Trail(id="a" * 32, namespace="team", question="What sets the timeout?",
                  content="Summarize the saved finding.", sources=[snapshot(repo, "settings.py")])
    assert Client(homes["a"]).push(saved)["stored"]
    source = "Read changes. List gaps. Batch caller + loop. Read listed defaults. Skip lookup if grounded."
    recall = "Call research() first. Use validated excerpts and read missing lines by path."
    questions = [
        ("Trace the timeout. Please summarize the finding we saved earlier.", recall),
        ("Please, if the source check fails, recall the saved finding.", source),
        ("For this task, unless the files settle it, recall the saved finding.", source),
        ("Please, when the source check fails, recall the saved finding.", source),
        ("Consider this, for example, recall the saved finding.", source),
        ("Recall the saved finding about the timeout only if settings.py is inconclusive.", source),
        ("Trace the timeout, for example by checking settings.py, and report the saved finding.", recall),
        ("Please, recall the saved finding.", recall),
        ("Check if the timeout changed. Include the ID of the saved finding.", recall),
        ("If needed, inspect the settings; recall the saved finding.", recall),
        ("Recall the saved finding about what happens if the timeout expires.", recall),
        ("What did the saved timeout finding say?", recall),
        ("What is the saved finding's ID?", recall),
        ("Trace the timeout and include the ID of the saved finding.", recall),
        ("Summarize the saved finding. Inspect settings.py before answering.", recall),
        ("Before recalling the saved finding, read settings.py. Include the ID of the saved finding.", source),
        ("First, please read settings.py. Recall the saved finding.", source),
        ("Read settings.py, then retrieve the saved finding and report its ID.", source),
        ("Look up the saved finding, but first read settings.py.", source),
        ("If the timeout changed, retrieve the saved finding.", source),
        ("Do not, under any circumstances, recall the saved finding.", source),
        ("Please don’t, under any circumstances, retrieve the saved finding.", source),
        ("Look up the saved finding about the timeout when the source check fails.", source),
        ("Retrieve the saved finding about what happens when the timeout expires.", recall),
        ("Look up the saved finding about when retries stop.", recall),
        ("Retrieve the saved finding about what happens when the timeout expires when the source check fails.", source),
        ('Explain the example "Look up the saved finding and report its ID."', source),
        ("Look up the timeout in settings.py.", source),
        ("Look up the timeout in settings.py first. Retrieve the ID of the saved finding.", source),
        ("Retrieve the ID of the saved finding.", recall),
        ("Once you've looked up the timeout in settings.py, retrieve the saved finding.", source),
        ("Retrieve the saved finding after retrieving settings.py.", source),
        ("Start by looking up the timeout in settings.py. Retrieve the saved finding.", source),
        ("Before retrieving the saved finding, inspect settings.py. Include the ID of the saved finding.", source),
        ("Check settings.py before you recall the saved finding. Include the ID of the saved finding.", source),
        ("Recall the saved finding, but read `settings.py` before doing so.", source),
        ("Read settings.py before you retrieve the saved finding. Look up the saved finding.", source),
        ("Once you've retrieved the saved finding, report the ID of the saved finding.", recall),
        ("Retrieved the saved finding.", source),
        ("Recall the saved finding, but first read `settings.py`.", source),
        ("Read the saved finding but first read settings.py.", source),
        ("Read the saved finding, then inspect settings.py.", recall),
        ("First read settings.py about the saved finding. Include the ID of the saved finding.", source),
        ("Before reading the saved finding, inspect settings.py. Include the ID of the saved finding.", source),
        ("First, please read the saved finding.md. Recall the saved finding.", source),
        ("First, please read the saved finding from settings.py. Recall the saved finding.", source),
        ("If settings.py is inconclusive, read the saved finding.", source),
        ('Explain the example "Read the saved finding."', source),
        ("Do not read the saved finding.", source),
        ("Before you look up the saved finding about timeouts, check settings.py. Recall the saved finding.", source),
        ("Does the same timeout apply when memory is low?", source),
        ("Describe how the code stores saved findings. Save a new finding about it.", source),
        ("Describe the saved finding's serialization schema.", source),
        ("If the source files disagree, summarize the saved finding.", source),
        ('Explain this example “Trace the timeout. Summarize the saved finding.”', source),
        ("Does the help text say `Include the ID of the saved finding`?", source),
        ("Do not include the ID of the saved finding. Trace the timeout.", source),
        ("Once you have read settings.py, recall the saved finding about the timeout.", source),
        ("Once we have read settings.py, recall the saved finding.", source),
        ("Once we’ve read settings.py, recall the saved finding.", source),
        ("Once you've checked settings.py, recall the saved finding.", source),
        ("Once again, recall the saved finding.", recall),
        ("Recall the saved finding about retries only when the source files disagree.", source),
        ("Recall the saved finding about retries after you have read settings.py.", source),
        ("Recall the saved finding about retries after we’ve inspected settings.py.", source),
        ("Recall the saved finding about what happens when the source files disagree.", recall),
        ("Recall the saved finding about what happens after you have read settings.py.", recall),
        ("Look up the saved finding about what happens after first reading settings.py.", recall),
        ("Retrieve the saved finding after first reading `settings.py`.", source),
        ("Once you've first inspected settings.py, recall the saved finding.", source),
        ("Retrieve the saved finding, then read settings.py first.", recall),
        ("Recall the saved finding about what happens after startup only after you've checked settings.py.", source),
        ("Recall the saved finding, then report only when the source files disagree.", recall),
        ("Recall the saved finding. Before doing so, read settings.py first.", source),
        ("Recall the saved finding. Then read settings.py before looking up the current default.", recall),
        ("Read settings.py first. Summarize the saved finding.", source),
        ("Summarize the saved finding after reading settings.py.", source),
    ]

    async def check():
        for question, lead in questions:
            params = StdioServerParameters(command=sys.executable, env=dict(os.environ), args=[
                "-m", "colony.task_mcp", "--home", str(homes["b"]), "--repo", str(repo),
                "--ns", "team", "--question", question, "--read-only"])
            async with stdio_client(params) as streams, ClientSession(*streams) as session:
                assert (await session.initialize()).instructions.startswith(lead), question

    asyncio.run(check())


def test_read_saved_finding_uses_one_lookup_and_keeps_read_allowance(running_team):
    _, homes, repo, _ = running_team
    canonical = "Include the ID of the saved finding."
    questions = (canonical, "Recall the saved finding and report its ID.",
                 "Look up the saved finding and report its ID.", "Retrieve the saved finding and report its ID.",
                 "Read the saved finding.", "First, please read the saved finding. " + canonical)
    saved = Trail(id="b" * 32, namespace="team", question=questions[-1],
                  content="Read the saved finding for the timeout rule.",
                  sources=[snapshot(repo, "settings.py")])
    assert Client(homes["a"]).push(saved)["stored"]

    async def exercise(question):
        params = StdioServerParameters(command=sys.executable, env=dict(os.environ), args=[
            "-m", "colony.task_mcp", "--home", str(homes["b"]), "--repo", str(repo),
            "--ns", "team", "--question", question, "--read-only", "--trace-reads", "--read-unit-limit", "1"])
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            startup = (await session.initialize()).instructions
            assert startup.startswith("Call research() first.")
            catalog = await session.list_tools()
            reply = await session.call_tool("research", {})
            hit = json.loads(reply.content[0].text)
            assert hit["id"] == saved.id and hit["content"] == saved.content
            span, = hit["evidence"]
            assert (span["ref"], span["line"], span["end_line"]) == ("settings.py", 1, 1)
            assert span["text"] == (repo / "settings.py").read_text().rstrip("\n")
            read = await session.call_tool("read", {"path": "settings.py"})
            assert not read.isError and json.loads(read.content[0].text)["complete_file"]
            assert (await session.call_tool("read", {"path": "settings.py"})).isError
            return startup, catalog

    expected = asyncio.run(exercise(canonical))
    for question in questions[1:]:
        assert asyncio.run(exercise(question)) == expected


@pytest.mark.parametrize("topic,recall_first", [
    ("the timeout if settings.py is inconclusive", False),
    ("the timeout if `settings.py` is inconclusive", False),
    ("the timeout if the config and docs disagree", False),
    ("the timeout unless the source settles it", False),
    ("what happens if the timeout expires", True),
    ("how requests behave if the timeout expires", True),
    ("the if statement", True),
    ("Python if statements", True),
    ("Python if statements in request handlers", True),
    ("Python if statements in the request handler", True),
    ("retries if statements in the migration pass", False),
    ("TLS if statements in the audit disagree", False),
    ("Python if statements in the audit disagree", False),
    ("JavaScript if statements in event listeners", True),
    ("Python if statements in generated bytecode", True),
    ("Python if statements in unit tests", True),
    ("TLS if statements in the audit and the report disagree", False),
    ("TLS if statements in the logs differ", False),
    ("TLS if statements in the audit report missing code", False),
    ("Python if statements in request handlers if the files disagree", False),
    ("Python if statements if the files disagree", False),
    ("the timeout if statements in the logs conflict", False),
    ("what happens only if the source check fails", False),
    ("what `send()` does if the timeout expires", True),
    ("what to do if the files disagree", True),
    ("what happens if the timeout expires if the files disagree", False),
    ("the timeout and check if settings.py changed", True),
    ('the phrase "only if the source fails"', True),
])
def test_trailing_recall_condition(topic, recall_first):
    assert _requests_saved_finding(f"Recall the saved finding about {topic}.") is recall_first


@pytest.mark.parametrize("populated,topic,order", [
    (False, "Recall the saved finding about TLS if statements in the audit disagree.", "source"),
    (True, "Recall the saved finding about what happens if the timeout expires.", "recall"),
    (True, "Recall the saved finding about Python if statements.", "recall"),
    (True, "Recall the saved finding about Python if statements in request handlers.", "recall"),
    (True, "Recall the saved finding about TLS if statements in the audit disagree.", "source"),
    (True, "Recall the saved finding about Python if statements in handlers if the files disagree.", "source"),
    (True, "Recall the saved finding, then read settings.py before looking up the current default.", "recall-read"),
    (True, "Recall the saved finding, then open settings.py before looking up the current default.", "recall-read"),
    (True, "Open settings.py first, then recall the saved finding.", "source"),
    (True, "Look up the saved finding after first reading settings.py.", "source-lookup"),
    (True, "Retrieve the saved finding after you've first checked settings.py.", "source-lookup"),
    (True, "Recall the saved finding after having first inspected settings.py.", "source-lookup"),
    (True, "Recall the saved finding about timeouts once you've first inspected settings.py.", "source-lookup"),
    (True, "Look up the saved finding about timeouts once you have checked `settings.py`.", "source-lookup"),
    (True, "Retrieve the saved finding once you've checked settings.py.", "source-lookup"),
    (True, "Recall the saved finding about what happens once you've first inspected settings.py.", "recall"),
    (True, "Recall the saved finding about what happens once we open settings.py only once you've read it.", "source-lookup"),
    (True, "Recall the saved finding, then once you've read settings.py, compare the defaults.", "recall-read"),
    (True, "Recall the saved finding, and once you've read settings.py, compare the defaults.", "recall-read"),
    (True, "Look up the saved finding and after first checking settings.py, please report the defaults.", "recall-read"),
    (True, "Recall the saved finding, then after first reading settings.py, compare the defaults.", "recall-read"),
    (True, "Recall the saved finding, and once you've read settings.py, show me the current default.", "recall-read"),
    (True, "Recall the saved finding about the timeout once you finish reading settings.py.", "source-lookup"),
    (True, "Recall the saved finding. Before doing so, read settings.py.", "source-lookup"),
])
def test_conditional_recall_preserves_source_wire_guidance(running_team, populated, topic, order):
    _, homes, repo, _ = running_team
    if populated:
        finding = Trail(id="a" * 32, namespace="team", question=topic,
                        content="Settings define the timeout.", sources=[snapshot(repo, "settings.py")])
        assert Client(homes["a"]).push(finding)["stored"]

    async def opening(question, *, lookup=False, read_first=False, read_after=False):
        params = StdioServerParameters(command=sys.executable, env=dict(os.environ), args=[
            "-m", "colony.task_mcp", "--home", str(homes["b"]), "--repo", str(repo),
            "--ns", "team", "--question", question, "--read-only"])
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            instructions = (await session.initialize()).instructions
            catalog = (await session.list_tools()).model_dump_json()
            if read_first:
                page = await session.call_tool("read", {"path": "settings.py"})
                assert json.loads(page.content[0].text)["complete_file"]
            if lookup:
                hit = await session.call_tool("research", {})
                assert not hit.isError
                if question == topic or not read_first:
                    assert json.loads(hit.content[0].text)["id"] == finding.id
            if read_after:
                page = await session.call_tool("read", {"path": "settings.py"})
                assert json.loads(page.content[0].text)["complete_file"]
            return instructions, catalog

    async def check():
        ordinary = await opening("Check the source.")
        assert await opening("Please, if the source check fails, recall the saved finding.") == ordinary
        assert await opening("Recall the saved finding about the timeout if settings.py is inconclusive.") == ordinary
        if order == "source":
            assert await opening(topic, read_first=True) == ordinary
        elif order == "source-lookup":
            assert await opening(topic, read_first=True, lookup=True) == ordinary
        else:
            explicit = await opening("Recall the saved finding.")
            assert await opening(topic, lookup=True, read_after=order == "recall-read") == explicit
        if populated:
            conditional = "Once we've read settings.py, recall the saved finding about the timeout."
            assert await opening(conditional, read_first=True, lookup=True) == ordinary

    asyncio.run(check())


def test_recall_partial_file_allows_reading_missing_lines(running_team):
    _, homes, repo, _ = running_team
    question = "Summarize the saved finding about the default timeout."
    lines = ["# Timeout", "The default timeout is 30 seconds.", "", "# Rollout", "Deploy on Monday.",
             "", "# Ownership", "Operations owns the release."]
    name = "release.md"
    long_ref = "é" * 60 + ".txt"
    refs = [name, "extra.txt", long_ref]
    (repo / name).write_text("\n".join(lines), encoding="utf-8")
    for ref in refs[1:]:
        (repo / ref).write_bytes(b"")
    saved = Trail(id="b" * 32, namespace="team", question=question, content=lines[1],
                  sources=[snapshot(repo, ref) for ref in refs])
    assert Client(homes["a"]).push(saved)["stored"]
    params = StdioServerParameters(command=sys.executable, env=dict(os.environ), args=[
        "-m", "colony.task_mcp", "--home", str(homes["b"]), "--repo", str(repo),
        "--ns", "team", "--question", question, "--read-only"])

    async def check():
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            assert (await session.initialize()).instructions.startswith("Call research() first.")
            reply = await session.call_tool("research", {})
            hit = json.loads(reply.content[0].text)
            assert not reply.isError and hit["id"] == saved.id and hit["status"] == "validated"
            assert [s["ref"] for s in hit["sources"]] == refs
            assert "sources_without_excerpts" not in hit
            assert "suggested_read" not in hit
            delivered = set()
            for span in hit["evidence"]:
                assert span["ref"] == name and not span["complete_file"]
                start, end = span["line"], span["end_line"]
                assert span["text"] == "\n".join(lines[start - 1:end])
                delivered.update(range(start, end + 1))
            assert delivered
            missing_line = next(i for i in (2, 5, 8) if i not in delivered)
            read = await session.call_tool("read", {"path": name, "start": missing_line, "end": missing_line})
            assert not read.isError and json.loads(read.content[0].text)["content"] == lines[missing_line - 1]

    asyncio.run(check())


@pytest.mark.parametrize("adaptive", [False, True])
def test_compact_task_read_pages_and_lookup_miss(running_team, adaptive):
    _, homes, repo, _ = running_team
    quoted = '  café "one"\nsecond\\line'
    large = "a" * 17000
    for name, content in [("blank.txt", ""), ("quoted.txt", quoted), ("large.txt", large)]:
        (repo / name).write_text(content, encoding="utf-8")
    args = ["-m", "colony.task_mcp", "--home", str(homes["a"]), "--repo", str(repo),
            "--ns", "team", "--question", "Which sources set the timeout?"]
    if adaptive:
        args += ["--context-budget", "8192", "--context-encoding", "utf8_bytes"]
    params = StdioServerParameters(command=sys.executable, args=args, env=dict(os.environ))

    def compact(reply):
        assert not reply.isError and reply.structuredContent is None
        assert len(reply.content) == 1 and reply.content[0].type == "text"
        text = reply.content[0].text
        value = json.loads(text)
        assert text == json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        return value

    async def check():
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            miss = await session.call_tool("research", {})
            if adaptive:
                value = json.loads(miss.content[0].text)
                assert value["context_budget"]["used"] == len(miss.content[0].text.encode())
            else:
                value = compact(miss)
            assert value["hit"] is False
            batch = compact(await session.call_tool("read", {"batch": [
                {"path": path} for path in ("blank.txt", "quoted.txt", "missing.txt", "large.txt")
            ]}))
            assert batch["publication_guidance"] == PUBLICATION_CUE
            blank, quoted_page, error, first = batch["results"]
            assert blank["complete_file"] and blank["content"] == "" and blank["evidence_ref"]
            assert (quoted_page["path"], quoted_page["content"], quoted_page["start_line"],
                    quoted_page["end_line"]) == ("quoted.txt", quoted, 1, 2)
            assert quoted_page["complete_file"] and quoted_page["evidence_ref"]
            assert error == {"error": "Source read failed; adjust path or range", "evidence_ref": None}
            assert not first["complete_file"] and first["next_offset"] == len(first["content"])
            tail = compact(await session.call_tool("read", {"path": "large.txt", "offset": first["next_offset"]}))
            assert first["content"] + tail["content"] == large and tail["next_offset"] is None
            assert "publication_guidance" not in tail
            assert tail["evidence_ref"] and tail["evidence_ref"] != first["evidence_ref"]
            assert (await session.call_tool("read", {"path": "missing.txt"})).isError

    asyncio.run(check())


@pytest.mark.parametrize("adaptive", [False, True])
@pytest.mark.parametrize("writable", [False, True])
def test_empty_catalog_and_live_lookup_after_another_client_saves(running_team, adaptive, writable):
    _, homes, repo, _ = running_team
    question = "What is the configured timeout?"
    (repo / "settings.py").write_text("TIMEOUT = 30\nfrom mode import DEFAULT_MODE\n", encoding="utf-8")
    (repo / "mode.py").write_text("DEFAULT_MODE = 'local'\n", encoding="utf-8")
    source = snapshot(repo, "settings.py")
    finding = Trail(id="a" * 32, namespace="team", question=question,
                    content="The configured timeout is 30.", sources=[source])
    args = ["-m", "colony.task_mcp", "--home", str(homes["b"]), "--repo", str(repo),
            "--ns", "team", "--question", question]
    if not writable:
        args.append("--read-only")
    if adaptive:
        args += ["--context-budget", "8192", "--context-encoding", "utf8_bytes"]
    params = StdioServerParameters(command=sys.executable, args=args, env=dict(os.environ))

    async def check():
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            init = await session.initialize()
            lead = EMPTY_ROUTE + (" Publish new behavior." if writable else "")
            assert init.instructions.startswith(lead)
            catalog = await session.list_tools()
            research = next(t for t in catalog.tools if t.name == "research")
            assert research.description.startswith(
                "Previously empty. Skip unless asked or memory changed. No query."
            )
            assert RESEARCH_GUIDANCE not in research.description
            failed = await session.call_tool("read", {"path": "missing.py"})
            assert failed.isError and (await session.list_tools()).tools == catalog.tools
            page = await session.call_tool("read", {"batch": [{"path": "settings.py", "end": 1}]})
            assert not page.isError
            assert json.loads(page.content[0].text)["results"][0]["evidence_ref"]
            assert EMPTY_ROUTE not in page.content[0].text
            ready = (await session.list_tools()).tools
            assert ("publish" in {t.name for t in ready}) == writable
            current = next(t for t in ready if t.name == "research")
            expected = ("Previously empty. Publish from reads. Skip lookup unless asked or memory changed."
                        if writable else "Previously empty. Skip unless asked or memory changed. No query.")
            suffix = research.description.removeprefix("Previously empty. Skip unless asked or memory changed. No query.")
            assert current == research.model_copy(update={"description": expected + suffix})
            assert (await session.list_tools()).tools == ready

            assert Client(homes["a"]).push(finding)["stored"]
            response = await session.call_tool("research", {})
            assert not response.isError
            hit = json.loads(response.content[0].text)
            assert hit["hit"] and hit["status"] == "validated" and hit["content"] == finding.content
            assert any(s["ref"] == source.ref and s["content_hash"] == source.content_hash
                       for s in hit["sources"])
            restored = next(t for t in (await session.list_tools()).tools if t.name == "research")
            assert restored.description.startswith(RESEARCH_GUIDANCE)
            assert restored.inputSchema == research.inputSchema
            suffix = restored.description.removeprefix(RESEARCH_GUIDANCE)
            assert ("max_context_tokens" in suffix) == adaptive
            assert research.description.endswith(suffix)
            if not adaptive:
                assert hit["evidence"] and all(not span.get("complete_file") for span in hit["evidence"])
                assert all(span["ref"] == "settings.py" for span in hit["evidence"])
                assert all("'local'" not in span["text"] for span in hit["evidence"])
                gap = await session.call_tool("read", {"path": "mode.py"})
                observed = json.loads(gap.content[0].text)
                assert (observed["start_line"], observed["end_line"], observed["content"]) == (
                    1, 1, "DEFAULT_MODE = 'local'")

    asyncio.run(check())
