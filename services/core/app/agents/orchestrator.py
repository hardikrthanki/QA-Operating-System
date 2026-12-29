from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ai_adapters import ALLOWED_AGENT_PROVIDERS, complete
from ..config import AGENT_MAX_UNIT_CHARS, AGENT_PROVIDER
from ..models import Requirement, SourceRegistry
from ..traceability import _paragraphs, extract_source_text
from .base import AdapterCall, run_agent
from .contracts import AgentContext, AgentRunResult
from .automation_agent import AutomationAgent
from .defect_agent import DefectAgent
from .live_qa_agent import LiveQAAgent
from .quality_agent import QualityReviewAgent
from .release_agent import ReleaseReadinessAgent
from .requirement_agent import RequirementAgent
from .review_agent import ReviewAgent
from .test_design_agent import TestDesignAgent


def split_document_units(
    rows: list[tuple[str, str]],
    max_chars: int = AGENT_MAX_UNIT_CHARS,
) -> list[tuple[str, list[tuple[str, str]]]]:
    """Split parsed document rows into bounded units by section, each <= max_chars."""
    units: list[tuple[str, list[tuple[str, str]]]] = []
    current_section = ""
    current_rows: list[tuple[str, str]] = []
    current_chars = 0

    for text, ref in rows:
        section = ref.split("·", 1)[1].strip() if "·" in ref else "Document"
        row_chars = len(text) + len(ref) + 6
        if current_rows and (section != current_section or current_chars + row_chars > max_chars):
            units.append((current_section, current_rows))
            current_rows = []
            current_chars = 0
        current_section = section
        current_rows.append((text, ref))
        current_chars += row_chars

    if current_rows:
        units.append((current_section, current_rows))
    return units


def run_requirement_agent(
    db: Session,
    project_id: str,
    source_id: str,
    provider: str | None = None,
    call: AdapterCall = complete,
) -> list[AgentRunResult]:
    chosen = (provider or AGENT_PROVIDER).strip().lower()
    if chosen not in ALLOWED_AGENT_PROVIDERS:
        raise ValueError(f"Agent provider '{chosen}' is not allowed (use: ollama or local)")
    source = db.scalars(
        select(SourceRegistry).where(
            SourceRegistry.id == source_id,
            SourceRegistry.project_id == project_id,
        )
    ).first()
    if source is None:
        raise LookupError("Source not found in this project")
    extracted = extract_source_text(source)
    rows = _paragraphs(extracted)
    units = split_document_units(rows)
    agent = RequirementAgent()
    results: list[AgentRunResult] = []
    for unit_ref, unit_rows in units:
        ctx = AgentContext(
            project_id=project_id,
            provider=chosen,
            source_id=source_id,
            unit_ref=unit_ref,
            unit_rows=unit_rows,
        )
        results.append(run_agent(agent, db, ctx, call=call))
    return results


def run_test_design_agent(
    db: Session,
    project_id: str,
    provider: str | None = None,
    rule_ids: list[str] | None = None,
    batch_size: int = 5,
    call: AdapterCall = complete,
) -> list[AgentRunResult]:
    chosen = (provider or AGENT_PROVIDER).strip().lower()
    if chosen not in ALLOWED_AGENT_PROVIDERS:
        raise ValueError(f"Agent provider '{chosen}' is not allowed (use: ollama or local)")
    query = select(Requirement.id).where(
        Requirement.project_id == project_id,
        Requirement.approval_status == "approved",
        Requirement.page_ref.is_not(None),
    )
    if rule_ids:
        query = query.where(Requirement.id.in_(rule_ids))
    approved_ids = list(db.scalars(query).all())
    if not approved_ids:
        return []
    agent = TestDesignAgent()
    results: list[AgentRunResult] = []
    for start in range(0, len(approved_ids), batch_size):
        batch = approved_ids[start : start + batch_size]
        ctx = AgentContext(
            project_id=project_id,
            provider=chosen,
            unit_ref=f"rules {start + 1}-{start + len(batch)}",
            rule_ids=batch,
        )
        results.append(run_agent(agent, db, ctx, call=call))
    return results


def run_quality_agent(
    db: Session,
    project_id: str,
    provider: str | None = None,
    call: AdapterCall = complete,
) -> AgentRunResult:
    chosen = (provider or AGENT_PROVIDER).strip().lower()
    if chosen not in ALLOWED_AGENT_PROVIDERS:
        raise ValueError(f"Agent provider '{chosen}' is not allowed (use: ollama or local)")
    ctx = AgentContext(project_id=project_id, provider=chosen, unit_ref="quality_review")
    return run_agent(QualityReviewAgent(), db, ctx, call=call)


def run_release_agent(
    db: Session,
    project_id: str,
    provider: str | None = None,
    call: AdapterCall = complete,
) -> AgentRunResult:
    chosen = (provider or AGENT_PROVIDER).strip().lower()
    if chosen not in ALLOWED_AGENT_PROVIDERS:
        raise ValueError(f"Agent provider '{chosen}' is not allowed (use: ollama or local)")
    ctx = AgentContext(project_id=project_id, provider=chosen, unit_ref="release_readiness")
    return run_agent(ReleaseReadinessAgent(), db, ctx, call=call)


def _chosen(provider: str | None) -> str:
    chosen = (provider or AGENT_PROVIDER).strip().lower()
    if chosen not in ALLOWED_AGENT_PROVIDERS:
        raise ValueError(f"Agent provider '{chosen}' is not allowed (use: ollama or local)")
    return chosen


def run_automation_agent(
    db: Session,
    project_id: str,
    provider: str | None = None,
    case_ids: list[str] | None = None,
    call: AdapterCall = complete,
) -> list[AgentRunResult]:
    ctx = AgentContext(project_id=project_id, provider=_chosen(provider), unit_ref="automation_drafts", rule_ids=case_ids or [])
    agent = AutomationAgent()
    if not agent.build_input(db, ctx).cases:
        return []
    return [run_agent(agent, db, ctx, call=call)]


def run_defect_agent(
    db: Session,
    project_id: str,
    provider: str | None = None,
    call: AdapterCall = complete,
) -> list[AgentRunResult]:
    ctx = AgentContext(project_id=project_id, provider=_chosen(provider), unit_ref="defect_drafts")
    agent = DefectAgent()
    if not agent.build_input(db, ctx).executions:
        return []
    return [run_agent(agent, db, ctx, call=call)]


def run_live_qa_agent(
    db: Session,
    project_id: str,
    provider: str | None = None,
    case_ids: list[str] | None = None,
    call: AdapterCall = complete,
) -> list[AgentRunResult]:
    ctx = AgentContext(project_id=project_id, provider=_chosen(provider), unit_ref="live_qa_plans", rule_ids=case_ids or [])
    agent = LiveQAAgent()
    if not agent.build_input(db, ctx).cases:
        return []
    return [run_agent(agent, db, ctx, call=call)]


def run_review_agent(
    db: Session,
    project_id: str,
    provider: str | None = None,
    call: AdapterCall = complete,
) -> AgentRunResult:
    ctx = AgentContext(project_id=project_id, provider=_chosen(provider), unit_ref="independent_review")
    return run_agent(ReviewAgent(), db, ctx, call=call)


AGENT_REGISTRY: list[dict[str, str]] = [
    {"key": "requirement", "name": "Requirement Analyst", "agent_name": RequirementAgent.name, "step": "Document", "status": "ready",
     "does": "Reads the document and proposes rules, actors, dependencies, gaps and questions, each with a quote."},
    {"key": "test-design", "name": "Test Designer", "agent_name": TestDesignAgent.name, "step": "Scenarios", "status": "ready",
     "does": "Turns approved requirements into positive, negative, boundary and role test cases."},
    {"key": "automation", "name": "Automation Engineer", "agent_name": AutomationAgent.name, "step": "Run tests", "status": "ready",
     "does": "Drafts Playwright scripts for approved test cases. Never runs them."},
    {"key": "live-qa", "name": "Live QA Tester", "agent_name": LiveQAAgent.name, "step": "Run tests", "status": "ready",
     "does": "Drafts module-wise live browser check plans (with QA-TEST prefix) for approved test cases and runs them against allowlisted QA environments."},
    {"key": "explorer", "name": "Exploratory Tester", "agent_name": "explorer_agent", "step": "Run tests", "status": "ready",
     "does": "Explores the app on its own without test cases: signs in, opens every menu and screen, and checks errors, label typos, search and empty forms. Read-only; problems are tagged [EXPLORE]."},
    {"key": "defect", "name": "Defect Manager", "agent_name": DefectAgent.name, "step": "Run tests", "status": "ready",
     "does": "Drafts a defect report for every failed or blocked run, quoting the run log."},
    {"key": "quality", "name": "Coverage Validator", "agent_name": QualityReviewAgent.name, "step": "Validate", "status": "ready",
     "does": "Checks every approved requirement has test cases, including a negative case."},
    {"key": "review", "name": "Reviewer", "agent_name": ReviewAgent.name, "step": "Validate", "status": "ready",
     "does": "Independently checks all analysis: broken links, stale AI items, duplicates, open decisions, rejected runs."},
    {"key": "release", "name": "Release Manager", "agent_name": ReleaseReadinessAgent.name, "step": "Release", "status": "ready",
     "does": "Proposes GO, CONDITIONAL or NO-GO from coverage, runs and open issues."},
    {"key": "change-impact", "name": "Change Impact", "agent_name": "change_impact_agent", "step": "Document", "status": "planned",
     "does": "When a new document version arrives, lists the requirements, test cases and scripts affected."},
    {"key": "role-matrix", "name": "Role & Permission Matrix", "agent_name": "role_matrix_agent", "step": "Scenarios", "status": "planned",
     "does": "Builds a role-by-action grid from approved requirements and flags missing role tests."},
    {"key": "test-data", "name": "Test Data", "agent_name": "test_data_agent", "step": "Scenarios", "status": "planned",
     "does": "Proposes boundary and valid/invalid datasets (such as GPS, GST, credit limits) for approved test cases."},
    {"key": "regression", "name": "Regression Selection", "agent_name": "regression_agent", "step": "Run tests", "status": "planned",
     "does": "After a change, picks the smallest set of approved test cases to rerun."},
    {"key": "triage", "name": "Execution Triage", "agent_name": "triage_agent", "step": "Run tests", "status": "planned",
     "does": "Groups failed runs by cause and flags flaky tests so duplicates are not filed as separate defects."},
    {"key": "clarification", "name": "Clarification Tracker", "agent_name": "clarification_agent", "step": "Document", "status": "planned",
     "does": "Turns approved questions into a client/BA checklist and tracks answers back into requirements."},
    {"key": "test-quality", "name": "Test Quality Checker", "agent_name": "test_quality_agent", "step": "Scenarios", "status": "planned",
     "does": "Scores each test case for vague expected results, missing test data, near-duplicates and missing negative or security cases."},
    {"key": "security-cases", "name": "Security Test Designer", "agent_name": "security_test_agent", "step": "Scenarios", "status": "planned",
     "does": "Generates OWASP-style security cases from requirements, such as access bypass, input injection and refund abuse."},
    {"key": "api-test", "name": "API Test Engineer", "agent_name": "api_test_agent", "step": "Run tests", "status": "planned",
     "does": "Turns approved cases into API checks (method, endpoint, payload, expected status). Credentials come from Credential Manager."},
    {"key": "db-check", "name": "Database Check", "agent_name": "db_check_agent", "step": "Run tests", "status": "planned",
     "does": "Writes read-only SQL assertions per test case, for example that a refund row ends in REFUNDED."},
    {"key": "appium", "name": "Mobile Automation (Appium)", "agent_name": "appium_agent", "step": "Run tests", "status": "planned",
     "does": "Drafts Appium mobile checks for device or emulator profiles. Needs Appium and Android SDK installed locally."},
    {"key": "prescan", "name": "Pre-Scan Checker", "agent_name": "prescan_agent", "step": "Validate", "status": "planned",
     "does": "Runs free local scanners (Semgrep, Bandit, pip-audit, Gitleaks) before the official code scan."},
    {"key": "scan-triage", "name": "Code Scan Triage", "agent_name": "scan_triage_agent", "step": "Validate", "status": "planned",
     "does": "Imports code scan reports (SARIF/JSON), merges duplicates, maps findings to requirements and tracks fixes."},
    {"key": "ui-design", "name": "UI/UX Design Reviewer", "agent_name": "ui_design_agent", "step": "Validate", "status": "planned",
     "does": "Checks each screen against the product vision and the reference design: labels, actions, colours and clutter."},
]
