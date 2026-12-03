"""Verify prerequisite ownership and lookup costs through the populated task client."""

import asyncio
import json
from contextlib import nullcontext
from urllib.parse import urlsplit

import anyio
import httpx
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams
from test_compact_delivery import transport as transport

from colony.models import Trail
from colony.task_mcp import TaskMCP
from colony.validation import snapshot
from colony.workflow import Workflow

RECALL = "Recall the saved finding."
SOURCE = "Check the source."
LEADS = {RECALL: "Call research() first.", SOURCE: "Read changes."}
CASES = [
    pytest.param("Recall the saved finding, and once you've read settings.py, show me the current default.",
                 RECALL, id="later-show"),
    pytest.param("Recall the saved finding about the timeout once you finish reading settings.py.",
                 SOURCE, id="finish-reading"),
    pytest.param("Recall the saved finding. Before doing so, read settings.py.",
                 SOURCE, id="before-doing-so"),
    pytest.param("Recall the saved finding, and once you've read settings.py, compare the defaults.",
                 RECALL, id="later-compare"),
    pytest.param("Recall the saved finding, and after checking settings.py, please give me the current default.",
                 RECALL, id="later-give"),
    pytest.param("Recall the saved finding only once you've read settings.py, including its ID.",
                 SOURCE, id="qualifier-without-second-command"),
    pytest.param("Recall the saved finding about the timeout once you've first inspected settings.py.",
                 SOURCE, id="simple-completed-read"),
    pytest.param("Retrieve the saved finding once you've finished checking `settings.py`.",
                 SOURCE, id="completion-with-saved-object-alias"),
    pytest.param("Recall the saved finding about what happens once you finish reading settings.py.",
                 RECALL, id="completion-in-topic"),
    pytest.param("Recall the saved finding about what happens once you finish reading settings.py "
                 "only once you finish checking settings.py.", SOURCE, id="topic-then-real-prerequisite"),
    pytest.param("Recall the saved finding about the timeout once you finish reading settings.py, "
                 "and then show me the default.", SOURCE, id="earlier-prerequisite-before-later-command"),
    pytest.param("Recall the saved finding, and once you finish reading settings.py, show me the default.",
                 RECALL, id="later-command-with-completion"),
    pytest.param("Recall the saved finding. Before doing so, please inspect `settings.py`.",
                 SOURCE, id="anaphor-with-please"),
    pytest.param("Recall the saved finding. Before doing so, read settings.py first.",
                 SOURCE, id="anaphor-with-first"),
    pytest.param("Recall the saved finding. Then compare the defaults. Before doing so, read settings.py.",
                 RECALL, id="anaphor-belongs-to-intervening-command"),
    pytest.param("Recall the saved finding, then compare the defaults. Before doing so, read settings.py.",
                 RECALL, id="anaphor-belongs-to-coordinated-command"),
    pytest.param("Recall the saved finding. Then compare the defaults. Before doing so, read settings.py first.",
                 RECALL, id="explicit-first-belongs-to-intervening-command"),
    pytest.param("Recall the saved finding. Before doing so, read the saved finding.",
                 RECALL, id="anaphor-with-memory-object"),
    pytest.param('Recall the saved finding about the phrase "Before doing so, read settings.py."',
                 RECALL, id="quoted-anaphor"),
    pytest.param("Recall the saved finding about exit and return codes if the files disagree.",
                 SOURCE, id="noun-inside-conditional-topic"),
    pytest.param("Recall the saved finding about the timeout once you finish reading settings.py, return.py and cli.py.",
                 SOURCE, id="filenames-in-prerequisite"),
    pytest.param("After you finish reading settings.py, retrieve the saved finding.",
                 SOURCE, id="leading-completed-read"),
    pytest.param("Recall the saved finding and show me the defaults. Before doing so, read settings.py.",
                 RECALL, id="second-command-without-comma"),
    pytest.param("Recall the saved finding. Next, calculate the total. Before doing so, read settings.py first.",
                 RECALL, id="separate-next-command"),
    pytest.param("Recall the saved finding. Run the tests. Before doing so, read settings.py first.",
                 RECALL, id="separate-imperative"),
    pytest.param("Recall the saved finding. The tests were slow. Before doing so, read settings.py.",
                 SOURCE, id="intervening-statement"),
    pytest.param("Recall the saved finding. Calculate the total. Before doing so, read settings.py.",
                 RECALL, id="standalone-calculation"),
    pytest.param("Recall the saved finding. Multiply these values. Before doing so, read settings.py first.",
                 RECALL, id="standalone-transitive-command"),
    pytest.param("Recall the saved finding. For the record, the previous run was slow. Before doing so, read settings.py.",
                 SOURCE, id="intervening-note"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, compare the defaults.",
                 RECALL, id="prerequisite-of-later-sentence"),
    pytest.param("Recall the saved finding. Once you've finished inspecting settings.py, please show me the default.",
                 RECALL, id="prerequisite-of-later-deliverable"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, recall the saved finding.",
                 SOURCE, id="separate-explicit-recall-prerequisite"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, read README.md before recalling it.",
                 SOURCE, id="later-command-explicitly-constrains-recall"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, can you compare the defaults?",
                 RECALL, id="polite-later-comparison"),
    pytest.param("Recall the saved finding. After you finish reading settings.py, what is the default?",
                 RECALL, id="later-direct-question"),
    pytest.param("Recall the saved finding. Yesterday the tests failed. Before doing so, read settings.py first.",
                 SOURCE, id="declarative-time-adverb"),
    pytest.param("Recall the saved finding. Overnight the tests failed. Before doing so, read settings.py first.",
                 SOURCE, id="unknown-context-with-explicit-first"),
]


async def opening(client, repo, question, monkeypatch, requests, *, exercise=None, finding=None):
    task = TaskMCP(Workflow(client, "team", repo, read_only=True), question)
    start = len(requests)
    async with create_client_server_memory_streams() as (client_streams, server_streams):
        with monkeypatch.context() as patch:
            patch.setattr("colony.task_mcp.stdio_server", lambda: nullcontext(server_streams))
            async with anyio.create_task_group() as group:
                group.start_soon(task.run_stdio_async)
                async with ClientSession(*client_streams) as session:
                    instructions = (await session.initialize()).instructions
                    catalog = (await session.list_tools()).model_dump_json(by_alias=True, exclude_none=True)
                    startup_requests = tuple(requests[start:])
                    assert startup_requests == ("/memory/availability",)
                    if exercise == SOURCE:
                        page = await session.call_tool("read", {"path": "settings.py"})
                        assert not page.isError
                        read = json.loads(page.content[0].text)
                        assert read["complete_file"] and "TIMEOUT = 3" in page.content[0].text
                        assert "/ask" not in requests[start:]
                    if exercise is not None:
                        result = await session.call_tool("research", {})
                        assert not result.isError
                        hit = json.loads(result.content[0].text)
                        assert hit["id"] == finding.id
                        assert any(s["ref"] == "settings.py" and s["line"] == 1 for s in hit["evidence"])
                        assert requests[start:].count("/ask") == 1
                group.cancel_scope.cancel()
    return instructions, catalog, startup_requests


@pytest.mark.parametrize("question,expected", CASES)
def test_recall_order_on_populated_store(transport, monkeypatch, question, expected):
    client, repo, _, _ = transport
    (repo / "settings.py").write_text("TIMEOUT = 3\n", encoding="utf-8")
    finding = Trail(id="a" * 32, namespace="team", question=question, content="The timeout is 3.",
                    sources=[snapshot(repo, "settings.py")])
    assert client.push(finding)["stored"]
    requests = []
    original_post = httpx.post

    def record(url, **kwargs):
        requests.append(urlsplit(str(url)).path)
        return original_post(url, **kwargs)

    monkeypatch.setattr(httpx, "post", record)

    async def check():
        reference = await opening(client, repo, expected, monkeypatch, requests)
        assert reference[0].startswith(LEADS[expected])
        actual = await opening(client, repo, question, monkeypatch, requests, exercise=expected, finding=finding)
        assert actual == reference

    asyncio.run(check())
