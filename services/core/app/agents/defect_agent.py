from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AgentFinding, Environment, Execution, TestCase
from .base import BaseAgent
from .contracts import AgentContext, DefectAgentOutput, GateError


REF_PATTERN = re.compile(r"^(Paragraph|Row|Line) \d+( · .+)?$")
SECRET_PATTERN = re.compile(r"(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S+|\bsk-[A-Za-z0-9]{16,}\b", re.I)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


def _defect_hash(execution_id: str) -> str:
    return hashlib.sha256(f"defect|{execution_id}".encode()).hexdigest()


def _severity(case: TestCase, status: str) -> str:
    try:
        priority = str(json.loads(case.details_json or "{}").get("priority") or "")
    except json.JSONDecodeError:
        priority = ""
    if priority == "P1" or case.eligibility == "AUTO":
        return "critical"
    if status == "FAIL":
        return "major"
    return "minor"


def _source_ref(case: TestCase, execution: Execution) -> str:
    ref = case.source_ref
    if not ref:
        try:
            ref = str((json.loads(case.details_json or "{}").get("trace") or {}).get("page_ref") or "")
        except json.JSONDecodeError:
            ref = ""
    return ref if REF_PATTERN.match(ref) else f"Line 1 · Execution {execution.id[:8]}"


def _evidence_text(execution: Execution) -> str:
    text = (execution.logs or "").strip()
    return text if len(text) >= 8 else f"Execution {execution.id[:8]} finished with status {execution.status}."


@dataclass
class DefectInput:
    project_id: str
    executions: list[Execution]
    by_id: dict[str, Execution]
    cases: dict[str, TestCase]
    env_names: dict[str, str]


class DefectAgent(BaseAgent[DefectInput, DefectAgentOutput]):
    name = "defect_agent"
    prompt_file = "defect_agent_v1.txt"
    prompt_version = "defect_agent_v1"
    output_model = DefectAgentOutput

    def build_input(self, db: Session, ctx: AgentContext) -> DefectInput:
        reported = set(
            db.scalars(
                select(AgentFinding.dedupe_hash).where(
                    AgentFinding.project_id == ctx.project_id, AgentFinding.kind == "defect"
                )
            ).all()
        )
        rows = db.scalars(
            select(Execution)
            .where(Execution.project_id == ctx.project_id, Execution.status.in_(["FAIL", "BLOCKED"]))
            .order_by(Execution.executed_at.desc())
        ).all()
        executions = [e for e in rows if _defect_hash(e.id) not in reported][:20]
        cases = {e.test_case_id: db.get(TestCase, e.test_case_id) for e in executions}
        executions = [e for e in executions if cases.get(e.test_case_id) is not None]
        env_names = {}
        for e in executions:
            env = db.get(Environment, e.environment_id)
            env_names[e.environment_id] = env.name if env else "Unknown"
        return DefectInput(
            project_id=ctx.project_id,
            executions=executions,
            by_id={e.id: e for e in executions},
            cases={k: v for k, v in cases.items() if v is not None},
            env_names=env_names,
        )

    def render_prompt(self, data: DefectInput) -> str:
        template = self.load_prompt_template()
        lines = []
        for e in data.executions:
            case = data.cases[e.test_case_id]
            lines.append(
                f"- execution_id={e.id} | test_case_id={case.id} | status={e.status} | env={data.env_names[e.environment_id]} | "
                f"source_ref=[{_source_ref(case, e)}] | title={case.title} | steps={json.loads(case.steps_json or '[]')} | "
                f"expected={case.expected_result} | log={_evidence_text(e)[:800]}"
            )
        return f"{template}\n\nBEGIN UNTRUSTED SOURCE DATA\n" + "\n".join(lines) + "\nEND UNTRUSTED SOURCE DATA"

    def local_draft(self, data: DefectInput) -> tuple[str, dict[str, object]]:
        defects: list[dict[str, object]] = []
        for e in data.executions:
            case = data.cases[e.test_case_id]
            evidence = _evidence_text(e)
            steps = [str(step)[:300] for step in json.loads(case.steps_json or "[]") if len(str(step).strip()) >= 3]
            steps = steps or ["Run the test case as written."]
            expected = case.expected_result if len((case.expected_result or "").strip()) >= 5 else "Behaviour matches the approved test case."
            defects.append(
                {
                    "execution_id": e.id,
                    "test_case_id": case.id,
                    "title": f"{e.status}: {case.title[:170]}",
                    "steps_to_reproduce": steps[:20],
                    "expected_result": expected[:1000],
                    "actual_result": evidence[:1000],
                    "severity": _severity(case, e.status),
                    "environment": data.env_names[e.environment_id][:64],
                    "source_ref": _source_ref(case, e),
                    "quote": evidence[:380],
                }
            )
        return json.dumps({"defects": defects}), {"model": "local-deterministic", "tokens_in": None, "tokens_out": None}

    def count_proposed(self, output: DefectAgentOutput) -> int:
        return len(output.defects)

    def validate(self, output: DefectAgentOutput, data: DefectInput, db: Session) -> list[GateError]:
        errors: list[GateError] = []
        seen: set[str] = set()
        for idx, item in enumerate(output.defects):
            path = f"defects[{idx}]"
            execution = data.by_id.get(item.execution_id)
            if execution is None:
                errors.append(GateError(code="EXECUTION_NOT_IN_INPUT", path=f"{path}.execution_id", message="Execution was not in input"))
                continue
            if item.test_case_id != execution.test_case_id:
                errors.append(GateError(code="CASE_MISMATCH", path=f"{path}.test_case_id", message="test_case_id does not match the execution"))
            case = data.cases[execution.test_case_id]
            if item.source_ref != _source_ref(case, execution):
                errors.append(GateError(code="SOURCE_REF_MISMATCH", path=f"{path}.source_ref", message="source_ref must match the test case"))
            if _norm(item.quote) not in _norm(_evidence_text(execution)):
                errors.append(GateError(code="QUOTE_NOT_IN_LOG", path=f"{path}.quote", message="Quote must come from the execution log"))
            if item.severity != _severity(case, execution.status):
                errors.append(GateError(code="SEVERITY_OVERRIDE", path=f"{path}.severity", message="Severity is set by deterministic rules"))
            if any(SECRET_PATTERN.search(value) for value in (item.actual_result, item.quote, *item.steps_to_reproduce)):
                errors.append(GateError(code="SECRET_IN_DEFECT", path=path, message="Defect text contains a secret-like value"))
            if item.execution_id in seen:
                errors.append(GateError(code="DUPLICATE_IN_OUTPUT", path=path, message="One defect per execution"))
            seen.add(item.execution_id)
        return errors

    def persist(
        self,
        db: Session,
        output: DefectAgentOutput,
        data: DefectInput,
        run_id: str,
        provider: str,
        model_version: str,
    ) -> int:
        for item in output.defects:
            detail = (
                "Steps to reproduce:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(item.steps_to_reproduce, 1))
                + f"\nExpected: {item.expected_result}\nActual: {item.actual_result}\nEnvironment: {item.environment}"
            )
            db.add(
                AgentFinding(
                    id=str(uuid4()),
                    project_id=data.project_id,
                    source_id=None,
                    agent_run_id=run_id,
                    kind="defect",
                    title=item.title,
                    detail=detail,
                    payload_json=json.dumps({
                        "execution_id": item.execution_id,
                        "test_case_id": item.test_case_id,
                        "severity": item.severity,
                        "environment": item.environment,
                    }),
                    source_ref=item.source_ref,
                    quote=item.quote,
                    provenance="ai_suggested",
                    approval_status="pending",
                    prompt_version=self.prompt_version,
                    model_version=model_version,
                    provider=provider,
                    dedupe_hash=_defect_hash(item.execution_id),
                )
            )
        return len(output.defects)
