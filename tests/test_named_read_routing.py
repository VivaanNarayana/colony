from types import SimpleNamespace

import pytest

from colony.task_mcp import TaskMCP, _outer_count_request


@pytest.mark.parametrize("question, expected", [
    ("How many floats? Give results for each call in order. floats(0)", False),
    ("Explain row count. Return each call in order. stow(7)", False),
    ("How many external calls can send(1) make?", True),
    ("What is the maximum submission count for run(0)?", True),
    ("How many internal calls can send(1) make?", False),
])
def test_output_order_is_not_a_count_request(question, expected):
    assert _outer_count_request(question) is expected


@pytest.mark.parametrize("left,complete,text,search", [
    (2, True, "def other(): pass", True),
    (0, True, "def other(): pass", False),
    (2, False, "def other(): pass", False),
    (2, True, "def target(): pass", False),
])
def test_named_read_recovery(left, complete, text, search):
    task = SimpleNamespace(question="Explain target(1)", _read_remaining=lambda: left,
                           _discovery_search=True)
    hint = TaskMCP._recovery_hint(task, [dict(complete_file=complete, evidence_ref="r", content=text)])
    assert bool(hint and "fixture_search" in hint) is search
