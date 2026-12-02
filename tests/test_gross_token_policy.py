"""Policy delivery/size contracts, not claims about agent behavior or savings."""
import asyncio
import json
import os

import pytest
from test_workflow import identity as identity

from colony.cli import parser
from colony.context_budget import _counter
from colony.mcp import create_mcp
from colony.models import ContextBudget
from colony.setup import setup_codex


# Measured on reviewed commit 6ae5f6f from initialize instructions and list_tools
# serialized below. Keep these limits independent of the current server/catalog.
@pytest.mark.parametrize("encoding,read_only,guidance_limit,catalog_limit", [
    ("utf8_bytes", False, 2247, 4729),
    ("utf8_bytes", True, 1067, 1960),
    ("o200k_base", False, 420, 1054),
    ("o200k_base", True, 199, 426),
])
def test_new_guidance_and_catalog_do_not_grow_from_reviewed_head(
    identity, read_only, encoding, guidance_limit, catalog_limit, monkeypatch,
):
    if encoding == "o200k_base":
        if not os.environ.get("COLONY_TEST_CONTEXT_TOKENIZER"):
            pytest.skip("Pinned tokenizer required")
        monkeypatch.setenv("COLONY_CONTEXT_TOKENIZER", os.environ["COLONY_TEST_CONTEXT_TOKENIZER"])
    client, repo, _ = identity
    count = _counter(ContextBudget(encoding=encoding))
    server = create_mcp(client.home, workflow_namespace="team", workflow_repo=repo,
                        workflow_read_only=read_only, context_budget=ContextBudget(max_tokens=2048))
    tools = [t.model_dump(by_alias=True, exclude_none=True) for t in asyncio.run(server.list_tools())]
    assert count(server.instructions) <= guidance_limit
    assert count(json.dumps({"instructions": server.instructions, "tools": tools})) <= catalog_limit
    setup_codex(client.home, repo, "install", namespace="team", read_only=read_only,
                context_budget=ContextBudget(max_tokens=2048))
    guidance = (repo / "AGENTS.md").read_text(encoding="utf8")
    for invariant in (
        "Address all requested deliverables; include needed examples/evidence",
        "Research gaps, contradictions, misses, stale/unverified evidence.",
        "limited need not mean insufficient.",
        "uncovered scope stays unknown.",
    ):
        assert invariant in guidance and invariant in server.instructions
    if not read_only:
        for invariant in (
            "never turn a simple lookup into a procedure just to publish.",
            "Never repush unchanged reuse or restatements.",
            "Publication limits never restrict answer detail or necessary research.",
            "publication/telemetry failure must not block the answer.",
            "Explain publication status when asked; omit unsolicited abstention reports.",
            "No decision call or automatic retry.",
            "Include all supporting observed ref/hash pairs or narrow claims.",
        ):
            assert invariant in guidance and invariant in server.instructions
    assert {t["name"] for t in tools} == ({"ask"} if read_only else {"ask", "push"})


@pytest.mark.parametrize("command", [["ask", "--help"], ["mcp", "--help"],
                                      ["setup", "codex", "install", "--help"]])
def test_help_names_default_byte_units_without_changing_limits(command, capsys):
    with pytest.raises(SystemExit) as stopped:
        parser().parse_args(command)
    assert stopped.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "default 3072 UTF-8 bytes" in help_text
    assert "encoding tokens with --context-encoding o200k_base" in help_text
    assert ContextBudget().max_tokens == 3072 and ContextBudget().encoding == "utf8_bytes"
