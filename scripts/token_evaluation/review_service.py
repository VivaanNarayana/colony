"""One lossless masked case at a time, with packet-bound paging and evidence references."""

import argparse
import json
import re
import secrets
import sys
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from colony.onboard_io import safe_path, write_new


class ReviewField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Finding(ReviewField):
    kind: Literal["support", "concern", "omission", "counterexample"]
    claim_type: Literal["task", "source", "tool"]
    quote: str
    references: str = Field(description="Space-separated path:N-M or tool-N from this case. Use an empty string for a task omission.")
    rationale: str


class Judgment(ReviewField):
    verdict: Literal["passed", "failed", "unresolved"]
    rationale: str
    findings: list[Finding]


class Grade(ReviewField):
    uncertainty: str
    complete: Judgment = Field(description="Use task claims for requested deliverables. For an omission use an empty quote.")
    correct: Judgment = Field(description="Use source or tool claims. Check each material assertion against current truth.")
    grounded: Judgment = Field(description="Use source or tool claims. Cite observed lines or the relevant receipt.")


class MaskedReviewServer(FastMCP):
    async def call_tool(self, name, arguments):
        try:
            return await super().call_tool(name, arguments)
        except ToolError as exc:
            reason = exc.__cause__
            if isinstance(reason, ValidationError):
                loc = reason.errors(include_input=False)[0]["loc"]
                raise ToolError("Invalid field: " + ".".join(map(str, loc))) from None
            raise


class CaseReview:
    def __init__(self, rows, packet_hash, results, quality, *, presentation="full"):
        if quality.packet_digest(rows) != packet_hash:
            raise ValueError("Masked packet changed")
        if presentation not in {"full", "ranges"}:
            raise ValueError("Unknown evidence presentation")
        self.presentation = presentation
        self.rows = rows
        self.handles = {row["case"]: secrets.token_hex(12) for row in rows}
        self.results = safe_path(results)
        self.quality = quality
        for row in rows:
            if not re.fullmatch("[0-9a-f]{32}", row["case"]):
                raise ValueError("Invalid case ID")

    def grade_file(self, case):
        return safe_path(self.results / (case + ".grade.json"))

    def current(self):
        return next((s for s in self.rows if not self.grade_file(s["case"]).exists()), None)

    def bound(self, handle):
        subject = self.current()
        if not subject or handle != self.handles[subject["case"]]:
            raise ValueError("Invalid field: handle")
        return subject

    def next_case(self):
        s = self.current()
        if s is None:
            return {"finished": True, "cases_graded": len(self.rows)}
        sources = {
            f["path"]: {
                "sha256": f["sha256"],
                "numbered_lines": "\n".join(
                    f"{i}: {v}" for i, v in enumerate(f["content"].splitlines(), 1)
                ),
            }
            for f in s["current_sources"]
        }
        fields = (
            "question",
            "answer",
            "oracle",
            "rubric",
            "output_instruction",
            "observed_current_evidence",
            "evidence_limit",
            "tool_receipts",
            "tool_receipt_limits",
        )
        evidence = {k: s[k] for k in fields}
        if self.presentation == "ranges":
            # Packet validation already checked each excerpt against its frozen source.
            ranges = {}
            for span in sorted(s["observed_current_evidence"], key=lambda x: (x["path"], x["start"], x["end"])):
                intervals = ranges.setdefault(span["path"], [])
                if intervals and span["start"] <= intervals[-1][1] + 1:
                    intervals[-1][1] = max(intervals[-1][1], span["end"])
                else:
                    intervals.append([span["start"], span["end"]])
            del evidence["observed_current_evidence"]
            evidence["observed_line_ranges"] = ranges
        return {
            "handle": self.handles[s["case"]],
            "sections": list(s),
            "current_sources": sources,
            **evidence,
        }

    def page(self, handle, section, start=0, characters=9000):
        subject = self.bound(handle)
        if section not in subject or start < 0 or not 1 <= characters <= 12000:
            raise ValueError("Unknown section or invalid page")
        raw = json.dumps(subject[section], ensure_ascii=False)
        if start > len(raw):
            raise ValueError("Offset exceeds section length")
        end = min(len(raw), start + characters)
        return {
            "handle": handle,
            "section": section,
            "start": start,
            "next": end if end < len(raw) else None,
            "json_fragment": raw[start:end],
        }

    def finding(self, s, dim, item):
        kind, claim, quote, references, reason = (
            item.kind,
            item.claim_type,
            item.quote,
            item.references,
            item.rationale,
        )
        sources = {f["path"]: f for f in s["current_sources"]}
        receipts = {r["id"]: r for r in s["tool_receipts"]}
        lines, tools = [], []
        for ref in references.split():
            if ref in receipts:
                tools.append({"id": ref, "sha256": self.quality.digest(receipts[ref])})
                continue
            match = re.fullmatch(r"(.+):(\d+)(?:-(\d+))?", ref)
            if not match or match[1] not in sources:
                raise ValueError("Unknown source or receipt in current case")
            f = sources[match[1]]
            start, end = int(match[2]), int(match[3] or match[2])
            text = f["content"].splitlines()
            if not 1 <= start <= end <= len(text):
                raise ValueError("Citation exceeds current source")
            lines.append(
                {
                    "path": f["path"],
                    "sha256": f["sha256"],
                    "start": start,
                    "end": end,
                    "text": "\n".join(text[start - 1 : end]),
                }
            )
        if kind == "omission" and dim == "complete" and quote == "":
            anchor = {"whole_answer_sha256": s["answer_sha256"]}
        else:
            if quote == "*" and kind == "support" and dim == "complete":
                quote = s["answer"]
            if not quote or quote == "*" or quote not in s["answer"]:
                raise ValueError("Quote the localized claim in this answer")
            start = s["answer"].index(quote)
            anchor = {"start": start, "end": start + len(quote), "text": quote}
        finding = {
            "obligation": dim,
            "kind": kind,
            "claim_type": claim,
            "rationale": reason,
            "anchor": anchor,
            "sources": lines,
            "tool_receipts": tools,
            "counterexample": reason if kind == "counterexample" else "",
        }
        self.quality._finding(s, finding)
        return finding

    def submit(self, handle, grade):
        s = self.bound(handle)
        result = {
            "case": s["case"],
            "uncertainty": grade.uncertainty,
            "findings": [],
            "judgments": {},
        }
        if not grade.uncertainty.strip():
            raise ValueError("Invalid field: uncertainty")
        for dim in ("complete", "correct", "grounded"):
            judgment = getattr(grade, dim)
            start = len(result["findings"])
            for index, item in enumerate(judgment.findings):
                try:
                    result["findings"].append(self.finding(s, dim, item))
                except ValueError as exc:
                    raise ValueError(f"{dim}.findings[{index}]: {exc}") from None
            result["judgments"][dim] = {
                "verdict": judgment.verdict,
                "rationale": judgment.rationale,
                "evidence": list(range(start, len(result["findings"]))),
            }
            try:
                self.quality._judgment(s, result, dim, result["judgments"][dim])
            except ValueError as exc:
                raise ValueError(f"{dim}: {exc}") from None
        write_new(self.grade_file(s["case"]), json.dumps(result, ensure_ascii=False).encode())
        return self.next_case()


def main():
    parser = argparse.ArgumentParser()
    for arg in ("packet", "packet_sha256", "results", "scripts"):
        parser.add_argument(arg)
    parser.add_argument("--presentation", choices=("full", "ranges"), default="full")
    args = parser.parse_args()
    sys.path.insert(0, str(safe_path(Path(args.scripts))))
    from token_evaluation import quality

    rows = json.loads(safe_path(Path(args.packet)).read_bytes())
    quality.validate_packet(rows)
    review = CaseReview(rows, args.packet_sha256, Path(args.results), quality, presentation=args.presentation)
    server = MaskedReviewServer("masked-review")

    @server.tool()
    def next_case() -> dict:
        """Get the current masked case and its submission handle."""
        return review.next_case()

    @server.tool()
    def inspect_case(handle: str, section: str, start: int = 0, characters: int = 9000) -> dict:
        """Page a section of the current case without truncating its evidence."""
        return review.page(handle, section, start, characters)

    @server.tool()
    def submit(handle: str, grade: Grade) -> dict:
        """Submit all three independent judgments for this handle and receive the next case."""
        return review.submit(handle, grade)

    server.run()


if __name__ == "__main__":
    main()
