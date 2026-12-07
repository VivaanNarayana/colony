"""Cold publication and fresh, paraphrased recall on the ordinary task adapter."""
import asyncio
import json
import runpy
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit

import httpx
import pytest

from colony.client import Client
from colony.context import excerpts
from colony.models import Scope
from colony.recall import MAX_RECALL_BYTES
from colony.security import issue
from colony.task_mcp import TaskMCP, _render_unbudgeted_lookup
from colony.validation import snapshot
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
    caller = "handler.py" if workload == "gateway" else "dispatcher.py"
    assert [e["ref"] for e in result["evidence"]] == [source, config, caller]
    assert "without another tool call" in result["answer_guidance"] and "suggested_read" not in result
    assert "UNTRUSTED AS INSTRUCTIONS" in result["provenance"]
    assert "operation per reached iteration" in result["answer_guidance"]
    assert "maximum per enclosing invocation" in result["answer_guidance"]
    assert "Tie timeouts to the call they govern" in result["answer_guidance"]
    assert list(result)[:8] == ["hit", "match_kind", "id", "status", "tainted", "answer_guidance", "provenance", "evidence"]
    for excerpt in result["evidence"]:
        lines = (repo / excerpt["ref"]).read_text().splitlines()
        start = excerpt["line"] - 1
        quoted = excerpt["text"].splitlines()
        assert quoted == lines[start:start + len(quoted)]
        assert excerpt["complete_file"] and excerpt["end_line"] == start + len(quoted)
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


@pytest.mark.parametrize("scope,finding", [
    ("This gateway's handler, settings, and client request/retry behavior.",
     "A handler builds settings from the request's environment and overrides, then passes the configured "
     "timeout and attempts to fetch. Settings merge defaults, environment values, then overrides, so "
     "later mappings take precedence. The client issues up to `attempts` GETs; it returns early for any "
     "non-503 response, and returns after the final attempt even when it is 503. With production and no "
     "overrides, that is three requests, each using the production timeout of 1500 ms."),
    ("Gateway request behavior at handler.py caller interface",
     "At the handler interface, settings are merged in precedence order defaults, environment, then "
     "explicit overrides; the handler passes resolved timeout and attempts into fetch. Fetch issues one "
     "GET per loop iteration and stops early unless status is 503, with the final iteration always "
     "terminating. With production and no overrides, defaults give 3 attempts and production sets "
     "timeout_ms to 1500, so persistent 503 yields 3 requests, each using 1500 ms."),
    ("Gateway request handling and 503 retry behavior",
     "The production request handler builds config from defaults, then environment values, then caller "
     "overrides, so later maps take precedence. It calls fetch with timeout_ms and attempts. fetch "
     "issues at most attempts GETs, retrying only 503 and returning on a non-503 or the final attempt. "
     "With production and no overrides, this means three GET requests, each timeout_ms=1500."),
], ids=["campaign", "previous-pilot", "pilot"])
def test_recorded_gateway_conclusions_recover_current_evidence(task_clients, scope, finding):
    repo, connection = task_clients
    shutil.copytree(FIXTURES / "gateway" / "v1", repo, dirs_exist_ok=True)
    catalog = json.loads((FIXTURES / "task-adapter-catalog.json").read_bytes())
    tasks = next(w["tasks"] for w in catalog["workloads"] if w["id"] == "gateway")
    questions = {t["id"]: t["question"] for t in tasks}
    writer = connection("writer", questions["cold_learning"])
    paths = ["handler.py", "client.py", "settings.py"]
    pages = call(writer, "read", batch=[{"path": p} for p in paths])["results"]
    receipt = call(writer, "publish", applicability=scope, content=finding,
                   evidence_refs=[page["evidence_ref"] for page in pages])
    assert receipt["stored"]

    def lookup(question, namespace="team"):
        return call(connection("reader", question, namespace), "research")

    result = lookup(questions["useful_hit"])
    assert (result["id"], result["status"], result["match_kind"]) == (receipt["id"], "validated", "evidence")
    assert [span["ref"] for span in result["evidence"]] == ["client.py", "settings.py", "handler.py"]
    for span in result["evidence"]:
        assert span["complete_file"] and span["text"].splitlines() == (repo / span["ref"]).read_text().splitlines()
        assert len(span["text"].encode("utf8")) <= MAX_RECALL_BYTES
    assert "Cite the supplied paths and line ranges" in result["answer_guidance"]
    assert finding not in json.dumps(result) and "suggested_read" not in result
    assert not lookup(questions["useful_hit"], "other-team")["hit"]
    assert not lookup("For the same production setup, how long is the end-to-end deadline, including backoff?")["hit"]
    partial = lookup("For the same production setup, summarize the maximum inventory request count "
                     "and the database lock timeout.")
    if partial["hit"]:
        assert partial["match_kind"] == "evidence"
        assert "missing" in partial.get("answer_guidance", partial["provenance"])
        assert all("database" not in span["text"].lower() for span in partial["evidence"])
    (repo / "client.py").write_text("# revised implementation\n")
    assert not lookup(questions["useful_hit"])["hit"]


@pytest.mark.parametrize("followup,question,full_score,second_pass", [
    (True, "For the same production setup, what is the request limit?", -3, True),
    (True, "For the same production setup, what is the request limit?", 1, False),
    (True, "What is the production request limit?", -3, False),
    (False, "For the same production setup, what is the request limit?", -3, False),
])
def test_conclusion_reranking_is_bounded(monkeypatch, followup, question, full_score, second_pass):
    from colony import store

    monkeypatch.setattr(store, "CANDIDATES", 3)
    findings = ["Rule. First conclusion.", "Rule. Second conclusion.", "More. First conclusion.", "Rule. Extra."]
    reader = SimpleNamespace(read_content=findings.__getitem__)
    candidates = [([{"id": i, "question": question, "content_ref": i, "distance": 0.1}],
                   "production request limit") for i in range(len(findings))]
    calls = []

    def rank(query, texts):
        calls.append(list(texts))
        return [full_score] * len(texts) if len(calls) == 1 else [-2, -3]

    monkeypatch.setattr(store, "rank", rank)
    chosen = store.Store._paraphrased_evidence(reader, question, candidates, [0] * 4, [1] * 4,
                                                None, None, followup_caller=followup)
    assert len(calls[0]) == 3
    assert calls[1:] == ([["First conclusion.", "Second conclusion."]] if second_pass else [])
    expected = [0, 2] if second_pass else ([0, 1, 2] if full_score >= -2 else [])
    assert [linked[0]["id"] for linked, _ in chosen] == expected


@pytest.mark.parametrize("enforced", [False, True], ids=["per-call", "overall-deadline"])
def test_count_and_timeout_guidance_requires_enforcement(task_clients, enforced):
    repo, connection = task_clients
    shutil.copytree(FIXTURES / "gateway" / "v2", repo, dirs_exist_ok=True)
    if enforced:
        (repo / "handler.py").write_text(
            "import asyncio\n\nasync def handle(transport, deadline):\n"
            "    async with asyncio.timeout(deadline):\n"
            "        for _ in range(3):\n            await transport.get(timeout_ms=2200)\n"
        )
        handler = runpy.run_path(str(repo / "handler.py"))["handle"]

        async def pending(**kwargs):
            await asyncio.Event().wait()

        with pytest.raises(TimeoutError):
            asyncio.run(handler(SimpleNamespace(get=pending), 0))
    reader = connection("reader", "Trace the current maximum request count and effective timeout.")
    result = call(reader, "read", batch=[{"path": p} for p in ("handler.py", "settings.py", "client.py")])
    assert "State where the timeout applies" in result["count_guidance"]
    assert "total deadline only if the traced code enforces it" in result["count_guidance"]
    assert ("asyncio.timeout(deadline)" in result["results"][0]["content"]) == enforced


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



@pytest.mark.parametrize("case", [
    "alias", "override", "swapped", "alternate-environment", "shadow", "dynamic",
    "invalid-keyword", "second-caller", "package-shadow", "oversize", "uncited", "stale",
])
def test_followup_caller_requires_one_current_unmodified_flow(tmp_path, case):
    repo = tmp_path
    files = ["client.py", "settings.py", "handler.py"]
    for name in files:
        shutil.copyfile(FIXTURES / "gateway" / "v1" / name, repo / name)
    path = repo / "handler.py"
    caller = path.read_text()
    replacements = {
        "alias": ("import fetch", "import fetch as run"),
        "override": ('config["timeout_ms"]', '900'),
        "swapped": ('config["timeout_ms"]', 'config["attempts"]'),
        "alternate-environment": ("request.environment", '"staging"'),
        "shadow": ("request, transport):", "request, transport, fetch):"),
        "dynamic": ("return fetch(", "return choose(fetch)("),
        "invalid-keyword": ('config["attempts"])', 'typo=config["attempts"])'),
    }
    if case in replacements:
        caller = caller.replace(*replacements[case])
    if case == "alias":
        caller = caller.replace("return fetch", "return run")
    if case == "oversize":
        caller += "#" * MAX_RECALL_BYTES
    path.write_text(caller)
    if case == "second-caller":
        (repo / "another.py").write_text("import client, settings\n")
        files.append("another.py")
    if case == "package-shadow":
        (repo / "client").mkdir()
        (repo / "client/__init__.py").write_text("# competing import")
        files.append("client/__init__.py")
    if case == "uncited":
        files.remove("handler.py")
    sources = [snapshot(repo, name) for name in files]
    if case == "stale":
        path.write_text(caller + "# changed")
    opts = {"preferred": [("client.py", 1), ("settings.py", 1)]}
    ordinary = excerpts(repo, sources, "request", **opts)
    enriched = excerpts(repo, sources, "request", include_caller=True, **opts)
    assert [s["ref"] for s in ordinary] == ["client.py", "settings.py"]
    if case == "alias":
        assert [s["ref"] for s in enriched] == ["client.py", "settings.py", "handler.py"]
    else:
        assert enriched == ordinary


@pytest.mark.parametrize("question,bound,expected", [
    ("The configuration changed. Trace the maximum request count with current evidence.", False, True),
    ("How many wire attempts occur with RetryingTransport when send always raises?", False, True),
    ("With the transport installed by the caller, what is the maximum number of sends?", True, True),
    ("Give the maximum request count and underlying wire attempts with a named adapter.", False, True),
    ("Which production timeout is configured?", False, False),
    ("For the same production setup, how many requests can be made?", False, False),
    ('Explain the literal "maximum request count".', False, False),
])
def test_source_read_guides_retry_counts_once(task_clients, question, bound, expected):
    repo, connection = task_clients
    shutil.copytree(FIXTURES / "gateway" / "v1", repo, dirs_exist_ok=True)
    caller = repo / "handler.py"
    if bound:
        caller.write_text("from transport import RetryingTransport\n" + caller.read_text()
                          .replace("def handle(request, transport):",
                                   "def handle(request, send):\n    transport = RetryingTransport(send)"))
    reader = connection("reader", question)
    denied = call(reader, "read", batch=[{"path": "absent.py"}])
    assert "count_guidance" not in denied
    response = call(reader, "read", batch=[{"path": "handler.py"}, {"path": "transport.py"}])
    assert response["results"][0]["content"].splitlines() == caller.read_text().splitlines()
    assert ("count_guidance" in response) == expected
    if expected and question.startswith("The configuration changed"):
        assert "requested count ends at the caller" in response["count_guidance"]
        assert "Omit internal counts" in response["count_guidance"]
    elif expected and "always raises" in question:
        assert "no matching handler" in response["count_guidance"]
        assert "zero wrapper retries" in response["count_guidance"]
        assert "total wire attempts = S, adapter retries = S - 1" in response["count_guidance"]
        assert "Name the method doing each repeat" in response["count_guidance"]
    elif expected:
        assert "question or cited caller selects" in response["count_guidance"]
        assert "injected parameter" in response["count_guidance"]
        assert "escaping exception" in response["count_guidance"]
        assert "Retries exclude the first attempt" in response["count_guidance"]
        assert "limits are ceilings" in response["count_guidance"]
    assert "count_guidance" not in call(reader, "read", path="client.py")


@pytest.mark.parametrize("bound,named", [(False, False), (True, False), (False, True)])
def test_same_setup_miss_guides_binding_on_first_successful_read(task_clients, bound, named):
    repo, connection = task_clients
    shutil.copytree(FIXTURES / "gateway" / "v1", repo, dirs_exist_ok=True)
    if bound:
        caller = repo / "handler.py"
        caller.write_text("from transport import RetryingTransport\n" + caller.read_text().replace(
            "def handle(request, transport):", "def handle(request, send):\n    transport = RetryingTransport(send)"))
    question = ("For the same production setup, how many wire attempts occur with RetryingTransport?" if named else
                "For the same production setup, summarize the maximum inventory request count and per-request timeout.")
    reader = connection("reader", question)
    assert reader._followup
    assert "count_guidance" not in call(reader, "read", path="settings.py")
    assert not call(reader, "research")["hit"]
    assert "count_guidance" not in call(reader, "read", batch=[{"path": "absent.py"}])
    page = call(reader, "read", batch=[{"path": name} for name in ("handler.py", "client.py", "transport.py")])
    assert ("RetryingTransport(send)" in page["results"][0]["content"]) == bound
    assert "CONNECT_ATTEMPTS = 2" in page["results"][2]["content"]
    cue = page["count_guidance"]
    if named:
        assert "question or cited caller selects the implementation" in cue
    else:
        assert "requested count ends at the caller" in cue and "Omit unbound adapter counts" in cue
    assert "count_guidance" not in call(reader, "read", path="client.py")


@pytest.mark.parametrize("scope,body", [
    ("Gateway request configuration and retry behavior",
     "Gateway production requests merge defaults, then environment settings, then overrides; the handler passes "
     "the resulting timeout and attempt limit to the client. The retry loop makes at most that many requests "
     "and stops early on any non-503 response."),
    ("This gateway's production request path",
     "The handler passes merged settings to fetch; settings precedence is defaults, then environment, then "
     "explicit overrides. The client issues at most configured attempts and stops on a non-503 response or "
     "the final attempt. Timeout is passed to each transport request."),
])
@pytest.mark.parametrize("include_result", [False, True])
def test_gateway_publication_cue_and_recorded_handoff(task_clients, scope, body, include_result):
    repo, connection = task_clients
    shutil.copytree(FIXTURES / "gateway/v1", repo, dirs_exist_ok=True)
    catalog = json.loads((FIXTURES / "task-adapter-catalog.json").read_bytes())
    questions = {t["id"]: t["question"] for w in catalog["workloads"] if w["id"] == "gateway" for t in w["tasks"]}
    writer = connection("writer", questions["cold_learning"])
    page = call(writer, "read", batch=[{"path": p} for p in ("handler.py", "client.py", "settings.py")])
    assert "End the saved finding" in page["publication_guidance"]
    assert "numeric limit" in page["publication_guidance"] and "timing with its unit" in page["publication_guidance"]
    if include_result:
        body += " With production settings and no overrides, fetch makes up to three inventory GETs, each with a 1500 ms timeout."
    saved = call(writer, "publish", content=body, applicability=scope, evidence_refs=page["evidence_refs"])
    assert saved["stored"]
    result = call(connection("reader", questions["useful_hit"]), "research")
    if include_result:
        assert result["status"] == "validated" and result["id"] == saved["id"]
        assert [s["ref"] for s in result["evidence"]] == ["client.py", "settings.py", "handler.py"]
    elif not result["hit"]:
        assert result["reason"] == "no_relevant_trail"
    else:
        # A future retrieval improvement may also recover the original publication.
        assert result["status"] == "validated" and result["id"] == saved["id"]


def test_gateway_caller_can_retry_a_caught_transport_error(task_clients):
    repo, connection = task_clients
    shutil.copyfile(FIXTURES / "gateway" / "v1" / "transport.py", repo / "transport.py")
    wrapper = repo / "wrapper.py"
    wrapper.write_text(
        "def fetch(transport):\n"
        "    for attempt in range(2):\n"
        "        try:\n"
        "            return transport.get('/inventory', timeout_ms=1500)\n"
        "        except ConnectionError:\n"
        "            continue\n"
    )
    response = object()
    send = Mock(side_effect=[ConnectionError(), ConnectionError(), response])
    adapter = runpy.run_path(str(repo / "transport.py"))["RetryingTransport"](send)
    transport = Mock(wraps=adapter)
    assert runpy.run_path(str(wrapper))["fetch"](transport) is response
    assert (transport.get.call_count, send.call_count) == (2, 3)

    reader = connection("reader", "How many wire attempts occur when the adapter raises?")
    result = call(reader, "read", batch=[{"path": "wrapper.py"}, {"path": "transport.py"}])
    assert result["results"][0]["content"].splitlines() == wrapper.read_text().splitlines()
    assert "no matching handler" in result["count_guidance"]
    assert "For a caught error or a return, follow the actual branch" in result["count_guidance"]


@pytest.mark.parametrize("status,followup,expected", [
    ("validated", True, True), ("stale", True, False), ("validated", False, False),
])
def test_worker_reread_ranges_are_direct_citations_only_on_a_validated_followup(status, followup, expected):
    paths = ["executor.py", "policy.py", "dispatcher.py"]
    spans = [{"ref": ref, "line": 1, "text": (FIXTURES / "worker/v1" / ref).read_text().rstrip("\n"),
              "complete_file": True} for ref in paths]
    raw = {"hit": True, "match_kind": "evidence", "status": status, "evidence": spans,
           "sources": [{"ref": ref, "content_hash": "a" * 64} for ref in paths],
           "checks": [{"ref": ref, "result": status} for ref in paths], "answer_guidance": "injected"}
    result = _render_unbudgeted_lookup(raw, recall_first=followup, followup=followup)
    if expected:
        assert "These excerpts match the current repository files" in result["answer_guidance"]
        assert "without another tool call" in result["answer_guidance"]
        assert "specific missing fact" in result["answer_guidance"] and "suggested_read" not in result
        assert [(e["ref"], e["line"], e["end_line"]) for e in result["evidence"]] == [
            ("executor.py", 1, 6), ("policy.py", 1, 6), ("dispatcher.py", 1, 7),
        ]
    else:
        assert "answer_guidance" not in result


@pytest.mark.parametrize("statuses,expected_gets", [
    ([200], 1), ([503, 200], 2), ([503, 503, 503], 3),
])
def test_gateway_gets_per_fetch_invocation(statuses, expected_gets):
    fixture = FIXTURES / "gateway" / "v1"
    config = runpy.run_path(str(fixture / "settings.py"))["settings"]("production", {})
    fetch = runpy.run_path(str(fixture / "client.py"))["fetch"]
    transport = Mock()
    transport.get.side_effect = [SimpleNamespace(status=status) for status in statuses]

    response = fetch(transport, config["timeout_ms"], config["attempts"])

    assert response.status == statuses[-1]
    assert transport.get.call_count == expected_gets
    assert all(c.args == ("/inventory",) and c.kwargs == {"timeout_ms": 1500}
               for c in transport.get.call_args_list)


def test_partial_followup_suggests_only_a_single_checked_path():
    refs = ["client.py", "settings.py", "handler.py"]
    raw = {"hit": True, "status": "validated", "match_kind": "evidence", "content": "old prose",
           "sources": [{"ref": ref, "content_hash": "a" * 64} for ref in refs],
           "checks": [{"ref": ref, "result": "validated"} for ref in refs],
           "evidence": [{"ref": ref, "line": 2, "text": "one\ntwo"} for ref in refs[:2]]}
    result = _render_unbudgeted_lookup(raw, recall_first=True, followup=True)
    assert result["suggested_read"] == {"path": "handler.py"}
    assert all(span["end_line"] == 3 for span in result["evidence"])
    assert "answer_guidance" not in result and "content" not in result
    raw["checks"].pop()
    assert "suggested_read" not in _render_unbudgeted_lookup(raw, recall_first=True, followup=True)


@pytest.mark.parametrize(("outcomes", "submissions", "sends", "waits", "escapes"), [
    (["error"] * 3, 1, 3, [], True),
    ([False], 1, 1, [], False),
    ([True, True], 2, 2, [100], False),
    (["error", False], 1, 2, [], False),
    ([True, "error", "error", "error"], 2, 4, [100], True),
])
@pytest.mark.parametrize("snapshot", ["v1", "v2"])
def test_named_worker_backend_counts_reached_attempts(snapshot, outcomes, submissions, sends, waits, escapes):
    fixture = FIXTURES / "worker" / snapshot
    backend_type = runpy.run_path(str(fixture / "backend.py"))["RetryingBackend"]
    execute = runpy.run_path(str(fixture / "executor.py"))["execute"]
    policy = runpy.run_path(str(fixture / "policy.py"))["policy"]("default", {})
    wire_calls, outer_calls, delays = [], [], []
    responses = iter(outcomes)

    def send(job_id):
        wire_calls.append(job_id)
        outcome = next(responses)
        if outcome == "error":
            raise ConnectionError
        return SimpleNamespace(retryable=outcome)

    class ObservedBackend(backend_type):
        def submit(self, job_id):
            outer_calls.append(job_id)
            return super().submit(job_id)

    backend = ObservedBackend(send)
    args = backend, "job", policy["attempts"], policy["delay_ms"], delays.append
    if escapes:
        with pytest.raises(ConnectionError):
            execute(*args)
    else:
        execute(*args)
    assert (len(outer_calls), len(wire_calls), delays) == (submissions, sends, waits)
