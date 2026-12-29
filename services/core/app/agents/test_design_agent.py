from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Requirement, TestCase
from ..traceability import GENERIC_STEPS
from .base import BaseAgent
from .contracts import AgentContext, GateError, TestDesignAgentOutput


URL_PATTERN = re.compile(r"https?://\S+", re.I)
NUMERIC_LIMIT = re.compile(r"\b\d+(?:\.\d+)?\b")
P1_HINTS = re.compile(r"\b(payment|billing|invoice|refund|credit|auth|login|permission|role|security|delete)\b", re.I)


def _case_fingerprint(scenario_type: str, title: str, steps: list[str]) -> str:
    raw = scenario_type.casefold() + "|" + title.strip().casefold() + "|" + "|".join(s.strip().casefold() for s in steps)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _priority_for_rule(rule_text: str) -> str:
    if P1_HINTS.search(rule_text):
        return "P1"
    if re.search(r"\b(must|shall|cannot|required|mandatory)\b", rule_text, re.I):
        return "P2"
    return "P3"


@dataclass
class ApprovedRule:
    id: str
    rule_text: str
    source_ref: str
    actors: list[str]


@dataclass
class TestDesignInput:
    project_id: str
    rules: list[ApprovedRule]
    by_id: dict[str, ApprovedRule]


class TestDesignAgent(BaseAgent[TestDesignInput, TestDesignAgentOutput]):
    name = "test_design_agent"
    prompt_file = "test_design_agent_v1.txt"
    prompt_version = "test_design_agent_v1"
    output_model = TestDesignAgentOutput

    def build_input(self, db: Session, ctx: AgentContext) -> TestDesignInput:
        query = select(Requirement).where(
            Requirement.project_id == ctx.project_id,
            Requirement.approval_status == "approved",
        )
        if ctx.rule_ids:
            query = query.where(Requirement.id.in_(ctx.rule_ids))
        rows = db.scalars(query).all()
        rules: list[ApprovedRule] = []
        for row in rows:
            if not row.page_ref:
                continue
            try:
                actors = [str(a) for a in json.loads(row.actors_json or "[]") if str(a).strip()]
            except json.JSONDecodeError:
                actors = []
            rules.append(
                ApprovedRule(
                    id=row.id,
                    rule_text=row.rule_text,
                    source_ref=row.page_ref,
                    actors=actors,
                )
            )
        return TestDesignInput(
            project_id=ctx.project_id,
            rules=rules,
            by_id={r.id: r for r in rules},
        )

    def render_prompt(self, data: TestDesignInput) -> str:
        template = self.load_prompt_template()
        body = "\n".join(
            f"- rule_id={r.id} | source_ref=[{r.source_ref}] | actors={r.actors} | rule={r.rule_text}"
            for r in data.rules
        )
        return f"{template}\n\nBEGIN UNTRUSTED SOURCE DATA\n{body}\nEND UNTRUSTED SOURCE DATA"

    def local_draft(self, data: TestDesignInput) -> tuple[str, dict[str, object]]:
        """Zero-cost deterministic test case drafter for local runs without an LLM."""
        cases: list[dict[str, object]] = []
        for rule in data.rules:
            priority = _priority_for_rule(rule.rule_text)
            short = rule.rule_text[:90].rstrip(".")
            cases.append(
                {
                    "rule_id": rule.id,
                    "source_ref": rule.source_ref,
                    "title": f"Positive: {short}",
                    "type": "positive",
                    "priority": priority,
                    "classification": "MANUAL",
                    "role": None,
                    "preconditions": [f"Approved rule from {rule.source_ref} is active in the test environment."],
                    "test_data": ["Valid input meeting all conditions of the rule."],
                    "steps": [
                        f"Prepare valid data for: {short}.",
                        "Execute the action described in the rule.",
                        "Verify the resulting state and stored record.",
                    ],
                    "expected_result": f"Action succeeds and satisfies: {short}.",
                }
            )
            cases.append(
                {
                    "rule_id": rule.id,
                    "source_ref": rule.source_ref,
                    "title": f"Negative: violate {short}",
                    "type": "negative",
                    "priority": priority,
                    "classification": "MANUAL",
                    "role": None,
                    "preconditions": [f"Approved rule from {rule.source_ref} is active in the test environment."],
                    "test_data": ["Invalid or missing input that breaks the rule condition."],
                    "steps": [
                        f"Prepare invalid input that violates: {short}.",
                        "Attempt to submit or perform the action.",
                        "Verify the system blocks the action and keeps state unchanged.",
                    ],
                    "expected_result": "System rejects the invalid action with a clear error message and no partial save.",
                }
            )
            match = NUMERIC_LIMIT.search(rule.rule_text)
            if match:
                limit_val = match.group(0)
                cases.append(
                    {
                        "rule_id": rule.id,
                        "source_ref": rule.source_ref,
                        "title": f"Boundary at {limit_val}: {short}",
                        "type": "boundary",
                        "priority": priority,
                        "classification": "MANUAL",
                        "role": None,
                        "preconditions": [f"Rule limit ({limit_val}) is configured in the test environment."],
                        "test_data": [f"Boundary values around {limit_val} (just below, at {limit_val}, just above)."],
                        "steps": [
                            f"Test with value just below {limit_val}.",
                            f"Test with value exactly at {limit_val}.",
                            f"Test with value just above {limit_val}.",
                        ],
                        "expected_result": f"Values within the {limit_val} limit pass; values outside are blocked.",
                    }
                )
            if rule.actors:
                actor = rule.actors[0]
                cases.append(
                    {
                        "rule_id": rule.id,
                        "source_ref": rule.source_ref,
                        "title": f"Role check ({actor}): {short}",
                        "type": "role_based",
                        "priority": priority,
                        "classification": "MANUAL",
                        "role": actor,
                        "preconditions": [f"Test account with role '{actor}' and a second unauthorized account exist."],
                        "test_data": [f"Authorized role: {actor}"],
                        "steps": [
                            f"Sign in as '{actor}' and perform the action.",
                            "Confirm the action is permitted.",
                            "Sign in as an unauthorized role and attempt the same action.",
                        ],
                        "expected_result": f"'{actor}' succeeds; the unauthorized role is blocked.",
                    }
                )
        return json.dumps({"test_cases": cases[:60]}), {"model": "local-deterministic", "tokens_in": None, "tokens_out": None}

    def count_proposed(self, output: TestDesignAgentOutput) -> int:
        return len(output.test_cases)

    def drop_existing(self, output: TestDesignAgentOutput, data: TestDesignInput, db: Session) -> TestDesignAgentOutput:
        existing = set(db.scalars(select(TestCase.dedupe_hash).where(TestCase.project_id == data.project_id)).all())
        kept = [c for c in output.test_cases if _case_fingerprint(c.type, c.title, c.steps) not in existing]
        return output.model_copy(update={"test_cases": kept})

    def validate(
        self,
        output: TestDesignAgentOutput,
        data: TestDesignInput,
        db: Session,
    ) -> list[GateError]:
        errors: list[GateError] = []
        seen_hashes: set[str] = set()
        per_rule_counts: Counter[str] = Counter()

        for idx, case in enumerate(output.test_cases):
            path = f"test_cases[{idx}]"
            rule = data.by_id.get(case.rule_id)
            if rule is None:
                errors.append(
                    GateError(code="RULE_NOT_IN_INPUT", path=f"{path}.rule_id", message="rule_id was not in input")
                )
                continue

            # Recheck live approval status in SQLite before any insert
            live_rule = db.get(Requirement, case.rule_id)
            if live_rule is None or live_rule.approval_status != "approved":
                errors.append(
                    GateError(code="RULE_NOT_APPROVED", path=f"{path}.rule_id", message="Linked rule is not approved")
                )

            if case.source_ref != rule.source_ref:
                errors.append(
                    GateError(
                        code="SOURCE_REF_MISMATCH",
                        path=f"{path}.source_ref",
                        message=f"source_ref must match rule source_ref '{rule.source_ref}'",
                    )
                )

            if case.type == "role_based":
                allowed_roles = {a.casefold() for a in rule.actors}
                if not case.role or case.role.casefold() not in allowed_roles:
                    errors.append(
                        GateError(
                            code="ROLE_NOT_IN_RULE",
                            path=f"{path}.role",
                            message=f"Role '{case.role}' is not among the rule's actors",
                        )
                    )

            if case.type == "boundary":
                if not NUMERIC_LIMIT.search(rule.rule_text):
                    errors.append(
                        GateError(
                            code="BOUNDARY_WITHOUT_LIMIT",
                            path=path,
                            message="Boundary case generated for a rule with no numeric limit",
                        )
                    )

            if all(any(marker in step.strip().casefold() for marker in GENERIC_STEPS) for step in case.steps):
                errors.append(
                    GateError(code="GENERIC_STEPS", path=f"{path}.steps", message="All steps are generic placeholders")
                )

            if case.expected_result.strip().casefold() == case.title.strip().casefold():
                errors.append(
                    GateError(
                        code="EXPECTED_EQUALS_TITLE",
                        path=f"{path}.expected_result",
                        message="expected_result must not just repeat the title",
                    )
                )

            if any(URL_PATTERN.search(s) for s in (*case.steps, *case.test_data)):
                errors.append(
                    GateError(
                        code="HARDCODED_URL",
                        path=path,
                        message="Steps and test_data must not contain hardcoded URLs",
                    )
                )

            digest = _case_fingerprint(case.type, case.title, case.steps)
            if digest in seen_hashes:
                errors.append(GateError(code="DUPLICATE_IN_OUTPUT", path=path, message="Duplicate test case in output"))
            seen_hashes.add(digest)

            per_rule_counts[case.rule_id] += 1
            if per_rule_counts[case.rule_id] > 8:
                errors.append(
                    GateError(code="TOO_MANY_PER_RULE", path=path, message="More than 8 test cases for one rule")
                )

        return errors

    def persist(
        self,
        db: Session,
        output: TestDesignAgentOutput,
        data: TestDesignInput,
        run_id: str,
        provider: str,
        model_version: str,
    ) -> int:
        inserted = 0
        for case in output.test_cases:
            rule = data.by_id[case.rule_id]
            # Deterministic priority override; AUTO is label-only and never auto-runs.
            priority = _priority_for_rule(rule.rule_text)
            digest = _case_fingerprint(case.type, case.title, case.steps)
            details = {
                "priority": priority,
                "role": case.role,
                "preconditions": case.preconditions,
                "test_data": case.test_data,
                "steps": [
                    {"number": i + 1, "action": step, "expected": case.expected_result}
                    for i, step in enumerate(case.steps)
                ],
                "trace": {
                    "requirement_id": rule.id,
                    "requirement_text": rule.rule_text,
                    "page_ref": case.source_ref,
                },
            }
            db.add(
                TestCase(
                    id=str(uuid4()),
                    project_id=data.project_id,
                    requirement_id=rule.id,
                    title=case.title,
                    scenario_type=case.type,
                    steps_json=json.dumps(case.steps),
                    expected_result=case.expected_result,
                    eligibility=case.classification,
                    status="Generated",
                    approval_status="pending",
                    dedupe_hash=digest,
                    details_json=json.dumps(details),
                    source_ref=case.source_ref,
                    prompt_version=self.prompt_version,
                    model_version=model_version,
                    provider=provider,
                    agent_run_id=run_id,
                )
            )
            inserted += 1
        return inserted
