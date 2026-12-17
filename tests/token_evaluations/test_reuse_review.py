"""Evidence visible at decision time, with no raw opaque handles in reviews."""
import hashlib
import json

import pytest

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
