from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AgentFinding, Requirement, TestCase
from .base import BaseAgent
from .contracts import AgentContext, GateError, QualityAgentOutput


def _finding_hash(kind: str, title: str, source_ref: str) -> str:
    return hashlib.sha256(f"{kind}|{title.strip().casefold()}|{source_ref.strip().casefold()}".encode()).hexdigest()


@dataclass
class QualityInput:
    project_id: str
    requirements: list[Requirement]
    cases_by_req: dict[str, list[TestCase]]
    valid_refs: set[str]


class QualityReviewAgent(BaseAgent[QualityInput, QualityAgentOutput]):
    name = "quality_review_agent"
    prompt_file = "quality_agent_v1.txt"
    prompt_version = "quality_agent_v1"
    output_model = QualityAgentOutput

    def build_input(self, db: Session, ctx: AgentContext) -> QualityInput:
        reqs = list(
            db.scalars(
                select(Requirement).where(
                    Requirement.project_id == ctx.project_id,
                    Requirement.approval_status == "approved",
                )
            ).all()
        )
        cases = list(
            db.scalars(
                select(TestCase).where(
                    TestCase.project_id == ctx.project_id,
                    TestCase.approval_status != "rejected",
                )
            ).all()
        )
        by_req: dict[str, list[TestCase]] = {}
        for case in cases:
            if case.requirement_id:
                by_req.setdefault(case.requirement_id, []).append(case)
        valid_refs = {r.page_ref for r in reqs if r.page_ref}
        valid_refs.add("Line 1 · Quality Review")
        return QualityInput(project_id=ctx.project_id, requirements=reqs, cases_by_req=by_req, valid_refs=valid_refs)

    def render_prompt(self, data: QualityInput) -> str:
        template = self.load_prompt_template()
        lines = []
        for req in data.requirements[:40]:
            cases = data.cases_by_req.get(req.id, [])
            types = sorted({c.scenario_type for c in cases})
            lines.append(f"[{req.page_ref or 'Line 1 · Quality Review'}] {req.rule_text[:200]} | cases={len(cases)} types={types}")
        return f"{template}\n\nBEGIN UNTRUSTED SOURCE DATA\n" + "\n".join(lines) + "\nEND UNTRUSTED SOURCE DATA"

    def local_draft(self, data: QualityInput) -> tuple[str, dict[str, object]]:
        findings: list[dict[str, object]] = []
        for req in data.requirements:
            ref = req.page_ref or "Line 1 · Quality Review"
            quote = req.rule_text[:300]
            cases = data.cases_by_req.get(req.id, [])
            types = {c.scenario_type for c in cases}
            if not cases:
                findings.append(
                    {
                        "kind": "gap",
                        "title": f"No test cases for approved requirement ({ref})",
                        "detail": f"Approved requirement '{req.rule_text[:140]}' has 0 test cases.",
                        "severity": "high",
                        "source_ref": ref,
                        "quote": quote,
                    }
                )
            elif "negative" not in types:
                findings.append(
                    {
                        "kind": "gap",
                        "title": f"Missing negative test coverage ({ref})",
                        "detail": f"Requirement '{req.rule_text[:140]}' has {len(cases)} case(s) ({', '.join(sorted(types))}) but no negative test.",
                        "severity": "medium",
                        "source_ref": ref,
                        "quote": quote,
                    }
                )
        if not findings:
            findings.append(
                {
                    "kind": "question",
                    "title": "Coverage check passed — ready for human sign-off?",
                    "detail": f"All {len(data.requirements)} approved requirement(s) have test cases including negative coverage.",
                    "severity": "low",
                    "source_ref": "Line 1 · Quality Review",
                    "quote": f"Audited {len(data.requirements)} approved requirement(s).",
                }
            )
        unique: dict[str, dict[str, object]] = {}
        for item in findings:
            unique.setdefault(_finding_hash(str(item["kind"]), str(item["title"]), str(item["source_ref"])), item)
        return json.dumps({"findings": list(unique.values())[:50]}), {"model": "local-deterministic", "tokens_in": None, "tokens_out": None}

    def drop_existing(self, output: QualityAgentOutput, data: QualityInput, db: Session) -> QualityAgentOutput:
        existing = set(db.scalars(select(AgentFinding.dedupe_hash).where(
            AgentFinding.project_id == data.project_id, AgentFinding.approval_status == "pending",
        )).all())
        return output.model_copy(update={"findings": [
            f for f in output.findings if _finding_hash(f.kind, f.title, f.source_ref) not in existing
        ]})

    def count_proposed(self, output: QualityAgentOutput) -> int:
        return len(output.findings)

    def validate(self, output: QualityAgentOutput, data: QualityInput, db: Session) -> list[GateError]:
        errors: list[GateError] = []
        if not output.findings:
            return [GateError(code="EMPTY_OUTPUT", path="findings", message="No quality findings returned")]
        seen: set[str] = set()
        for idx, item in enumerate(output.findings):
            if item.source_ref not in data.valid_refs:
                errors.append(GateError(code="SOURCE_REF_UNKNOWN", path=f"findings[{idx}].source_ref", message="Unknown source_ref"))
            digest = _finding_hash(item.kind, item.title, item.source_ref)
            if digest in seen:
                errors.append(GateError(code="DUPLICATE_IN_OUTPUT", path=f"findings[{idx}]", message="Duplicate finding"))
            seen.add(digest)
        return errors

    def persist(
        self,
        db: Session,
        output: QualityAgentOutput,
        data: QualityInput,
        run_id: str,
        provider: str,
        model_version: str,
    ) -> int:
        existing = set(
            db.scalars(select(AgentFinding.dedupe_hash).where(
                AgentFinding.project_id == data.project_id, AgentFinding.approval_status == "pending",
            )).all()
        )
        inserted = 0
        for item in output.findings:
            if _finding_hash(item.kind, item.title, item.source_ref) in existing:
                continue
            db.add(
                AgentFinding(
                    id=str(uuid4()),
                    project_id=data.project_id,
                    source_id=None,
                    agent_run_id=run_id,
                    kind=item.kind,
                    title=item.title,
                    detail=item.detail,
                    payload_json=json.dumps({"severity": item.severity, "agent": self.name}),
                    source_ref=item.source_ref,
                    quote=item.quote,
                    provenance="ai_suggested",
                    approval_status="pending",
                    prompt_version=self.prompt_version,
                    model_version=model_version,
                    provider=provider,
                    dedupe_hash=_finding_hash(item.kind, item.title, item.source_ref),
                )
            )
            inserted += 1
        return inserted
