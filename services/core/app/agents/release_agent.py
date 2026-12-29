from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AgentFinding, Execution, Requirement, TestCase
from .base import BaseAgent
from .contracts import AgentContext, GateError, ReleaseAgentOutput


@dataclass
class ReleaseInput:
    project_id: str
    approved_requirements: int
    pending_requirements: int
    approved_cases: int
    pending_cases: int
    passed_runs: int
    failed_runs: int
    blocked_runs: int
    open_findings: int
    not_verified_runs: int = 0


class ReleaseReadinessAgent(BaseAgent[ReleaseInput, ReleaseAgentOutput]):
    name = "release_readiness_agent"
    prompt_file = "release_agent_v1.txt"
    prompt_version = "release_agent_v1"
    output_model = ReleaseAgentOutput

    def build_input(self, db: Session, ctx: AgentContext) -> ReleaseInput:
        pid = ctx.project_id
        approved_req = db.scalar(select(func.count()).select_from(Requirement).where(Requirement.project_id == pid, Requirement.approval_status == "approved")) or 0
        pending_req = db.scalar(select(func.count()).select_from(Requirement).where(Requirement.project_id == pid, Requirement.approval_status == "pending")) or 0
        approved_cases = db.scalar(select(func.count()).select_from(TestCase).where(TestCase.project_id == pid, TestCase.approval_status == "approved")) or 0
        pending_cases = db.scalar(select(func.count()).select_from(TestCase).where(TestCase.project_id == pid, TestCase.approval_status == "pending")) or 0
        passed = db.scalar(select(func.count()).select_from(Execution).where(Execution.project_id == pid, Execution.status == "PASS")) or 0
        failed = db.scalar(select(func.count()).select_from(Execution).where(Execution.project_id == pid, Execution.status == "FAIL")) or 0
        blocked = db.scalar(select(func.count()).select_from(Execution).where(Execution.project_id == pid, Execution.status == "BLOCKED")) or 0
        not_verified = db.scalar(select(func.count()).select_from(Execution).where(Execution.project_id == pid, Execution.status == "NOT_VERIFIED")) or 0
        open_findings = db.scalar(select(func.count()).select_from(AgentFinding).where(AgentFinding.project_id == pid, AgentFinding.approval_status == "pending")) or 0
        return ReleaseInput(
            project_id=pid,
            approved_requirements=int(approved_req),
            pending_requirements=int(pending_req),
            approved_cases=int(approved_cases),
            pending_cases=int(pending_cases),
            passed_runs=int(passed),
            failed_runs=int(failed),
            blocked_runs=int(blocked),
            open_findings=int(open_findings),
            not_verified_runs=int(not_verified),
        )

    def render_prompt(self, data: ReleaseInput) -> str:
        template = self.load_prompt_template()
        metrics = json.dumps(data.__dict__, indent=2)
        return f"{template}\n\nBEGIN UNTRUSTED SOURCE DATA\n{metrics}\nEND UNTRUSTED SOURCE DATA"

    def local_draft(self, data: ReleaseInput) -> tuple[str, dict[str, object]]:
        blockers: list[str] = []
        score = 100
        if data.approved_requirements == 0:
            blockers.append("No approved requirements yet.")
            score -= 40
        if data.approved_cases == 0:
            blockers.append("No approved test cases yet.")
            score -= 30
        if data.failed_runs > 0:
            blockers.append(f"{data.failed_runs} failed test execution(s) recorded.")
            score -= min(40, data.failed_runs * 15)
        if data.blocked_runs > 0:
            blockers.append(f"{data.blocked_runs} blocked test execution(s) recorded.")
            score -= min(25, data.blocked_runs * 10)
        if data.not_verified_runs > 0:
            blockers.append(f"{data.not_verified_runs} run(s) not verified: some checks have no defined expected result.")
            score -= min(25, data.not_verified_runs * 10)
        if data.pending_requirements > 0:
            blockers.append(f"{data.pending_requirements} requirement(s) still pending review.")
            score -= 10
        if data.passed_runs == 0 and data.approved_cases > 0:
            blockers.append("No passing test runs recorded yet.")
            score -= 20
        score = max(0, min(100, score))

        if data.failed_runs > 0 or data.approved_requirements == 0 or data.approved_cases == 0:
            verdict = "NO_GO"
        elif blockers:
            verdict = "CONDITIONAL"
        else:
            verdict = "GO"

        quote = (
            f"approved_requirements={data.approved_requirements}, approved_cases={data.approved_cases}, "
            f"passed={data.passed_runs}, failed={data.failed_runs}, blocked={data.blocked_runs}, not_verified={data.not_verified_runs}"
        )
        summary = f"Release verdict: {verdict} (score {score}/100). " + (
            f"{len(blockers)} blocker(s) need attention before release." if blockers else "All readiness checks passed."
        )
        payload = {
            "verdict": verdict,
            "score": score,
            "summary": summary,
            "blockers": blockers,
            "source_ref": "Line 1 · Release Readiness",
            "quote": quote,
        }
        return json.dumps(payload), {"model": "local-deterministic", "tokens_in": None, "tokens_out": None}

    def count_proposed(self, output: ReleaseAgentOutput) -> int:
        return 1

    def validate(self, output: ReleaseAgentOutput, data: ReleaseInput, db: Session) -> list[GateError]:
        errors: list[GateError] = []
        if data.failed_runs > 0 and output.verdict == "GO":
            errors.append(
                GateError(
                    code="INVALID_GO_WITH_FAILURES",
                    path="verdict",
                    message="Cannot emit GO while failed test runs exist",
                )
            )
        return errors

    def persist(
        self,
        db: Session,
        output: ReleaseAgentOutput,
        data: ReleaseInput,
        run_id: str,
        provider: str,
        model_version: str,
    ) -> int:
        title = f"Release Readiness: {output.verdict} ({output.score}/100)"
        detail = output.summary + ("\nBlockers:\n- " + "\n- ".join(output.blockers) if output.blockers else "")
        digest = hashlib.sha256(f"release|{run_id}|{output.verdict}".encode()).hexdigest()
        db.add(
            AgentFinding(
                id=str(uuid4()),
                project_id=data.project_id,
                source_id=None,
                agent_run_id=run_id,
                kind="question",
                title=title,
                detail=detail,
                payload_json=json.dumps({"verdict": output.verdict, "score": output.score, "blockers": output.blockers}),
                source_ref=output.source_ref,
                quote=output.quote,
                provenance="ai_suggested",
                approval_status="pending",
                prompt_version=self.prompt_version,
                model_version=model_version,
                provider=provider,
                dedupe_hash=digest,
            )
        )
        return 1
