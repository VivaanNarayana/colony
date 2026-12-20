"""Evidence visible at decision time, with no raw opaque handles in reviews."""
import hashlib
import json

import pytest

from scripts.token_evaluation import output, quality
from scripts.token_evaluation import tool_receipts as receipts
from tests.token_evaluations.test_review_receipts import call, final


@pytest.mark.parametrize("matched", [True, False, None])
def test_read_reference_is_bound_to_the_returned_page(matched):
    ref = "z" * 24
    handle = ref if matched else "b" * 24 if matched is False else None
    event = call("colony.read", {"path": "a.py"}, dict(path="a.py", evidence_ref=handle, complete_file=True))
    message = final()
    message["item"]["text"] = f"Source read evidence_ref {ref}"
    files = {"a.py": "e" * 64}
    projection = receipts.collect([event, message], files)
    receipts.validate(projection["tool_receipts"], projection["tool_receipt_limits"], files)
    out = projection["tool_receipts"][0]["outcome"]
    if matched:
        assert out["matched_evidence_ref"] == 1
    else:
        assert out["evidence_ref_check"] == ("unknown" if matched is None else "different")
    assert ref not in json.dumps(projection) + receipts.mask_publication_ids(message["item"]["text"])
    assert receipts.mask_publication_ids(ref) == ref


def test_parenthesized_publication_and_multiple_read_refs():
    one, two, saved = "x" * 24, "a" * 24, "b" * 32
    text = f"read evidence {two}, evidence ref {one}, evidence_ref {two}, published (id {saved})"
    assert receipts.mask_publication_ids(text) == (
        "read evidence [evidence-ref-1], evidence ref [evidence-ref-2], "
        "evidence_ref [evidence-ref-1], published (id [publication-id])")
    message = final()
    message["item"]["text"] = text
    write = call("colony.publish", {"content": "ok", "applicability": "rule"}, {"stored": True, "id": saved})
    assert receipts.collect([write, message], {})["tool_receipts"][0]["outcome"]["publication_id_check"] == "match"


@pytest.mark.parametrize("variant", ["inspect", "partial", "wrong", "missing", "stale", "truncated"])
def test_lookup_delivery_binds_current_source_bytes(tmp_path, variant):
    raw = b"def shelf():\n    return 1\n"
    (tmp_path / "storage.py").write_bytes(raw)
    files = {"storage.py": hashlib.sha256(raw).hexdigest()}
    page = dict(ref="storage.py", text=raw.decode().rstrip(), line=1, end_line=2, complete_file=True)
    if variant == "partial":
        page.update(text="def shelf():", end_line=1)
    if variant == "wrong":
        page["text"] += "2"
    if variant == "truncated":
        page["truncated"] = True
    visible = dict(status="validated", hit=True, evidence=[page])
    source = dict(ref="storage.py", content_hash=files["storage.py"] if variant != "stale" else "0" * 64)
    upstream = dict(sources=[source], evidence=[dict(page, complete_file=False)])
    if variant == "missing":
        visible["evidence"] = []
    out = receipts.lookup_projection(visible, upstream, tmp_path, files)
    if variant in ("inspect", "partial"):
        assert out == [dict(path="storage.py", start=1, end=page["end_line"], sha256=files["storage.py"],
                            upstream_flag=False, delivered_flag=True, full_file=variant == "inspect")]
    else:
        assert not out

def test_single_read_selector_mask_matches_only_issued_alias():
    ref = "abcdefghij" + "z" * 14
    alias = "read:" + ref[:10]
    message = final()
    message["item"]["text"] = f"evidence_ref {alias}"
    assert receipts.mask_publication_ids(message["item"]["text"]) == "evidence_ref [evidence-ref-1]"
    for issued in [True, False]:
        page = dict(path="a.py", evidence_ref=ref, complete_file=True, evidence_refs=[alias] if issued else [])
        event = call("colony.read", {"path": "a.py"}, page)
        out = receipts.collect([event, message], {"a.py": "e" * 64})["tool_receipts"][0]["outcome"]
        assert (out.get("matched_evidence_ref") == 1) == issued


def test_disputed_save_and_short_read_match_only_their_events():
    saved = "f" * 32
    ref = "x" * 24
    short = "read:" + ref[:10]
    message = final()
    text = f"File lines 1–5 ({short}). Published rule; stored successfully, ID {saved}"
    message["item"]["text"] = text
    files = {"a.py": "a" * 64}
    page = dict(path="a.py", evidence_ref=ref, complete_file=True, evidence_refs=[short])
    read = call("colony.read", {"path": "a.py"}, page)
    write = call("colony.publish", {"content": "rule", "applicability": "scope"}, dict(stored=True, id=saved))
    packet = receipts.collect([read, write, message], files)
    tools = packet["tool_receipts"]
    receipts.validate(tools, packet["tool_receipt_limits"], files)
    assert tools[0]["outcome"]["matched_evidence_ref"] == 1
    assert tools[1]["outcome"]["publication_id_check"] == "match"
    masked = receipts.mask_publication_ids(text)
    assert "([evidence-ref-1])" in masked and "ID [publication-id]" in masked
    for token in (short, saved, ref):
        assert token not in masked + json.dumps(packet)
    assert receipts.collect([message], files)["tool_receipts"] == []
    assert receipts.mask_publication_ids(f"hash {saved} symbol {ref} ({ref})") == f"hash {saved} symbol {ref} ({ref})"
    subject = dict(answer=masked, tool_receipts=tools)
    case = dict(findings=[dict(kind="concern", anchor=dict(text="ID [publication-id]"))],
                judgments=dict(correct=dict(verdict="unresolved", evidence=[0]), grounded=dict(verdict="passed")))
    assert quality.receipt_adjudication(subject, [case]) == [
        dict(reviewer=0, obligation="correct", label="[publication-id]", receipts=["tool-2"])]
    assert case["judgments"]["correct"]["verdict"] == "unresolved"
    case["findings"][0]["anchor"]["text"] = "File lines"
    assert not quality.receipt_adjudication(subject, [case])


def test_explicit_save_with_unlabelled_identifier_compares_only_to_this_save():
    saved = "b" * 32
    message = final()
    message["item"]["text"] = f"Published reusable behavior finding: {saved}"
    assert receipts.mask_publication_ids(message["item"]["text"]).endswith(": [publication-id]")
    for identifier, expected in [(saved, "match"), ("a" * 32, "mismatch")]:
        event = call("colony.publish", {"content": "rule"}, dict(stored=True, id=identifier))
        packet = receipts.collect([event, message], {})
        receipts.validate(packet["tool_receipts"], packet["tool_receipt_limits"], {})
        assert packet["tool_receipts"][0]["outcome"]["publication_id_check"] == expected
    for text in (f"finding: {saved}", f"Published source hash: {saved}", f"Saved trail: {saved}0"):
        assert receipts.mask_publication_ids(text) == text


def test_numbered_claims_compare_individually_without_issuing_new_handles():
    one, two = "a" * 32, "b" * 32
    ref = "x" * 24
    message = final()
    message["item"]["text"] = (f"publication id {one}, finding id {two}, trail id {one}. "
                               f"Evidence ref {ref}, (read:{ref[:10]})")
    write = call("colony.publish", {"content": "rule", "applicability": "scope"}, dict(stored=True, id=two))
    read = call("colony.read", {"path": "a.py"}, dict(path="a.py", evidence_ref=ref, complete_file=True))
    files = {"a.py": "e" * 64}
    packet = receipts.collect([write, read, message], files)
    tools = packet["tool_receipts"]
    receipts.validate(tools, packet["tool_receipt_limits"], files)
    assert tools[0]["outcome"]["claim_checks"] == ["mismatch", "match"]
    assert tools[1]["outcome"]["claim_checks"] == ["match", "mismatch"]
    assert receipts.mask_publication_ids(message["item"]["text"]).count("[publication-id-1]") == 2
    tools[0]["outcome"]["claim_checks"][0] = "match"
    with pytest.raises(ValueError):
        receipts.validate(tools, packet["tool_receipt_limits"], files)


@pytest.mark.parametrize("bad", ["read:abcdefgh", "read:abcdefghijk", "read:abcdefghij-extra"])
def test_partial_selector_is_not_a_claim(bad):
    assert receipts.mask_publication_ids(f"({bad})") == f"({bad})"


def test_result_last_keeps_the_same_output_mapping_as_result_first():
    assert output.result_instruction({}) == output.RESULT_INSTRUCTION
    guidance = output.result_instruction(dict(result_position="last"))
    mapping = output.RESULT_INSTRUCTION.split("question order. ")[1].split(" Then give")[0]
    assert guidance.endswith(mapping)
    assert guidance.count("RESULTS=") == 1
