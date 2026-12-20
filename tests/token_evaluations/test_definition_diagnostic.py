import json

import pytest

from scripts.token_evaluation import report, terminal


@pytest.mark.parametrize("mode,raw,selected", [
    ("defer", '{"facts":["fact"],"sources":["x.py:1-2"]}', True),
    ("suppress", '{"facts":["fact"],"sources":["x.py:1-2"]}', False),
    ("defer", '{"facts":["x"],"facts":["y"],"sources":[]}', False),
    ("defer", '{"facts":[],"sources":[],"extra":true}', False),
    ("defer", 'invalid', False),
])
def test_private_definition_channel(mode, raw, selected):
    received = []

    class Adapter:
        published_definition = None

        def finish_definition(self, answer):
            received.append(answer)
            return {"stored": False, "reason": "writer_skipped"}

    writer = terminal.DefinitionWriter()
    with terminal.adapter_channel(Adapter(), definition_mode=mode) as endpoint:
        writer.connect(endpoint)
        try:
            assert writer.finish(raw, 2)["receipt"]["stored"] is False
            with pytest.raises(ValueError):
                writer.finish(raw, 2)
        finally:
            writer.close()
    assert received == [json.loads(raw) if selected else None]


def test_bypassed_lookup_is_not_a_miss():
    assert report.activation_coverage([])["status"] == "no_current_prior"
    row = {"activity": {}, "lookup_outcome": "ineligible",
           "mechanism_proof": {"declared_prior": "current", "hit": False}}
    bypass = report.activation_coverage([row])
    assert bypass["status"] == "activation_failure" and bypass["hits_per_attempt"] is None
    row["activity"]["memory_calls"] = 1
    assert report.activation_coverage([row])["hits_per_attempt"] == 0
    row["mechanism_proof"]["hit"] = True
    assert report.activation_coverage([row])["hits_per_attempt"] == 1
