"""Cold publication and fresh, paraphrased recall on the ordinary task adapter."""
import asyncio
import json
import shutil
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from colony.client import Client
from colony.models import Scope
from colony.security import issue
from colony.task_mcp import TaskMCP
from colony.workflow import Workflow

FIXTURES = Path(__file__).parent / "token_evaluations" / "fixtures"


def call(server, tool, **arguments):
    return json.loads(asyncio.run(server.call_tool(tool, arguments))[0].text)


@pytest.fixture
def task_clients(team, tmp_path, monkeypatch):
    _, http, repo, admin, writer_key = team
    monkeypatch.setattr(httpx, "post", lambda url, **kw: http.post(
        urlsplit(str(url)).path, json=kw.get("json"), headers=kw.get("headers")))
    homes = {}
    for name, grant in [
        ("writer", writer_key.grant),
        ("reader", writer_key.grant.model_copy(update={
            "member_id": "reader", "scopes": [Scope(namespace="team", pull=True),
                                              Scope(namespace="other-team", pull=True)]})),
    ]:
        keyfile = tmp_path / (name + ".json")
        keyfile.write_text(issue(admin / "issuer.pem", grant).model_dump_json())
        homes[name] = tmp_path / name
        Client.join(homes[name], keyfile, admin / "issuer.pub")

    def connection(name, question, namespace="team"):
        workflow = Workflow(Client(homes[name]), namespace, repo, read_only=name == "reader")
        return TaskMCP(workflow, question)

    return repo, connection


@pytest.mark.parametrize("workload,paths,scope,finding,source,line", [
    ("gateway", ["settings.py", "client.py", "handler.py", "transport.py", "README.txt"],
     "Tracing production requests through the inventory gateway when there are no request overrides; "
     "distinguish HTTP 503 retries from transport connection retries.",
     "Gateway configuration is merged defaults < environment settings < request overrides, so "
     "production with no overrides uses its production timeout while retaining default attempts. "
     "The client retries HTTP 503 up to configured attempts and returns after the last attempt; "
     "the transport adapter's separate connection retries apply only to ConnectionError.",
     "client.py", "if response.status != 503 or attempt == attempts - 1:"),
    ("worker", ["policy.py", "dispatcher.py", "executor.py"],
     "For the current configured priority queue retry path when no job overrides are present.",
     "Retry policy resolves in precedence order: defaults, then queue policy, then per-job overrides; "
     "therefore a priority job with no overrides uses 4 attempts and 250 ms delay. Dispatcher passes "
     "those values into executor. Executor submits up to 4 times, sleeping 250 ms after each retryable "
     "result except the final result, then returns; always-retryable results therefore cause "
     "4 submissions and 3 waits.",
     "executor.py", "sleep(delay_ms)"),
], ids=["gateway", "worker"])
@pytest.mark.parametrize("variant", ["original", "renamed"])
def test_task_handoff_uses_current_source_for_paraphrase(task_clients, variant, workload, paths, scope,
                                                       finding, source, line):
    repo, connection = task_clients
    shutil.copytree(FIXTURES / workload / "v1", repo, dirs_exist_ok=True)
    config, values = {
        "gateway": ("settings.py", ['"attempts": 3', '"production": {"timeout_ms": 1500}']),
        "worker": ("policy.py", ['"priority": {"attempts": 4, "delay_ms": 250}']),
    }[workload]
    if variant == "renamed":
        new_name = "deployment_rules.py"
        changes = {"1500": "1735", "250": "375"}
        def revise(text):
            for old, new in changes.items():
                text = text.replace(old, new)
            return text
        (repo / config).rename(repo / new_name)
        for path in repo.glob("*.py"):
            path.write_text(revise(path.read_text()).replace("from " + config[:-3] + " import",
                                                             "from deployment_rules import"))
        paths = [new_name if name == config else name for name in paths]
        config, values = new_name, [revise(value) for value in values]
        finding = revise(finding)
    catalog = json.loads((FIXTURES / "task-adapter-catalog.json").read_bytes())
    tasks = next(w["tasks"] for w in catalog["workloads"] if w["id"] == workload)
    questions = {task["id"]: task["question"] for task in tasks}
    writer = connection("writer", questions["cold_learning"])
    pages = call(writer, "read", batch=[{"path": name} for name in paths])["results"]
    receipt = call(writer, "publish", content=finding, applicability=scope,
                   evidence_refs=[page["evidence_ref"] for page in pages])
    assert receipt["stored"]

    def recall(task, namespace="team"):
        return call(connection("reader", questions[task], namespace), "research")

    assert connection("reader", questions["useful_hit"])._followup
    assert not connection("reader", "How are unfinished priority jobs recovered after a worker process crashes?")._followup
    assert recall("cold_learning")["match_kind"] == "answer"
    result = recall("useful_hit")
    assert result["hit"] and result["status"] == "validated" and result["match_kind"] == "evidence"
    assert result["id"] == receipt["id"] and finding not in json.dumps(result)
    assert any(e["ref"] == source and line in e["text"] for e in result["evidence"])
    assert any(e["ref"] == config and all(v in e["text"] for v in values) for e in result["evidence"])
    for excerpt in result["evidence"]:
        lines = (repo / excerpt["ref"]).read_text().splitlines()
        start = excerpt["line"] - 1
        quoted = excerpt["text"].splitlines()
        assert quoted == lines[start:start + len(quoted)]
    assert not recall("miss")["hit"]
    assert not recall("useful_hit", "other-team")["hit"]
    failure_question = {
        "gateway": "What happens if the inventory endpoint's TLS certificate expires during a request?",
        "worker": "Which dead-letter exchange receives messages after the queue consumer loses its lease?",
    }[workload]
    other = call(connection("reader", failure_question), "research")
    assert not other["hit"]
    (repo / source).write_text("# behavior changed\n")
    assert not recall("useful_hit")["hit"]


def test_handoff_on_go_image_cache(task_clients):
    repo, connection = task_clients
    path = "thumbnail.go"
    (repo / path).write_text(
        'package images\n\nconst thumbnailLifetimeMinutes = 45\n'
        'func expired(ageMinutes int) bool { return ageMinutes >= thumbnailLifetimeMinutes }\n')
    writer = connection("writer", "Where is thumbnail expiration implemented for generated previews?")
    ref = call(writer, "read", path=path)["evidence_ref"]
    finding = "The generated thumbnail expires once its age reaches the configured lifetime."
    assert call(writer, "publish", content=finding, applicability="Generated previews in the image cache",
                evidence_refs=[ref])["stored"]
    query = "What age limit applies to a cached thumbnail before it must be regenerated?"
    result = call(connection("reader", query), "research")
    assert result["hit"] and result["status"] == "validated"
    assert any(e["ref"] == path and "thumbnailLifetimeMinutes = 45" in e["text"]
               for e in result["evidence"])
