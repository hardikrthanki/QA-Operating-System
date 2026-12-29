from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import PROJECTS_ROOT
from ..models import AgentFinding, Requirement, TestCase
from .automation_script import HELPER_FILE, HELPER_SOURCE, build_script, plan_for, summary_for
from .base import BaseAgent
from .contracts import AgentContext, AutomationAgentOutput, GateError


URL_PATTERN = re.compile(r"https?://", re.I)
WAIT_PATTERN = re.compile(r"waitForTimeout\s*\(", re.I)
SECRET_PATTERN = re.compile(r"(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*['\"][^'\"]+['\"]", re.I)
ACTION_PATTERN = re.compile(r"\.(click|fill|selectOption|check|press)\(|\b(loginAs|openMenu|clickAction)\(")
REF_PATTERN = re.compile(r"^(Paragraph|Row|Line) \d+( · .+)?$")
MAX_CASES_PER_RUN = 25


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    return (slug or "case")[:60].strip("-") or "case"


def _case_ref(case: TestCase) -> str:
    ref = case.source_ref
    if not ref:
        try:
            ref = str((json.loads(case.details_json or "{}").get("trace") or {}).get("page_ref") or "")
        except json.JSONDecodeError:
            ref = ""
    return ref if REF_PATTERN.match(ref) else ""


def _file_name(case: TestCase) -> str:
    return f"{_slug(case.title)[:50]}-{case.id[:8]}.spec.ts"


@dataclass
class AutomationInput:
    project_id: str
    cases: list[TestCase]
    by_id: dict[str, TestCase]
    refs: dict[str, str]
    reqs: dict[str, Requirement | None] = field(default_factory=dict)
    stale: dict[str, AgentFinding] = field(default_factory=dict)


class AutomationAgent(BaseAgent[AutomationInput, AutomationAgentOutput]):
    name = "automation_agent"
    prompt_file = "automation_agent_v3.txt"
    prompt_version = "automation_agent_v3"
    output_model = AutomationAgentOutput

    def build_input(self, db: Session, ctx: AgentContext) -> AutomationInput:
        query = select(TestCase).where(
            TestCase.project_id == ctx.project_id,
            TestCase.approval_status == "approved",
            TestCase.requirement_id.is_not(None),
        )
        if ctx.rule_ids:
            query = query.where(TestCase.id.in_(ctx.rule_ids))
        done: set[str] = set()
        stale: dict[str, AgentFinding] = {}
        for finding in db.scalars(
            select(AgentFinding).where(AgentFinding.project_id == ctx.project_id, AgentFinding.kind == "automation")
        ).all():
            case_id = json.loads(finding.payload_json or "{}").get("test_case_id")
            if finding.approval_status == "pending" and finding.prompt_version != self.prompt_version:
                stale[case_id] = finding
            else:
                done.add(case_id)
        cases = [c for c in db.scalars(query).all() if c.id not in done and _case_ref(c)][:MAX_CASES_PER_RUN]
        return AutomationInput(
            project_id=ctx.project_id,
            cases=cases,
            by_id={c.id: c for c in cases},
            refs={c.id: _case_ref(c) for c in cases},
            reqs={c.id: db.get(Requirement, c.requirement_id) for c in cases},
            stale={k: v for k, v in stale.items() if k in {c.id for c in cases}},
        )

    def render_prompt(self, data: AutomationInput) -> str:
        template = self.load_prompt_template()
        lines = []
        for c in data.cases:
            plan = plan_for(c, data.reqs.get(c.id), data.refs[c.id])
            flow = " | ".join(f"{s.action} (by {s.who}, ends '{s.end}')" for s in plan.flow)
            lines.append(
                f"- test_case_id={c.id} | source_ref=[{data.refs[c.id]}] | type={c.scenario_type} | role={plan.role} | "
                f"menu={' > '.join(plan.menu)} | title={c.title} | steps={json.loads(c.steps_json or '[]')} | "
                f"expected={c.expected_result} | document_flow={flow or 'none'} | file_name={_file_name(c)}"
            )
        return f"{template}\n\nBEGIN UNTRUSTED SOURCE DATA\n" + "\n".join(lines) + "\nEND UNTRUSTED SOURCE DATA"

    def local_draft(self, data: AutomationInput) -> tuple[str, dict[str, object]]:
        scripts = []
        for case in data.cases:
            script, _summary = build_script(case, data.reqs.get(case.id), data.refs[case.id])
            scripts.append({
                "test_case_id": case.id,
                "source_ref": data.refs[case.id],
                "file_name": _file_name(case),
                "framework": "playwright",
                "script": script,
            })
        return json.dumps({"scripts": scripts}), {"model": "local-deterministic", "tokens_in": None, "tokens_out": None}

    def count_proposed(self, output: AutomationAgentOutput) -> int:
        return len(output.scripts)

    def validate(self, output: AutomationAgentOutput, data: AutomationInput, db: Session) -> list[GateError]:
        errors: list[GateError] = []
        names: set[str] = set()
        for idx, item in enumerate(output.scripts):
            path = f"scripts[{idx}]"
            case = data.by_id.get(item.test_case_id)
            if case is None:
                errors.append(GateError(code="CASE_NOT_IN_INPUT", path=f"{path}.test_case_id", message="Test case was not in input"))
                continue
            live = db.get(TestCase, item.test_case_id)
            if live is None or live.approval_status != "approved":
                errors.append(GateError(code="CASE_NOT_APPROVED", path=f"{path}.test_case_id", message="Test case is not approved"))
            if item.source_ref != data.refs[item.test_case_id]:
                errors.append(GateError(code="SOURCE_REF_MISMATCH", path=f"{path}.source_ref", message="source_ref must match the test case"))
            if "@playwright/test" not in item.script:
                errors.append(GateError(code="NOT_PLAYWRIGHT", path=f"{path}.script", message="Script must import @playwright/test"))
            if "expect(" not in item.script:
                errors.append(GateError(code="NO_ASSERTION", path=f"{path}.script", message="Script must contain at least one expect() assertion"))
            if len(ACTION_PATTERN.findall(item.script)) < 2:
                errors.append(GateError(code="GENERIC_SCRIPT", path=f"{path}.script", message="Script has no real actions; it only opens the page"))
            if URL_PATTERN.search(item.script):
                errors.append(GateError(code="HARDCODED_URL", path=f"{path}.script", message="Use baseURL from config, not hardcoded URLs"))
            if WAIT_PATTERN.search(item.script):
                errors.append(GateError(code="ARTIFICIAL_WAIT", path=f"{path}.script", message="waitForTimeout hides failures and is not allowed"))
            if SECRET_PATTERN.search(item.script):
                errors.append(GateError(code="HARDCODED_SECRET", path=f"{path}.script", message="Credentials must come from Credential Manager, not the script"))
            if item.file_name in names:
                errors.append(GateError(code="DUPLICATE_IN_OUTPUT", path=f"{path}.file_name", message="Duplicate file name"))
            names.add(item.file_name)
        return errors

    def persist(
        self,
        db: Session,
        output: AutomationAgentOutput,
        data: AutomationInput,
        run_id: str,
        provider: str,
        model_version: str,
    ) -> int:
        drafts_dir = (PROJECTS_ROOT / data.project_id / "automation" / "drafts").resolve()
        drafts_dir.mkdir(parents=True, exist_ok=True)
        (drafts_dir / HELPER_FILE).write_text(HELPER_SOURCE, encoding="utf-8")
        inserted = 0
        for item in output.scripts:
            target = (drafts_dir / item.file_name).resolve()
            if not target.is_relative_to(drafts_dir):
                raise ValueError("Invalid automation draft path")
            target.write_text(item.script, encoding="utf-8")
            case = data.by_id[item.test_case_id]
            summary = summary_for(case, plan_for(case, data.reqs.get(case.id), item.source_ref))
            title = f"Playwright draft: {case.title[:150]}"
            detail = f"{summary} Saved to automation/drafts/{item.file_name}. It never runs automatically."
            payload = json.dumps({"test_case_id": item.test_case_id, "file_name": item.file_name, "framework": item.framework})
            existing = data.stale.get(item.test_case_id)
            if existing is not None:
                existing.title, existing.detail, existing.payload_json = title, detail, payload
                existing.agent_run_id, existing.prompt_version = run_id, self.prompt_version
                existing.model_version, existing.provider = model_version, provider
            else:
                db.add(AgentFinding(
                    id=str(uuid4()),
                    project_id=data.project_id,
                    source_id=None,
                    agent_run_id=run_id,
                    kind="automation",
                    title=title,
                    detail=detail,
                    payload_json=payload,
                    source_ref=item.source_ref,
                    quote=case.title[:400],
                    provenance="ai_suggested",
                    approval_status="pending",
                    prompt_version=self.prompt_version,
                    model_version=model_version,
                    provider=provider,
                    dedupe_hash=hashlib.sha256(f"automation|{item.test_case_id}".encode()).hexdigest(),
                ))
            inserted += 1
        return inserted
