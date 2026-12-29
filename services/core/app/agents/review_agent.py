from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AgentFinding, AgentRun, Requirement, SourceRegistry, TestCase
from ..traceability import _paragraphs, extract_source_text
from .base import BaseAgent
from .contracts import AgentContext, GateError, ReviewAgentOutput


SUMMARY_REF = "Line 1 · Review"
REF_PATTERN = re.compile(r"^(Paragraph|Row|Line) \d+( · .+)?$")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


def _review_hash(area: str, title: str, source_ref: str) -> str:
    return hashlib.sha256(f"review|{area}|{_norm(title)}|{_norm(source_ref)}".encode()).hexdigest()


def _case_ref(case: TestCase) -> str:
    if case.source_ref:
        return case.source_ref
    try:
        return str((json.loads(case.details_json or "{}").get("trace") or {}).get("page_ref") or "")
    except json.JSONDecodeError:
        return ""


@dataclass
class ReviewInput:
    project_id: str
    checks: list[dict[str, str]] = field(default_factory=list)
    evidence: dict[str, list[str]] = field(default_factory=dict)

    def add(self, area: str, severity: str, title: str, detail: str, ref: str, quote: str) -> None:
        ref = ref if ref and REF_PATTERN.match(ref) else SUMMARY_REF
        quote = quote.strip() if len(quote.strip()) >= 8 else title[:380]
        self.evidence.setdefault(ref, []).append(quote)
        self.checks.append({"area": area, "severity": severity, "title": title, "detail": detail, "source_ref": ref, "quote": quote})


class ReviewAgent(BaseAgent[ReviewInput, ReviewAgentOutput]):
    name = "review_agent"
    prompt_file = "review_agent_v1.txt"
    prompt_version = "review_agent_v1"
    output_model = ReviewAgentOutput

    def build_input(self, db: Session, ctx: AgentContext) -> ReviewInput:
        pid = ctx.project_id
        data = ReviewInput(project_id=pid)
        reqs = list(db.scalars(select(Requirement).where(Requirement.project_id == pid)).all())
        req_by_id = {r.id: r for r in reqs}
        cases = list(db.scalars(select(TestCase).where(TestCase.project_id == pid, TestCase.approval_status != "rejected")).all())

        for case in cases:
            if case.requirement_id is None:
                continue
            req = req_by_id.get(case.requirement_id)
            if req is None or req.approval_status == "rejected":
                data.add("test_cases", "high", f"Test case linked to a rejected or missing requirement: {case.title[:120]}",
                         "This test case still counts in export and runs, but its requirement is gone or rejected. Reject it or relink it.",
                         _case_ref(case), case.title[:380])
            elif case.approval_status == "approved" and not _case_ref(case):
                data.add("test_cases", "medium", f"Approved test case has no source reference: {case.title[:120]}",
                         "It cannot be traced back to the document. Add the paragraph or row it tests.",
                         SUMMARY_REF, case.title[:380])

        covered = Counter(c.requirement_id for c in cases if c.requirement_id)
        for req in reqs:
            if req.approval_status == "approved" and covered.get(req.id, 0) == 0:
                data.add("requirements", "medium", f"Approved requirement has no test cases ({req.page_ref or 'no reference'})",
                         "Generate scenarios for it or reject it if it is not testable.", req.page_ref or SUMMARY_REF, req.rule_text[:380])

        seen_text: dict[str, Requirement] = {}
        for req in reqs:
            if req.approval_status != "approved":
                continue
            key = _norm(req.rule_text)
            if key in seen_text:
                data.add("requirements", "medium", f"Same requirement approved twice ({req.page_ref or 'no reference'})",
                         f"It duplicates the requirement at {seen_text[key].page_ref or 'another place'}. Reject one so tests are not doubled.",
                         req.page_ref or SUMMARY_REF, req.rule_text[:380])
            else:
                seen_text[key] = req

        refs_by_source: dict[str, set[str]] = {}
        for req in reqs:
            if req.provenance != "ai_suggested" or req.approval_status == "rejected" or not req.source_id or not req.page_ref:
                continue
            if req.source_id not in refs_by_source:
                source = db.get(SourceRegistry, req.source_id)
                refs_by_source[req.source_id] = {ref for _text, ref in _paragraphs(extract_source_text(source))} if source else set()
            if req.page_ref not in refs_by_source[req.source_id]:
                data.add("requirements", "high", f"AI requirement points to text that is no longer in the document ({req.page_ref})",
                         "The document changed after the agent ran. Re-run the Requirement Agent or reject this item.",
                         req.page_ref, req.rule_text[:380])

        pending = Counter(
            kind for kind in db.scalars(select(AgentFinding.kind).where(AgentFinding.project_id == pid, AgentFinding.approval_status == "pending")).all()
        )
        for kind in ("question", "gap", "defect"):
            if pending.get(kind):
                line = f"{pending[kind]} pending agent {kind} item(s) waiting for a decision."
                data.add("analysis" if kind != "defect" else "defects", "low", f"{pending[kind]} {kind} item(s) still need a decision",
                         "Approve or reject them so the analysis and release decision are based on settled facts.", SUMMARY_REF, line)

        runs = list(db.scalars(select(AgentRun).where(AgentRun.project_id == pid).order_by(AgentRun.created_at.desc()).limit(30)).all())
        bad = [r for r in runs if r.outcome in {"rejected", "failed"}]
        if bad:
            by_agent: dict[str, int] = defaultdict(int)
            for r in bad:
                by_agent[r.agent_name] += 1
            line = "Recent agent runs rejected or failed: " + ", ".join(f"{name} x{count}" for name, count in sorted(by_agent.items())) + "."
            data.add("agents", "medium", "Some agent runs were rejected by the safety gate",
                     "Check the gate errors on the agent runs. Repeated rejections mean the prompt or input needs fixing.", SUMMARY_REF, line)
        return data

    def render_prompt(self, data: ReviewInput) -> str:
        template = self.load_prompt_template()
        lines = [f"[{c['source_ref']}] ({c['area']}, {c['severity']}) {c['title']} :: {c['quote']}" for c in data.checks]
        return f"{template}\n\nBEGIN UNTRUSTED SOURCE DATA\n" + ("\n".join(lines) or f"[{SUMMARY_REF}] No issues detected.") + "\nEND UNTRUSTED SOURCE DATA"

    def local_draft(self, data: ReviewInput) -> tuple[str, dict[str, object]]:
        findings = data.checks[:100]
        high = sum(1 for f in findings if f["severity"] == "high")
        verdict = "NEEDS_WORK" if high or any(f["severity"] == "medium" for f in findings) else "PASS"
        summary = (
            f"Review {verdict}: {len(findings)} finding(s), {high} high severity."
            if findings else "Review PASS: no problems found across requirements, test cases, defects and agent runs."
        )
        return json.dumps({"verdict": verdict, "summary": summary, "findings": findings}), {
            "model": "local-deterministic", "tokens_in": None, "tokens_out": None,
        }

    def drop_existing(self, output: ReviewAgentOutput, data: ReviewInput, db: Session) -> ReviewAgentOutput:
        existing = set(db.scalars(select(AgentFinding.dedupe_hash).where(
            AgentFinding.project_id == data.project_id, AgentFinding.kind == "review", AgentFinding.approval_status == "pending",
        )).all())
        return output.model_copy(update={"findings": [
            f for f in output.findings if _review_hash(f.area, f.title, f.source_ref) not in existing
        ]})

    def count_proposed(self, output: ReviewAgentOutput) -> int:
        return len(output.findings) + 1

    def validate(self, output: ReviewAgentOutput, data: ReviewInput, db: Session) -> list[GateError]:
        errors: list[GateError] = []
        seen: set[str] = set()
        for idx, item in enumerate(output.findings):
            path = f"findings[{idx}]"
            texts = data.evidence.get(item.source_ref)
            if texts is None:
                errors.append(GateError(code="SOURCE_REF_UNKNOWN", path=f"{path}.source_ref", message="source_ref was not in the review input"))
            elif not any(_norm(item.quote) in _norm(text) for text in texts):
                errors.append(GateError(code="QUOTE_NOT_IN_SOURCE", path=f"{path}.quote", message="Quote does not match the review evidence"))
            digest = _review_hash(item.area, item.title, item.source_ref)
            if digest in seen:
                errors.append(GateError(code="DUPLICATE_IN_OUTPUT", path=path, message="Duplicate review finding"))
            seen.add(digest)
        if data.checks and not output.findings:
            errors.append(GateError(code="MISSED_ISSUES", path="findings", message="Deterministic checks found issues but the review returned none"))
        return errors

    def persist(
        self,
        db: Session,
        output: ReviewAgentOutput,
        data: ReviewInput,
        run_id: str,
        provider: str,
        model_version: str,
    ) -> int:
        existing = set(
            db.scalars(select(AgentFinding.dedupe_hash).where(
                AgentFinding.project_id == data.project_id, AgentFinding.kind == "review", AgentFinding.approval_status == "pending",
            )).all()
        )
        inserted = 0

        def add(title: str, detail: str, ref: str, quote: str, payload: dict, digest: str) -> None:
            nonlocal inserted
            db.add(AgentFinding(
                id=str(uuid4()), project_id=data.project_id, source_id=None, agent_run_id=run_id,
                kind="review", title=title, detail=detail, payload_json=json.dumps(payload),
                source_ref=ref, quote=quote, provenance="ai_suggested", approval_status="pending",
                prompt_version=self.prompt_version, model_version=model_version, provider=provider, dedupe_hash=digest,
            ))
            inserted += 1

        add(f"Review verdict: {output.verdict} ({len(output.findings)} finding(s))", output.summary, SUMMARY_REF,
            output.summary[:400], {"verdict": output.verdict, "summary": True},
            hashlib.sha256(f"review-summary|{run_id}".encode()).hexdigest())
        for item in output.findings:
            digest = _review_hash(item.area, item.title, item.source_ref)
            if digest in existing:
                continue
            add(item.title, item.detail, item.source_ref, item.quote, {"area": item.area, "severity": item.severity}, digest)
        return inserted
