from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..live_runner import LivePlanError, parse_plan
from ..models import AgentFinding, TestCase
from .base import BaseAgent
from .contracts import AgentContext, GateError, LiveQAAgentOutput

MAX_CASES_PER_RUN = 25
PATH_RE = re.compile(r"(?<!\w)(/[a-z0-9][a-z0-9/_-]{1,120})", re.I)


def _section_for(case: TestCase) -> str:
    try:
        ref = str((json.loads(case.details_json or "{}").get("trace") or {}).get("page_ref") or case.source_ref or "")
    except json.JSONDecodeError:
        ref = case.source_ref or ""
    if "·" in ref:
        return ref.split("·", 1)[1].strip() or "General"
    return ref.strip() or "General"


def _source_ref_for(case: TestCase) -> str:
    try:
        ref = str((json.loads(case.details_json or "{}").get("trace") or {}).get("page_ref") or case.source_ref or "")
    except json.JSONDecodeError:
        ref = case.source_ref or ""
    return ref.strip() or f"TestCase {case.id[:8]}"


def _guess_path(case: TestCase) -> str:
    blob = " ".join([case.title, case.expected_result, case.steps_json or ""])
    match = PATH_RE.search(blob)
    if match:
        return match.group(1)
    return "/"


@dataclass
class LiveQAInput:
    project_id: str
    cases: list[TestCase]
    by_id: dict[str, TestCase] = field(default_factory=dict)


class LiveQAAgent(BaseAgent[LiveQAInput, LiveQAAgentOutput]):
    name = "live_qa_agent"
    prompt_file = "live_qa_agent_v1.txt"
    prompt_version = "live_qa_agent_v1"
    output_model = LiveQAAgentOutput

    def build_input(self, db: Session, ctx: AgentContext) -> LiveQAInput:
        query = select(TestCase).where(
            TestCase.project_id == ctx.project_id,
            TestCase.approval_status == "approved",
        )
        if ctx.rule_ids:
            query = query.where(TestCase.id.in_(ctx.rule_ids))
        done: set[str] = set()
        for finding in db.scalars(
            select(AgentFinding).where(AgentFinding.project_id == ctx.project_id, AgentFinding.kind == "live_qa")
        ).all():
            case_id = json.loads(finding.payload_json or "{}").get("test_case_id")
            if case_id:
                done.add(case_id)
        cases = []
        for case in db.scalars(query).all():
            if case.id in done:
                continue
            try:
                details = json.loads(case.details_json or "{}")
            except json.JSONDecodeError:
                details = {}
            if details.get("live"):
                continue
            cases.append(case)
            if len(cases) >= MAX_CASES_PER_RUN:
                break
        return LiveQAInput(project_id=ctx.project_id, cases=cases, by_id={c.id: c for c in cases})

    def render_prompt(self, data: LiveQAInput) -> str:
        header = self.load_prompt_template().strip()
        rows = [
            f"- id={c.id} | module={_section_for(c)} | title={c.title} | expected={c.expected_result}"
            for c in data.cases
        ]
        return f"{header}\n\n<approved_test_cases>\n" + "\n".join(rows) + "\n</approved_test_cases>"

    def local_draft(self, data: LiveQAInput) -> tuple[str, dict[str, object]]:
        plans = []
        for case in data.cases:
            module_name = _section_for(case)
            path = _guess_path(case)
            expect = [module_name] if module_name != "General" else []
            plans.append({
                "test_case_id": case.id,
                "source_ref": _source_ref_for(case),
                "module_name": module_name,
                "mode": "read_only",
                "record_prefix": "QA-TEST",
                "steps": [
                    {
                        "name": case.title[:100],
                        "path": path,
                        "expect_text": expect,
                        "forbid_text": [],
                    }
                ],
            })
        return json.dumps({"plans": plans}), {"model": "local-deterministic"}

    def count_proposed(self, output: LiveQAAgentOutput) -> int:
        return len(output.plans)

    def validate(self, output: LiveQAAgentOutput, data: LiveQAInput, db: Session) -> list[GateError]:
        errors: list[GateError] = []
        for idx, item in enumerate(output.plans):
            path = f"plans[{idx}]"
            if item.test_case_id not in data.by_id:
                errors.append(GateError(code="UNKNOWN_TEST_CASE", path=f"{path}.test_case_id", message="Test case is not in this run"))
                continue
            try:
                parse_plan({
                    "mode": item.mode,
                    "record_prefix": item.record_prefix,
                    "steps": item.steps,
                })
            except LivePlanError as exc:
                errors.append(GateError(code="INVALID_LIVE_PLAN", path=path, message=str(exc)))
        return errors

    def persist(
        self,
        db: Session,
        output: LiveQAAgentOutput,
        data: LiveQAInput,
        run_id: str,
        provider: str,
        model_version: str,
    ) -> int:
        inserted = 0
        for item in output.plans:
            case = data.by_id[item.test_case_id]
            live_plan = {
                "mode": item.mode,
                "record_prefix": item.record_prefix,
                "steps": item.steps,
            }
            payload = {
                "test_case_id": case.id,
                "module_name": item.module_name,
                "live_plan": live_plan,
            }
            dedupe_hash = hashlib.sha256(f"live_qa|{case.id}".encode()).hexdigest()
            db.add(AgentFinding(
                id=str(uuid4()),
                project_id=data.project_id,
                agent_run_id=run_id,
                kind="live_qa",
                title=f"[{item.record_prefix}] Live QA plan: {case.title[:160]}",
                detail=f"Module: {item.module_name} · Mode: {item.mode} · Prefix: {item.record_prefix} · {len(item.steps)} screen(s)",
                source_ref=item.source_ref,
                quote=case.expected_result[:300],
                payload_json=json.dumps(payload, ensure_ascii=False),
                provenance="ai_suggested",
                approval_status="pending",
                dedupe_hash=dedupe_hash,
                prompt_version=self.prompt_version,
                model_version=model_version,
                provider=provider,
            ))
            inserted += 1
        return inserted
