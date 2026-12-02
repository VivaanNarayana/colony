import os

import pytest

from scripts.pr15_evaluation import prepare

from .isolation import isolated_evaluator


@pytest.fixture
def local_o200k_tokenizer(monkeypatch):
    configured = os.environ.get("COLONY_TEST_CONTEXT_TOKENIZER")
    if not configured:
        pytest.skip("Explicit verified local tokenizer fixture unavailable")
    pytest.importorskip("tiktoken")
    monkeypatch.setenv("COLONY_CONTEXT_TOKENIZER", configured)
    return configured


@pytest.fixture(scope="session")
def evaluator(evaluation_tmp_root):
    root = evaluation_tmp_root / "pr15-overlay-export"
    receipt = prepare(root)
    with isolated_evaluator(root, receipt) as historical:
        yield historical
