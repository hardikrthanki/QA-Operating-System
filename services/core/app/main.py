from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from uuid import uuid4

import keyring
import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from . import models  # noqa: F401 - register mapped tables
from .schema import migrate_database
from .ai_adapters import TEMPLATE_VERSION, complete as complete_local, invoke_with_meta
from .audit import record_event
from .config import DATABASE_URL, PROJECTS_ROOT, RUNTIME_ROOT, ensure_runtime_directories
from .db import Base, SessionFactory, engine, get_db
from .models import (
    AuditEvent, Environment, EvidenceItem, Execution, Project, ProjectSetting,
    BusinessRule, Requirement, SourceRegistry, TestCase,
)
from .paths import merge_directory_without_overwrite, safe_filename, sha256_bytes, write_immutable
from .schemas import (
    AIInvokeIn, AIInvokeOut, ApprovalUpdate, AuditEventOut, BulkDecisionIn, CredentialInput,
    CredentialStatusOut, EnvironmentCreate, EnvironmentUpdate, ExecutionOut,
    GenerateTestsOut, HealthOut, ManualRunRequest, ProjectCreate, ProjectOut, ProjectReconnect,
    ProjectUpdate, PromoteFindingIn, ReconnectOut, RequirementApproval, RequirementOut,
    SourceAnalysis, SourceOut, TestCaseApproval, TestCaseOut, TestRunRequest, LiveRunRequest,
    AnalysisStatusUpdate, ImpactResolveIn, ProjectResetIn, QualitySampleIn, QualityVerdictIn,
    AgentFindingDecisionIn, RequirementAgentRunIn, TestDesignAgentRunIn, ExploreRunIn, ExploreConfigIn,
    BackupRestoreIn,
)
from .backup import BackupError, backup_path, create_backup, list_backups, restore_backup, verify_backup
from .automation_runner import approved_script, run_automation_script
from .live_runner import LivePlanError, parse_plan, plan_from_details, run_live_plan
from .scenario_plan import (
    ScenarioPlan, ScenarioPlanError, draft_prompt, parse_model_json, parse_text_flow, plan_from_model_output, plan_to_text,
)
from .usability import review_usability
from .flow_context import apply_repair, case_sentences, compare_runs, ground_task, repair_proposals, screen_catalog, starter_flows
from .browser_session import capture_session, delete_session, session_info, session_path
from .recorder import record_flow
from .project_profile import PROFILE_SETTING, ProfileError, TestProfile, parse_profile
from .explorer import ExploreConfig, run_exploration
from .run_control import AlreadyRunning, RunRegistry
from .screen_planner import parse_module_links
from . import findings_inbox, module_report, reports, uat_results
from .classify import classify_requirement, requirement_priority, requirement_section
from .pipeline import prune_inapplicable_cases, qa_status, reject_duplicate_requirements, rewrite_test_cases, run_qa
from .quality import draw_sample, project_quality, record_verdict
from .versions import import_new_version, load_diff, previous_source, resolve_item
from .services import (
    PRODUCTION_NAMES, applicable_scenario_types, create_project, create_test_cases, extract_actors,
    git_identity, project_dict, repair_requirement_actors, requirement_candidates, update_project,
)
from .agents import (
    AGENT_REGISTRY,
    run_automation_agent,
    run_live_qa_agent,
    run_defect_agent,
    run_quality_agent,
    run_release_agent,
    run_requirement_agent,
    run_review_agent,
    run_test_design_agent,
)
from .analysis_insights import _quote, explain_rule
from .traceability import (
    ANALYSIS_VERSION, build_source_analysis, case_details, enrich_case, enrich_project_cases, ensure_analysis, load_analysis, save_analysis,
    scenario_case_id, export_workbook, extract_docx_text, extract_excel_text, extract_source_text, repair_requirement_refs,
    sync_business_rules, validate_project,
)

logging.basicConfig(level=os.environ.get("QA_OS_LOG_LEVEL", "INFO"))
logger = logging.getLogger("qa_os")
APP_VERSION = "0.2.0"
SCHEMA_PROBLEMS: list[str] = []
@asynccontextmanager
async def lifespan(_application: FastAPI):
    ensure_runtime_directories()
    SCHEMA_PROBLEMS[:] = migrate_database(engine)
    for problem in SCHEMA_PROBLEMS:
        logger.error("Database schema problem: %s", problem)
    stop_scheduler = threading.Event()
    if os.environ.get("QA_OS_FLOW_SCHEDULER", "1") != "0":
        threading.Thread(target=_flow_scheduler_loop, args=(stop_scheduler,), name="flow-scheduler", daemon=True).start()
    yield
    stop_scheduler.set()


app = FastAPI(title="PIOS Core API", version=APP_VERSION, lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=800)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:5174", "http://localhost:5174"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Content-Type"],
)


def get_project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def get_requirement(db: Session, project_id: str, requirement_id: str) -> Requirement:
    item = db.scalar(select(Requirement).where(Requirement.id == requirement_id, Requirement.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Requirement not found")
    return item


def requirement_out(item: Requirement) -> dict:
    decision, reason = classify_requirement(item.rule_text, item.page_ref)
    return {
        "id": item.id, "project_id": item.project_id, "source_id": item.source_id,
        "page_ref": item.page_ref, "rule_text": item.rule_text,
        "actors": json.loads(item.actors_json or "[]"), "category": item.category,
        "provenance": item.provenance, "confidence": item.confidence,
        "approval_status": item.approval_status, "created_at": item.created_at,
        "priority": requirement_priority(item.rule_text), "section": requirement_section(item.page_ref),
        "applicable_types": applicable_scenario_types(item.rule_text, item.page_ref),
        "review_kind": decision,
        "review_reason": reason if item.approval_status == "pending" else None,
    }


def testcase_out(item: TestCase, last_execution: Execution | None = None) -> dict:
    return {
        "id": item.id, "project_id": item.project_id, "requirement_id": item.requirement_id,
        "title": item.title, "scenario_type": item.scenario_type,
        "steps": json.loads(item.steps_json or "[]"), "expected_result": item.expected_result,
        "eligibility": item.eligibility, "script_path": item.script_path,
        "status": item.status, "approval_status": item.approval_status,
        "created_at": item.created_at, "details": case_details(item),
        "display_id": scenario_case_id(item, page_ref=(case_details(item).get("trace") or {}).get("page_ref"), requirement_text=(case_details(item).get("trace") or {}).get("requirement_text") or item.title),
        "priority": requirement_priority((case_details(item).get("trace") or {}).get("requirement_text") or item.title),
        "section": requirement_section((case_details(item).get("trace") or {}).get("page_ref")),
        "rule_id": item.rule_id,
        "last_execution_status": last_execution.status if last_execution else None,
        "last_executed_at": last_execution.executed_at if last_execution else None,
    }


def testcase_compact(item: TestCase, requirement: Requirement | None = None, last_execution: Execution | None = None) -> dict:
    page_ref = requirement.page_ref if requirement else None
    requirement_text = requirement.rule_text if requirement else item.title
    try:
        parsed_steps = json.loads(item.steps_json or "[]")
        step_count = len(parsed_steps) if isinstance(parsed_steps, list) else 0
    except json.JSONDecodeError:
        step_count = 0
    return {
        "id": item.id, "project_id": item.project_id, "requirement_id": item.requirement_id,
        "title": item.title, "scenario_type": item.scenario_type,
        "steps": [], "expected_result": item.expected_result,
        "eligibility": item.eligibility, "script_path": item.script_path,
        "status": item.status, "approval_status": item.approval_status,
        "created_at": item.created_at,
        "details": {"trace": {"page_ref": page_ref, "requirement_text": requirement_text[:180]}},
        "display_id": scenario_case_id(item, page_ref=page_ref, requirement_text=requirement_text),
        "priority": requirement_priority(requirement_text),
        "section": requirement_section(page_ref),
        "step_count": step_count,
        "rule_id": item.rule_id,
        "last_execution_status": last_execution.status if last_execution else None,
        "last_executed_at": last_execution.executed_at if last_execution else None,
    }


def source_out(db: Session, source: SourceRegistry, candidate_count: int | None = None) -> dict:
    sources = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == source.project_id).order_by(SourceRegistry.imported_at.asc(), SourceRegistry.id.asc())).all()
    version = next((index for index, item in enumerate(sources, 1) if item.id == source.id), 1)
    return {
        "id": source.id, "project_id": source.project_id, "file_name": source.file_name,
        "file_hash": source.file_hash, "page_count": source.page_count, "imported_at": source.imported_at,
        "candidate_count": candidate_count if candidate_count is not None else db.query(Requirement).filter_by(source_id=source.id).count(),
        "version": version,
    }


def audit_out(item: AuditEvent) -> dict:
    return {
        "id": item.id, "project_id": item.project_id, "actor": item.actor,
        "action": item.action, "entity_type": item.entity_type,
        "entity_id": item.entity_id, "details": json.loads(item.details_json or "{}"),
        "created_at": item.created_at,
    }


@app.exception_handler(ValueError)
async def value_error_handler(_request, error: ValueError):
    return __import__("fastapi").responses.JSONResponse(status_code=422, content={"detail": str(error)})


@app.get("/health", response_model=HealthOut)
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as error:
        logger.error("Health database check failed: %s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Database unavailable") from error
    if SCHEMA_PROBLEMS:
        raise HTTPException(status_code=503, detail="Database needs attention: " + " ".join(SCHEMA_PROBLEMS))
    return {"status": "ok", "database": "ok", "runtime_root": str(RUNTIME_ROOT), "version": APP_VERSION}


BACKUP_DIR = RUNTIME_ROOT / "backups"
_BACKUP_LOCK = threading.Lock()


def _database_file() -> Path:
    if engine.dialect.name != "sqlite" or not engine.url.database:
        raise HTTPException(status_code=501, detail="Backups are available for the local SQLite database only")
    return Path(engine.url.database).resolve()


@app.get("/backups")
def api_list_backups():
    """Full backups (database, project files and evidence) kept in runtime_data/backups."""
    return {"backup_dir": str(BACKUP_DIR), "backups": list_backups(BACKUP_DIR)}


@app.post("/backups", status_code=201)
def api_create_backup():
    """Creates a backup, then verifies it straight away so a damaged backup is never reported as good."""
    database = _database_file()
    if not _BACKUP_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A backup or restore is already in progress")
    try:
        info = create_backup(database, PROJECTS_ROOT, BACKUP_DIR, APP_VERSION)
        info["verification"] = verify_backup(BACKUP_DIR / info["name"])
    finally:
        _BACKUP_LOCK.release()
    return info


@app.post("/backups/{name}/verify")
def api_verify_backup(name: str):
    try:
        return verify_backup(backup_path(BACKUP_DIR, name))
    except BackupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/backups/{name}/restore")
def api_restore_backup(name: str, payload: BackupRestoreIn):
    """Replaces the PIOS database and project files with a backup. Separate from project reset."""
    if payload.confirm.strip() != "RESTORE":
        raise HTTPException(status_code=422, detail="Type RESTORE to confirm. Restoring replaces all PIOS data with the backup.")
    database = _database_file()
    try:
        source = backup_path(BACKUP_DIR, name)
    except BackupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if RUNS.any_running():
        raise HTTPException(status_code=409, detail="An exploration or Live QA run is in progress. Stop it before restoring.")
    if not _BACKUP_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A backup or restore is already in progress")
    try:
        check = verify_backup(source)
        if not check["ok"]:
            raise HTTPException(status_code=422, detail="The backup failed verification, so nothing was restored: " + " ".join(check["problems"][:3]))
        safety = create_backup(database, PROJECTS_ROOT, BACKUP_DIR, APP_VERSION, label="before-restore")
        engine.dispose()
        try:
            result = restore_backup(source, database, PROJECTS_ROOT, RUNTIME_ROOT / "replaced")
        except BackupError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        engine.dispose()
        SCHEMA_PROBLEMS[:] = migrate_database(engine)
    finally:
        _BACKUP_LOCK.release()
    return {**result, "safety_backup": safety["name"], "schema_problems": list(SCHEMA_PROBLEMS)}


@app.get("/projects", response_model=list[ProjectOut])
def list_projects(db: Session = Depends(get_db)):
    return [project_dict(p) for p in db.scalars(select(Project).order_by(Project.created_at.desc())).all()]


@app.post("/projects", response_model=ProjectOut, status_code=201)
def add_project(payload: ProjectCreate, db: Session = Depends(get_db)):
    try:
        return project_dict(create_project(db, payload))
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error


def _execution_progress(db: Session, project_id: str) -> dict:
    approved_case_ids = set(
        db.scalars(
            select(TestCase.id).where(
                TestCase.project_id == project_id,
                TestCase.requirement_id.is_not(None),
                TestCase.approval_status == "approved",
            )
        ).all()
    )
    latest_by_case: dict[str, str] = {}
    if approved_case_ids:
        rows = db.scalars(
            select(Execution)
            .where(Execution.project_id == project_id, Execution.test_case_id.in_(approved_case_ids))
            .order_by(Execution.executed_at.desc())
        ).all()
        for row in rows:
            if row.test_case_id and row.test_case_id not in latest_by_case:
                latest_by_case[row.test_case_id] = row.status
    passed = sum(1 for s in latest_by_case.values() if s == "PASS")
    failed = sum(1 for s in latest_by_case.values() if s == "FAIL")
    blocked = sum(1 for s in latest_by_case.values() if s == "BLOCKED")
    skipped = sum(1 for s in latest_by_case.values() if s == "SKIPPED")
    not_verified = sum(1 for s in latest_by_case.values() if s == "NOT_VERIFIED")
    total = len(approved_case_ids)
    not_run = max(0, total - len(latest_by_case))
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "blocked": blocked,
        "skipped": skipped,
        "not_verified": not_verified,
        "not_run": not_run,
    }


def _project_stage(source_file: str | None, analysis_status: str | None, req_pending: int, sc_pending: int, sc_approved: int, execution: dict) -> str:
    if not source_file:
        return "Needs upload"
    if req_pending > 0 or sc_pending > 0:
        return "Review in progress"
    if analysis_status != "reviewed":
        return "Finish document review"
    if sc_approved == 0:
        return "Generate scenarios"
    if execution["total"] > 0 and execution["not_run"] == 0:
        if execution["failed"] or execution["blocked"]:
            return "Has failures"
        return "Needs expected results" if execution["not_verified"] else "Executed"
    if execution["passed"] + execution["failed"] + execution["blocked"] + execution["skipped"] + execution["not_verified"] > 0:
        return "Testing in progress"
    return "Ready to run"


def _build_project_summary(db: Session, project: Project, include_qa: bool = True) -> dict:
    status = qa_status(db, project.id)
    requirement_total = db.scalar(select(func.count()).select_from(Requirement).where(Requirement.project_id == project.id)) or 0
    requirement_pending = db.scalar(select(func.count()).select_from(Requirement).where(Requirement.project_id == project.id, Requirement.approval_status == "pending")) or 0
    requirement_approved = db.scalar(select(func.count()).select_from(Requirement).where(Requirement.project_id == project.id, Requirement.approval_status == "approved")) or 0
    requirement_rejected = db.scalar(select(func.count()).select_from(Requirement).where(Requirement.project_id == project.id, Requirement.approval_status == "rejected")) or 0
    execution = _execution_progress(db, project.id)
    stage = _project_stage(
        status["source_file"],
        status["analysis_status"],
        requirement_pending,
        status["pending_scenarios"],
        status["scenario_approved"],
        execution,
    )
    open_questions = len(status.get("questions", []))
    open_gaps = int(status.get("gap_count", 0))
    needs_person = int(status.get("review_count", 0)) + open_questions + open_gaps + int(status.get("pending_scenarios", 0))
    result = {
        "project_id": project.id,
        "project_name": project.name,
        "status": project.status,
        "stage": stage,
        "source_file": status["source_file"],
        "analysis_status": status["analysis_status"],
        "requirements": {
            "total": requirement_total,
            "pending": requirement_pending,
            "approved": requirement_approved,
            "rejected": requirement_rejected,
        },
        "scenarios": {
            "approved": status["scenario_approved"],
            "pending": status["pending_scenarios"],
            "total": status["scenario_total"],
        },
        "execution": execution,
        "open_questions": open_questions,
        "open_gaps": open_gaps,
        "needs_person": needs_person,
    }
    if include_qa:
        result["qa"] = status
    return result


@app.get("/projects/summary")
def all_projects_summary(db: Session = Depends(get_db)):
    projects = db.scalars(select(Project).order_by(Project.created_at.desc())).all()
    return [_build_project_summary(db, project, include_qa=False) for project in projects]


RUN_STATUSES = ("PASS", "FAIL", "BLOCKED", "SKIPPED", "NOT_VERIFIED")
RUN_KEYS = {"PASS": "passed", "FAIL": "failed", "BLOCKED": "blocked", "SKIPPED": "skipped", "NOT_VERIFIED": "not_verified"}


def _run_bucket() -> dict:
    return {"total": 0, "passed": 0, "failed": 0, "blocked": 0, "skipped": 0, "not_verified": 0, "not_run": 0}


def _count_run(bucket: dict, status: str | None) -> None:
    bucket["total"] += 1
    bucket[RUN_KEYS.get(status or "", "not_run")] += 1


def _merge_runs(target: dict, source: dict) -> None:
    for key, value in source.items():
        target[key] = target.get(key, 0) + value


def _trend_days(executions: list[Execution], days: int = 30) -> list[dict]:
    today = datetime.now(timezone.utc).date()
    by_day = {}
    for offset in range(days - 1, -1, -1):
        day = today.fromordinal(today.toordinal() - offset).isoformat()
        by_day[day] = {"date": day, "passed": 0, "failed": 0, "blocked": 0, "skipped": 0, "not_verified": 0}
    for run in executions:
        executed = run.executed_at if run.executed_at.tzinfo else run.executed_at.replace(tzinfo=timezone.utc)
        day = executed.astimezone(timezone.utc).date().isoformat()
        if day in by_day:
            key = RUN_KEYS.get(run.status)
            if key:
                by_day[day][key] += 1
    return list(by_day.values())


def _project_dashboard(db: Session, project: Project, include_detail: bool) -> dict:
    summary = _build_project_summary(db, project, include_qa=False)
    requirements = {item.id: item for item in db.scalars(select(Requirement).where(Requirement.project_id == project.id)).all()}
    cases = db.scalars(
        select(TestCase).options(defer(TestCase.details_json), defer(TestCase.steps_json))
        .where(TestCase.project_id == project.id, TestCase.requirement_id.is_not(None), TestCase.approval_status == "approved")
    ).all()
    executions = db.scalars(select(Execution).where(Execution.project_id == project.id).order_by(Execution.executed_at.desc())).all()
    latest: dict[str, Execution] = {}
    for run in executions:
        latest.setdefault(run.test_case_id, run)

    by_priority = {key: _run_bucket() for key in ("P1", "P2", "P3")}
    by_type: dict[str, dict] = {}
    sections: dict[str, dict] = {}
    covered: set[str] = set()
    executed_reqs: set[str] = set()
    req_case_status: dict[str, list[str | None]] = {}
    failures = []
    for case in cases:
        requirement = requirements.get(case.requirement_id or "")
        text = requirement.rule_text if requirement else case.title
        page_ref = requirement.page_ref if requirement else None
        run = latest.get(case.id)
        status = run.status if run else None
        _count_run(by_priority.setdefault(requirement_priority(text), _run_bucket()), status)
        _count_run(by_type.setdefault(case.scenario_type, _run_bucket()), status)
        section = requirement_section(page_ref) or "Other"
        bucket = sections.setdefault(section, {"section": section, "requirements_approved": 0, "requirements_pending": 0, "cases": _run_bucket()})
        _count_run(bucket["cases"], status)
        covered.add(case.requirement_id)
        req_case_status.setdefault(case.requirement_id, []).append(status)
        if run:
            executed_reqs.add(case.requirement_id)
        if include_detail and status in ("FAIL", "BLOCKED", "NOT_VERIFIED"):
            failures.append({
                "id": case.id,
                "display_id": scenario_case_id(case, page_ref=page_ref, requirement_text=text),
                "title": case.title,
                "status": status,
                "section": section,
                "page_ref": page_ref,
                "executed_at": run.executed_at,
                "notes": (run.logs or "")[:200],
            })
    for requirement in requirements.values():
        section = requirement_section(requirement.page_ref) or "Other"
        if requirement.approval_status not in ("approved", "pending"):
            continue
        bucket = sections.setdefault(section, {"section": section, "requirements_approved": 0, "requirements_pending": 0, "cases": _run_bucket()})
        bucket["requirements_approved" if requirement.approval_status == "approved" else "requirements_pending"] += 1

    approved_reqs = [item for item in requirements.values() if item.approval_status == "approved"]
    coverage = {
        "approved_requirements": len(approved_reqs),
        "with_test_cases": sum(1 for item in approved_reqs if item.id in covered),
        "executed": sum(1 for item in approved_reqs if item.id in executed_reqs),
        "all_passed": sum(1 for item in approved_reqs if req_case_status.get(item.id) and all(s == "PASS" for s in req_case_status[item.id])),
    }

    source = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == project.id).order_by(SourceRegistry.imported_at.desc())).first()
    analysis = load_analysis(db, project.id, source.id) if source else None
    open_risks = [item for item in analysis.risks if item.status == "open"] if analysis else []

    result = {
        **summary,
        "coverage": coverage,
        "open_risks": len(open_risks),
        "by_priority": by_priority,
        "by_type": by_type,
        "last_run_at": executions[0].executed_at if executions else None,
        "flows": _flow_status(project.id),
        "_executions": executions,
    }
    if include_detail:
        findings = []
        if analysis:
            for kind, items in (("question", analysis.questions), ("gap", analysis.gaps), ("risk", analysis.risks)):
                for item in items:
                    if item.status == "open":
                        findings.append({"kind": kind, "title": item.title, "description": item.description, "source_refs": item.source_refs})
        result.update({
            "sections": sorted(sections.values(), key=lambda item: item["section"]),
            "failures": sorted(failures, key=lambda item: item["executed_at"], reverse=True)[:50],
            "findings": findings,
            "trend": _trend_days(executions),
        })
    return result


@app.get("/dashboard")
def dashboard_overview(db: Session = Depends(get_db)):
    projects = db.scalars(select(Project).order_by(Project.created_at.desc())).all()
    rows = [_project_dashboard(db, project, include_detail=False) for project in projects]
    totals = {
        "projects": len(rows),
        "active_projects": sum(1 for row in rows if row["status"] != "Archived"),
        "requirements_approved": 0, "requirements_total": 0,
        "cases_approved": 0, "cases_total": 0,
        "open_questions": 0, "open_gaps": 0, "open_risks": 0, "needs_person": 0,
        "execution": _run_bucket(),
        "coverage": {"approved_requirements": 0, "with_test_cases": 0, "executed": 0, "all_passed": 0},
    }
    by_priority = {key: _run_bucket() for key in ("P1", "P2", "P3")}
    by_type: dict[str, dict] = {}
    all_runs: list[Execution] = []
    for row in rows:
        runs = row.pop("_executions")
        if row["status"] == "Archived":
            continue
        totals["requirements_approved"] += row["requirements"]["approved"]
        totals["requirements_total"] += row["requirements"]["approved"] + row["requirements"]["pending"]
        totals["cases_approved"] += row["scenarios"]["approved"]
        totals["cases_total"] += row["scenarios"]["total"]
        totals["open_questions"] += row["open_questions"]
        totals["open_gaps"] += row["open_gaps"]
        totals["open_risks"] += row["open_risks"]
        totals["needs_person"] += row["needs_person"]
        _merge_runs(totals["execution"], row["execution"])
        _merge_runs(totals["coverage"], row["coverage"])
        for key, bucket in row["by_priority"].items():
            _merge_runs(by_priority.setdefault(key, _run_bucket()), bucket)
        for key, bucket in row["by_type"].items():
            _merge_runs(by_type.setdefault(key, _run_bucket()), bucket)
        all_runs.extend(runs)
    return {
        "totals": totals,
        "projects": rows,
        "by_priority": by_priority,
        "by_type": by_type,
        "trend": _trend_days(all_runs),
    }


@app.get("/dashboard/projects/{project_id}")
def dashboard_project(project_id: str, db: Session = Depends(get_db)):
    project = get_project(db, project_id)
    result = _project_dashboard(db, project, include_detail=True)
    result.pop("_executions", None)
    return result


@app.get("/projects/{project_id}", response_model=ProjectOut)
def project_details(project_id: str, db: Session = Depends(get_db)):
    return project_dict(get_project(db, project_id))


@app.patch("/projects/{project_id}", response_model=ProjectOut)
def edit_project(project_id: str, payload: ProjectUpdate, db: Session = Depends(get_db)):
    project = get_project(db, project_id)
    try:
        return project_dict(update_project(db, project, payload))
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/projects/{project_id}/archive", response_model=ProjectOut)
def archive_project(project_id: str, db: Session = Depends(get_db)):
    project = get_project(db, project_id)
    project.status = "Archived"
    record_event(db, project_id=project_id, action="project.archived", entity_type="project", entity_id=project_id)
    db.commit()
    db.refresh(project)
    return project_dict(project)


def _clear_project_files(project_id: str) -> int:
    import stat
    root = (PROJECTS_ROOT / project_id).resolve()
    removed = 0
    for folder in ("specs", "scripts", "evidence"):
        target = root / folder
        if target.is_dir():
            for item in sorted(target.rglob("*"), reverse=True):
                try:
                    if item.is_file() or item.is_symlink():
                        try:
                            item.chmod(stat.S_IWRITE | stat.S_IREAD)
                        except OSError:
                            pass
                        item.unlink()
                        removed += 1
                    elif item.is_dir():
                        item.rmdir()
                except OSError:
                    pass
        target.mkdir(parents=True, exist_ok=True)
    return removed


@app.post("/projects/{project_id}/reset")
def reset_project(project_id: str, payload: ProjectResetIn, db: Session = Depends(get_db)):
    project = get_project(db, project_id)
    if payload.confirm_name.strip() != project.name.strip():
        raise HTTPException(status_code=422, detail="Type the exact project name to confirm reset")
    counts = {
        "evidence_items": db.scalar(select(func.count()).select_from(EvidenceItem).where(EvidenceItem.project_id == project_id)) or 0,
        "executions": db.scalar(select(func.count()).select_from(Execution).where(Execution.project_id == project_id)) or 0,
        "test_cases": db.scalar(select(func.count()).select_from(TestCase).where(TestCase.project_id == project_id)) or 0,
        "business_rules": db.scalar(select(func.count()).select_from(BusinessRule).where(BusinessRule.project_id == project_id)) or 0,
        "requirements": db.scalar(select(func.count()).select_from(Requirement).where(Requirement.project_id == project_id)) or 0,
        "sources": db.scalar(select(func.count()).select_from(SourceRegistry).where(SourceRegistry.project_id == project_id)) or 0,
    }
    if counts["evidence_items"]:
        db.execute(text("DROP TRIGGER IF EXISTS evidence_items_no_delete"))
        db.execute(text("DELETE FROM evidence_items WHERE project_id = :pid"), {"pid": project_id})
        db.execute(text(
            "CREATE TRIGGER IF NOT EXISTS evidence_items_no_delete "
            "BEFORE DELETE ON evidence_items BEGIN SELECT RAISE(ABORT, 'append-only record'); END"
        ))
    db.execute(text("DELETE FROM executions WHERE project_id = :pid"), {"pid": project_id})
    db.execute(text("DELETE FROM test_cases WHERE project_id = :pid"), {"pid": project_id})
    db.execute(text("DELETE FROM business_rules WHERE project_id = :pid"), {"pid": project_id})
    db.execute(text("DELETE FROM requirements WHERE project_id = :pid"), {"pid": project_id})
    db.execute(text("DELETE FROM source_registry WHERE project_id = :pid"), {"pid": project_id})
    db.execute(text("DELETE FROM project_settings WHERE project_id = :pid AND name != 'credential_names'"), {"pid": project_id})
    db.execute(text("DELETE FROM uat_rounds WHERE project_id = :pid"), {"pid": project_id})
    db.execute(text("DELETE FROM uat_test_checks WHERE project_id = :pid"), {"pid": project_id})
    db.execute(text("DELETE FROM uat_test_rounds WHERE project_id = :pid"), {"pid": project_id})
    shutil.rmtree(PROJECTS_ROOT / project_id / "uat-testing", ignore_errors=True)
    counts["files"] = _clear_project_files(project_id)
    record_event(db, project_id=project_id, action="project.reset", entity_type="project", entity_id=project_id, details=counts)
    db.commit()
    return {"reset": True, "project_id": project_id, "cleared": counts}


@app.post("/projects/{project_id}/reconnect", response_model=ReconnectOut)
def reconnect_project(project_id: str, payload: ProjectReconnect, db: Session = Depends(get_db)):
    project = get_project(db, project_id)
    recovered = []
    if payload.repo_path is not None:
        branch, commit = git_identity(payload.repo_path)
        project.repo_path = payload.repo_path
        project.git_branch, project.git_commit = branch, commit
    if payload.local_storage_path:
        source = Path(payload.local_storage_path).expanduser().resolve()
        if not source.is_dir() or not any((source / part).is_dir() for part in ("specs", "scripts", "evidence")):
            raise HTTPException(status_code=422, detail="Storage path must contain a project specs, scripts, or evidence folder")
        target = PROJECTS_ROOT / project_id
        if source != target.resolve():
            recovered = merge_directory_without_overwrite(source, target)
        project.local_storage_path = str(target.resolve())
    record_event(db, project_id=project_id, action="project.reconnected", entity_type="project", entity_id=project_id, details={"files_recovered": len(recovered)})
    db.commit()
    db.refresh(project)
    return {"project": project_dict(project), "files_recovered": len(recovered)}


@app.post("/projects/{project_id}/environments", status_code=201)
def add_environment(project_id: str, payload: EnvironmentCreate, db: Session = Depends(get_db)):
    get_project(db, project_id)
    production = payload.name.strip().lower() in PRODUCTION_NAMES
    if payload.is_allowlisted and not payload.base_url:
        raise HTTPException(status_code=422, detail="Add an environment URL before allowlisting it")
    if payload.base_url:
        parsed = urlparse(payload.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise HTTPException(status_code=422, detail="Environment URL must be an http(s) URL without embedded credentials")
    if production and payload.is_allowlisted:
        raise HTTPException(status_code=422, detail="Production environments cannot be allowlisted")
    env = Environment(
        id=str(uuid4()), project_id=project_id, name=payload.name.strip(), base_url=payload.base_url,
        is_read_only=production, is_allowlisted=payload.is_allowlisted and not production,
        sqlite_db_path=payload.sqlite_db_path,
    )
    db.add(env)
    record_event(db, project_id=project_id, action="environment.created", entity_type="environment", entity_id=env.id)
    db.commit()
    db.refresh(env)
    return _environment_out(env)


@app.patch("/projects/{project_id}/environments/{environment_id}")
def edit_environment(project_id: str, environment_id: str, payload: EnvironmentUpdate, db: Session = Depends(get_db)):
    env = db.scalar(select(Environment).where(Environment.id == environment_id, Environment.project_id == project_id))
    if env is None:
        raise HTTPException(status_code=404, detail="Environment not found")
    production = env.name.strip().lower() in PRODUCTION_NAMES
    updates = payload.model_dump(exclude_unset=True)
    if production and (updates.get("is_allowlisted") is True or updates.get("is_read_only") is False):
        raise HTTPException(status_code=422, detail="Production environments are always read-only and blocked from execution")
    if updates.get("is_allowlisted") is True and not updates.get("base_url", env.base_url):
        raise HTTPException(status_code=422, detail="Add an environment URL before allowlisting it")
    if "base_url" in updates and updates["base_url"]:
        parsed = urlparse(updates["base_url"])
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise HTTPException(status_code=422, detail="Environment URL must be an http(s) URL without embedded credentials")
    if production and updates.get("allows_test_writes") is True:
        raise HTTPException(status_code=422, detail="Production environments can never receive test data")
    for key, value in updates.items():
        setattr(env, key, value)
    if production:
        env.is_read_only = True
        env.is_allowlisted = False
        env.allows_test_writes = False
    if env.is_read_only:
        env.allows_test_writes = False
    record_event(db, project_id=project_id, action="environment.updated", entity_type="environment", entity_id=env.id,
                 details={"allows_test_writes": env.allows_test_writes} if "allows_test_writes" in updates else None)
    db.commit()
    db.refresh(env)
    return _environment_out(env)


def _saved_session_for(project_id: str, environment_id: str, login_role: str | None = None, demo_account: str | None = None) -> Path | None:
    if login_role or demo_account:
        return None
    path = session_path(project_id, environment_id)
    return path if path.is_file() else None


@app.get("/projects/{project_id}/environments/{environment_id}/session")
def get_environment_session(project_id: str, environment_id: str, db: Session = Depends(get_db)):
    env = db.scalar(select(Environment).where(Environment.id == environment_id, Environment.project_id == project_id))
    if env is None:
        raise HTTPException(status_code=404, detail="Environment not found")
    info = session_info(project_id, environment_id)
    active = RUNS.status(project_id)["session"]
    last = active.get("last") or {}
    return {**info, "capturing": bool(active["running"]), "message": last.get("detail") or ""}


@app.post("/projects/{project_id}/environments/{environment_id}/session/capture", status_code=202)
def start_environment_session_capture(project_id: str, environment_id: str, db: Session = Depends(get_db)):
    """Opens a visible browser on an allowlisted non-prod environment so a person can complete OTP/SSO sign-in once."""
    env = _runnable_environment(db, project_id, environment_id)
    target = session_path(project_id, environment_id)
    run_dir = (PROJECTS_ROOT / project_id / "sessions" / f"capture-{uuid4()}").resolve()
    try:
        RUNS.start(project_id, "session", run_dir)
    except AlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    headless = os.environ.get("QA_OS_SESSION_HEADLESS") == "1"

    def work() -> None:
        ended, detail = "failed", "Browser sign-in ended with an error."
        try:
            outcome = capture_session(run_dir, target, env.base_url,
                                      should_stop=lambda: RUNS.stop_requested(project_id, "session"),
                                      headless=headless)
            ended, detail = "finished", outcome.message
        except Exception as exc:  # noqa: BLE001
            logger.exception("Browser session capture failed")
            detail = f"Browser sign-in failed: {type(exc).__name__}"
        finally:
            RUNS.finish(project_id, "session", ended, detail)

    threading.Thread(target=work, daemon=True, name=f"pios-session-{project_id[:8]}").start()
    record_event(db, project_id=project_id, action="environment.session_capture_started", entity_type="environment", entity_id=env.id)
    db.commit()
    return {"capturing": True, "environment": env.name}


@app.post("/projects/{project_id}/environments/{environment_id}/session/stop")
def stop_environment_session_capture(project_id: str, environment_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    return {"stopping": RUNS.request_stop(project_id, "session")}


@app.delete("/projects/{project_id}/environments/{environment_id}/session")
def clear_environment_session(project_id: str, environment_id: str, db: Session = Depends(get_db)):
    env = db.scalar(select(Environment).where(Environment.id == environment_id, Environment.project_id == project_id))
    if env is None:
        raise HTTPException(status_code=404, detail="Environment not found")
    removed = delete_session(project_id, environment_id)
    if removed:
        record_event(db, project_id=project_id, action="environment.session_cleared", entity_type="environment", entity_id=env.id)
        db.commit()
    return {"cleared": removed}


def _environment_out(env: Environment) -> dict:
    return {"id": env.id, "name": env.name, "base_url": env.base_url, "is_read_only": env.is_read_only,
            "is_allowlisted": env.is_allowlisted, "allows_test_writes": env.allows_test_writes,
            "sqlite_db_path": env.sqlite_db_path}


def _credential_service(project_id: str) -> str:
    return f"AI QA Platform/{project_id}"


def _credential_names(db: Session, project_id: str) -> list[str]:
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == "credential_names"))
    return json.loads(setting.value_json) if setting else []


@app.get("/projects/{project_id}/credentials", response_model=CredentialStatusOut)
def credential_status(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    backend = keyring.get_keyring()
    names = _credential_names(db, project_id)
    found = []
    try:
        for name in names:
            if keyring.get_password(_credential_service(project_id), name) is not None:
                found.append(name)
        available = backend.priority > 0
        message = None if available else "No secure operating-system keyring is available."
    except Exception:
        available, message = False, "The operating-system keyring could not be accessed."
    return {"available": available, "credential_names": found, "backend": type(backend).__name__, "message": message}


@app.post("/projects/{project_id}/credentials", status_code=201)
def store_credential(project_id: str, payload: CredentialInput, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        backend = keyring.get_keyring()
        if backend.priority <= 0:
            raise RuntimeError("No secure keyring backend")
        # Username and secret are stored together only inside OS Credential Manager.
        value = json.dumps({"username": payload.username, "secret": payload.secret.get_secret_value()})
        keyring.set_password(_credential_service(project_id), payload.credential_name, value)
    except Exception as error:
        raise HTTPException(status_code=503, detail="Secure operating-system credential storage is unavailable") from error
    names = _credential_names(db, project_id)
    if payload.credential_name not in names:
        names.append(payload.credential_name)
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == "credential_names"))
    if setting is None:
        setting = ProjectSetting(id=str(uuid4()), project_id=project_id, name="credential_names", value_json="[]")
        db.add(setting)
    setting.value_json = json.dumps(sorted(names))
    record_event(db, project_id=project_id, action="credential.stored", entity_type="credential", details={"name": payload.credential_name})
    db.commit()
    return {"stored": True, "credential_name": payload.credential_name, "message": "Secret saved to the operating-system credential store."}


def retrieve_credential(project_id: str, name: str) -> dict | None:
    """Internal retrieval hook for future adapters; never return secrets via API."""
    raw = keyring.get_password(_credential_service(project_id), name)
    return json.loads(raw) if raw else None


@app.get("/projects/{project_id}/audit", response_model=list[AuditEventOut])
def project_audit(project_id: str, limit: int = 50, db: Session = Depends(get_db)):
    get_project(db, project_id)
    events = db.scalars(select(AuditEvent).where(AuditEvent.project_id == project_id).order_by(AuditEvent.created_at.desc()).limit(min(max(limit, 1), 200))).all()
    return [audit_out(item) for item in events]


@app.post("/projects/{project_id}/sources", response_model=SourceOut, status_code=201)
async def upload_source(
    project_id: str,
    file: UploadFile = File(...),
    mode: str = Form("auto"),
    compare_to_source_id: str | None = Form(None),
    db: Session = Depends(get_db),
):
    project = get_project(db, project_id)
    if mode not in {"auto", "new_document", "new_version"}:
        raise HTTPException(status_code=422, detail="mode must be 'auto', 'new_document', or 'new_version'")
    filename = safe_filename(file.filename or "upload")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".docx", ".xlsx", ".xlsm", ".csv", ".txt", ".md"}:
        raise HTTPException(status_code=415, detail="Upload a DOCX, Excel (XLSX/XLSM), CSV, TXT, or Markdown file")
    data = await file.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File exceeds the 20 MB upload limit")
    file_hash = sha256_bytes(data)
    existing = db.scalar(select(SourceRegistry).where(SourceRegistry.project_id == project_id, SourceRegistry.file_hash == file_hash))
    if existing:
        return source_out(db, existing)
    if suffix == ".docx":
        stored = (PROJECTS_ROOT / project_id / "specs" / f"{file_hash[:12]}-{filename}").resolve()
        if not stored.is_relative_to((PROJECTS_ROOT / project_id / "specs").resolve()):
            raise HTTPException(status_code=400, detail="Invalid upload name")
        stored.write_bytes(data)
        try:
            extracted = extract_docx_text(stored, split_lines=False)
        except Exception as error:
            stored.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail="The uploaded DOCX file could not be read") from error
        page_count = None  # python-docx does not reliably expose rendered page numbers.
    elif suffix in {".xlsx", ".xlsm"}:
        stored = (PROJECTS_ROOT / project_id / "specs" / f"{file_hash[:12]}-{filename}").resolve()
        if not stored.is_relative_to((PROJECTS_ROOT / project_id / "specs").resolve()):
            raise HTTPException(status_code=400, detail="Invalid upload name")
        stored.write_bytes(data)
        try:
            extracted = extract_excel_text(stored)
        except Exception as error:
            stored.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail="The uploaded Excel file could not be read") from error
        page_count = None
    else:
        try:
            extracted = data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise HTTPException(status_code=422, detail="Text files must use UTF-8 encoding") from error
        stored = (PROJECTS_ROOT / project_id / "specs" / f"{file_hash[:12]}-{filename}").resolve()
        if not stored.is_relative_to((PROJECTS_ROOT / project_id / "specs").resolve()):
            raise HTTPException(status_code=400, detail="Invalid upload name")
        stored.write_bytes(data)
        page_count = None
    source = SourceRegistry(id=str(uuid4()), project_id=project_id, file_name=filename, file_hash=file_hash, stored_file_path=str(stored), page_count=page_count)
    previous = None
    if mode == "new_version":
        if compare_to_source_id:
            previous = db.scalar(select(SourceRegistry).where(SourceRegistry.id == compare_to_source_id, SourceRegistry.project_id == project_id))
            if not previous:
                raise HTTPException(status_code=404, detail="Document to compare against was not found")
        else:
            previous = previous_source(db, project_id, "")
    elif mode == "auto":
        previous = previous_source(db, project_id, "")
    db.add(source)
    db.flush()
    candidates = requirement_candidates(extracted)
    if previous is not None:
        import_new_version(db, project_id, previous, source, candidates)
    else:
        for rule_text, page_ref in candidates:
            db.add(Requirement(
                id=str(uuid4()), project_id=project_id, source_id=source.id,
                page_ref=page_ref, rule_text=rule_text, actors_json=json.dumps(extract_actors(rule_text)), category="functional",
                provenance="imported", confidence=None, approval_status="pending",
            ))
    record_event(db, project_id=project_id, action="source.imported", entity_type="source", entity_id=source.id, details={"file_name": filename, "candidate_count": len(candidates), "mode": mode, "compared_to": previous.id if previous else None})
    db.commit()
    db.refresh(source)
    ensure_analysis(db, project_id, source, extracted)
    db.commit()
    return source_out(db, source, len(candidates))


@app.get("/projects/{project_id}/sources", response_model=list[SourceOut])
def list_sources(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    sources = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == project_id).order_by(SourceRegistry.imported_at.desc())).all()
    return [source_out(db, source) for source in sources]


def _get_project_source(db: Session, project_id: str, source_id: str) -> SourceRegistry:
    source = db.scalar(select(SourceRegistry).where(SourceRegistry.id == source_id, SourceRegistry.project_id == project_id))
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found in this project")
    return source


def _analysis_setting_name(source_id: str) -> str:
    return f"source_analysis:{source_id}"


@app.get("/projects/{project_id}/sources/{source_id}/impact")
def get_source_impact(project_id: str, source_id: str, db: Session = Depends(get_db)):
    _get_project_source(db, project_id, source_id)
    return load_diff(db, project_id, source_id)


@app.post("/projects/{project_id}/sources/{source_id}/impact/{item_id}")
def resolve_source_impact(project_id: str, source_id: str, item_id: str, payload: ImpactResolveIn, db: Session = Depends(get_db)):
    _get_project_source(db, project_id, source_id)
    try:
        return resolve_item(db, project_id, source_id, item_id, payload.action)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.get("/projects/{project_id}/quality")
def get_project_quality(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    return project_quality(db, project_id)


@app.post("/projects/{project_id}/quality/sample")
def create_quality_sample(project_id: str, payload: QualitySampleIn | None = None, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        sample = draw_sample(db, project_id, payload.size if payload else None)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    record_event(db, project_id=project_id, action="quality.sample.drawn", entity_type="project", entity_id=project_id, details={"size": len(sample["case_ids"]), "pool": sample["pool"]})
    db.commit()
    return sample


@app.patch("/projects/{project_id}/quality/sample/{case_id}")
def review_quality_sample(project_id: str, case_id: str, payload: QualityVerdictIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        sample = record_verdict(db, project_id, case_id, payload.verdict, payload.note)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    record_event(db, project_id=project_id, action="quality.sample.reviewed", entity_type="test_case", entity_id=case_id, details={"verdict": payload.verdict})
    db.commit()
    return sample


@app.get("/projects/{project_id}/sources/{source_id}/analysis", response_model=SourceAnalysis | None)
def get_source_analysis(project_id: str, source_id: str, db: Session = Depends(get_db)):
    _get_project_source(db, project_id, source_id)
    analysis = load_analysis(db, project_id, source_id)
    hand_saved = db.scalar(select(func.count()).select_from(AuditEvent).where(
        AuditEvent.project_id == project_id, AuditEvent.entity_id == source_id, AuditEvent.action == "source.analysis.saved"))
    if analysis is not None and analysis.status != "reviewed" and not hand_saved and (analysis.generator_version or 0) < ANALYSIS_VERSION:
        try:
            return rebuild_source_analysis(project_id, source_id, db)
        except Exception:
            db.rollback()
            logger.warning("Could not upgrade analysis for source %s; showing the saved version", source_id, exc_info=True)
    if analysis is not None:
        if db.scalar(select(func.count()).select_from(BusinessRule).where(BusinessRule.project_id == project_id, BusinessRule.source_id == source_id)) == 0:
            sync_business_rules(db, project_id, analysis)
        db.commit()
    return analysis


@app.put("/projects/{project_id}/sources/{source_id}/analysis", response_model=SourceAnalysis)
def save_source_analysis(project_id: str, source_id: str, payload: SourceAnalysis, db: Session = Depends(get_db)):
    source = _get_project_source(db, project_id, source_id)
    if payload.source_id != source.id:
        raise HTTPException(status_code=422, detail="Analysis source id does not match the URL")
    if payload.source_hash != source.file_hash:
        raise HTTPException(status_code=409, detail="Analysis does not match the current source file")
    if payload.source_file_name != source.file_name:
        raise HTTPException(status_code=422, detail="Analysis source name does not match the imported file")

    setting = db.scalars(select(ProjectSetting).where(
        ProjectSetting.project_id == project_id,
        ProjectSetting.name == _analysis_setting_name(source_id),
    )).first()
    if setting is None:
        setting = ProjectSetting(id=str(uuid4()), project_id=project_id, name=_analysis_setting_name(source_id), value_json=payload.model_dump_json())
        db.add(setting)
    else:
        setting.value_json = payload.model_dump_json()
    counts = {
        "business_rules": len(payload.business_rules),
        "dependencies": len(payload.dependencies),
        "risks": len(payload.risks),
        "questions": len(payload.questions),
        "assumptions": len(payload.assumptions),
        "gaps": len(payload.gaps),
    }
    sync_business_rules(db, project_id, payload)
    record_event(db, project_id=project_id, action="source.analysis.saved", entity_type="source_analysis", entity_id=source_id, details=counts)
    db.commit()
    return payload


@app.patch("/projects/{project_id}/sources/{source_id}/analysis", response_model=SourceAnalysis)
def update_source_analysis_status(project_id: str, source_id: str, payload: AnalysisStatusUpdate, db: Session = Depends(get_db)):
    _get_project_source(db, project_id, source_id)
    setting = db.scalars(select(ProjectSetting).where(
        ProjectSetting.project_id == project_id,
        ProjectSetting.name == _analysis_setting_name(source_id),
    )).first()
    if setting is None:
        raise HTTPException(status_code=404, detail="No analysis is saved for this source")
    analysis = load_analysis(db, project_id, source_id) or SourceAnalysis.model_validate_json(setting.value_json)
    analysis.status = payload.status
    setting.value_json = analysis.model_dump_json()
    record_event(db, project_id=project_id, action="source.analysis.reviewed" if payload.status == "reviewed" else "source.analysis.reopened", entity_type="source_analysis", entity_id=source_id, details={"status": payload.status})
    db.commit()
    return analysis


@app.post("/projects/{project_id}/sources/{source_id}/analysis/rebuild", response_model=SourceAnalysis)
def rebuild_source_analysis(project_id: str, source_id: str, db: Session = Depends(get_db)):
    source = _get_project_source(db, project_id, source_id)
    previous = load_analysis(db, project_id, source_id)
    if previous is not None and previous.status == "reviewed":
        raise HTTPException(status_code=409, detail="This analysis is marked reviewed. Reopen it before rebuilding.")
    fresh = build_source_analysis(source, extract_source_text(source))
    kept = 0
    if previous is not None:
        review_fields = ("status", "resolution_note", "resolved_at", "promoted_requirement_id")
        for bucket in ("flows", "business_rules", "dependencies", "risks", "questions", "assumptions", "gaps"):
            items = list(getattr(fresh, bucket))
            handled = []
            for old in getattr(previous, bucket):
                if old.status == "open" and not old.promoted_requirement_id:
                    continue
                text = (old.description or old.title).casefold().rstrip(".… ")[:120]
                match = next((item for item in items if item.title.casefold() == old.title.casefold()
                              or (text and text in (item.description or "").casefold())), None)
                if match is not None:
                    items.remove(match)
                    handled.append(match.model_copy(update={field: getattr(old, field) for field in review_fields}))
                    continue
                ref = old.source_refs[0] if old.source_refs else ""
                extra = {}
                if not old.evidence and old.description:
                    extra["evidence"] = _quote(old.description, ref)
                if not old.reason and bucket == "business_rules" and old.description:
                    extra["reason"], extra["impact"] = explain_rule(old.description, "this section", ref)
                handled.append(old.model_copy(update=extra))
            setattr(fresh, bucket, handled + items)
            kept += len(handled)
    linked = {rule_id for rule_id in db.scalars(select(TestCase.rule_id).where(TestCase.project_id == project_id, TestCase.rule_id.is_not(None)))}
    for rule in db.scalars(select(BusinessRule).where(BusinessRule.project_id == project_id, BusinessRule.source_id == source_id, BusinessRule.approval_status == "pending", BusinessRule.provenance == "imported")).all():
        if rule.id not in linked:
            db.delete(rule)
    db.flush()
    save_analysis(db, project_id, fresh)
    sync_business_rules(db, project_id, fresh)
    record_event(db, project_id=project_id, action="source.analysis.rebuilt", entity_type="source_analysis", entity_id=source_id, details={"business_rules": len(fresh.business_rules), "gaps": len(fresh.gaps), "questions": len(fresh.questions), "kept": kept})
    db.commit()
    return fresh


@app.post("/projects/{project_id}/sources/{source_id}/analysis/promote")
def promote_analysis_finding(project_id: str, source_id: str, payload: PromoteFindingIn, db: Session = Depends(get_db)):
    _get_project_source(db, project_id, source_id)
    analysis = load_analysis(db, project_id, source_id)
    if analysis is None:
        raise HTTPException(status_code=404, detail="No analysis is saved for this source")
    items = getattr(analysis, payload.section)
    if payload.index >= len(items):
        raise HTTPException(status_code=404, detail="Finding index out of range")
    item = items[payload.index]
    rule_text = (payload.rule_text or item.description or item.title).strip()
    if not rule_text:
        raise HTTPException(status_code=422, detail="Requirement text cannot be empty")
    requirement = Requirement(
        id=str(uuid4()), project_id=project_id, source_id=source_id,
        page_ref=item.source_refs[0] if item.source_refs else None,
        rule_text=rule_text, actors_json=json.dumps(extract_actors(rule_text)),
        category="functional", provenance="confirmed", confidence=None, approval_status="pending",
    )
    db.add(requirement)
    db.flush()
    item.status = "resolved"
    item.resolved_at = datetime.now(timezone.utc)
    item.promoted_requirement_id = requirement.id
    if payload.resolution_note:
        item.resolution_note = payload.resolution_note.strip()
    setting = db.scalars(select(ProjectSetting).where(
        ProjectSetting.project_id == project_id,
        ProjectSetting.name == _analysis_setting_name(source_id),
    )).first()
    if setting is not None:
        setting.value_json = analysis.model_dump_json()
    record_event(db, project_id=project_id, action="source.analysis.promoted", entity_type="requirement", entity_id=requirement.id, details={"section": payload.section, "title": item.title})
    db.commit()
    db.refresh(requirement)
    return {"analysis": analysis, "requirement": requirement_out(requirement)}


@app.get("/projects/{project_id}/requirements", response_model=list[RequirementOut])
def list_requirements(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    rows = db.scalars(select(Requirement).where(Requirement.project_id == project_id).order_by(Requirement.created_at.desc())).all()
    if repair_requirement_actors(rows):
        db.commit()
    return [requirement_out(item) for item in rows]


@app.patch("/projects/{project_id}/requirements/{requirement_id}", response_model=RequirementOut)
def approve_requirement(project_id: str, requirement_id: str, payload: RequirementApproval, db: Session = Depends(get_db)):
    item = get_requirement(db, project_id, requirement_id)
    content_changed = False
    if payload.rule_text is not None:
        item.rule_text = payload.rule_text.strip()
        content_changed = True
    if payload.actors is not None:
        item.actors_json = json.dumps([actor.strip() for actor in payload.actors if actor.strip()])
        content_changed = True
    if payload.category is not None:
        item.category = payload.category.strip()
        content_changed = True
    if payload.page_ref is not None:
        item.page_ref = payload.page_ref.strip() or None
        content_changed = True
    if content_changed:
        item.approval_status = "pending"
        if item.provenance == "confirmed":
            item.provenance = "edited"
        record_event(db, project_id=project_id, action="requirement.edited", entity_type="requirement", entity_id=item.id, details={"approval_status": "pending"})
    if payload.approval_status is not None:
        item.approval_status = payload.approval_status
        if payload.approval_status == "approved":
            item.provenance = "confirmed"
        record_event(db, project_id=project_id, action="requirement.reviewed", entity_type="requirement", entity_id=item.id, details={"approval_status": payload.approval_status})
    if not content_changed and payload.approval_status is None:
        raise HTTPException(status_code=422, detail="Provide requirement text or an approval status")
    linked_cases = db.scalars(select(TestCase).where(TestCase.requirement_id == item.id)).all()
    if item.approval_status == "rejected":
        for case in linked_cases:
            case.approval_status = "rejected"
    elif item.approval_status != "approved":
        for case in linked_cases:
            if case.approval_status == "approved":
                case.approval_status = "pending"
    db.commit()
    db.refresh(item)
    return requirement_out(item)


@app.post("/projects/{project_id}/ai/invoke", response_model=AIInvokeOut)
def ai_invoke(project_id: str, payload: AIInvokeIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    if payload.project_id != project_id:
        raise HTTPException(status_code=422, detail="Project id does not match URL")
    try:
        result, message, meta = invoke_with_meta(payload.provider, payload.operation, payload.input_text)
    except (ValueError, RuntimeError, subprocess.TimeoutExpired, OSError, httpx.HTTPError) as error:
        # Adapter output and source text are intentionally excluded from logs.
        logger.warning("AI adapter failed: provider=%s type=%s", payload.provider, type(error).__name__)
        raise HTTPException(status_code=422, detail=str(error) if isinstance(error, ValueError) else "AI adapter could not complete the request") from error
    if payload.operation == "rule_extraction":
        if payload.source_id and db.scalar(select(SourceRegistry.id).where(SourceRegistry.id == payload.source_id, SourceRegistry.project_id == project_id)) is None:
            raise HTTPException(status_code=404, detail="Source not found in this project")
        for candidate in result["rules"]:
            db.add(Requirement(
                id=str(uuid4()), project_id=project_id, source_id=payload.source_id,
                page_ref=candidate["page_ref"], rule_text=candidate["rule_text"],
                actors_json=json.dumps(candidate["actors"] or extract_actors(candidate["rule_text"])), category=candidate["category"],
                provenance="ai_suggested", confidence=candidate["confidence"], approval_status="pending",
            ))
    else:
        for candidate in result["cases"]:
            scenario = candidate["scenario_type"].lower()
            eligibility = "AUTO" if candidate["eligibility"].upper() == "AUTO" else "MANUAL"
            title = candidate["title"].strip()
            steps = [str(step) for step in candidate["steps"]]
            fingerprint = hashlib.sha256((scenario + "|" + title.casefold() + "|" + "|".join(steps).casefold()).encode()).hexdigest()
            if db.scalar(select(TestCase.id).where(TestCase.dedupe_hash == fingerprint)):
                continue
            db.add(TestCase(
                id=str(uuid4()), project_id=project_id, title=title,
                scenario_type=scenario, steps_json=json.dumps(steps),
                expected_result=candidate["expected_result"], eligibility=eligibility,
                status="Generated", approval_status="pending", dedupe_hash=fingerprint,
            ))
    raw_bytes = str(meta.get("raw") or "").encode("utf-8")
    raw_hash = sha256_bytes(raw_bytes)
    raw_path = (PROJECTS_ROOT / project_id / "evidence" / f"ai-{uuid4()}.json").resolve()
    if not raw_path.is_relative_to((PROJECTS_ROOT / project_id / "evidence").resolve()):
        raise HTTPException(status_code=400, detail="Invalid AI evidence path")
    write_immutable(raw_path, raw_bytes)
    raw_ref = f"{raw_hash}:{raw_path.name}"
    record_event(db, project_id=project_id, action="ai.invoked", entity_type="ai_request", details={"provider": payload.provider, "operation": payload.operation, "template_version": TEMPLATE_VERSION, "model": meta.get("model"), "usage": meta.get("usage"), "raw_ref": raw_ref})
    db.commit()
    return {"provider": payload.provider, "template_version": TEMPLATE_VERSION, "result": result, "approval_status": "pending", "message": message, "model": meta.get("model"), "usage": meta.get("usage"), "raw_ref": raw_ref}


@app.post("/projects/{project_id}/requirements/{requirement_id}/test-cases", response_model=GenerateTestsOut)
def generate_test_cases(project_id: str, requirement_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    requirement = get_requirement(db, project_id, requirement_id)
    if requirement.approval_status != "approved":
        raise HTTPException(status_code=409, detail="Approve the requirement before generating test cases")
    try:
        created, skipped = create_test_cases(db, project_id, requirement)
        for case in created:
            enrich_case(db, case, force=True)
        analysis = load_analysis(db, project_id, requirement.source_id) if requirement.source_id else None
        if analysis:
            sync_business_rules(db, project_id, analysis)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="A matching test case already exists") from error
    return {"created": len(created), "duplicates_skipped": skipped, "test_cases": [testcase_out(case) for case in created]}


@app.post("/projects/{project_id}/requirements/generate-test-cases", response_model=GenerateTestsOut)
def generate_approved_test_cases(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id)).all()
    reject_duplicate_requirements(list(requirements))
    approved = [item for item in requirements if item.approval_status == "approved"]
    if not approved:
        raise HTTPException(status_code=409, detail="Approve at least one requirement before generating scenarios")
    created: list[TestCase] = []
    skipped = 0
    for requirement in approved:
        new_cases, duplicates = create_test_cases(db, project_id, requirement)
        for case in new_cases:
            enrich_case(db, case, force=True)
        created.extend(new_cases)
        skipped += duplicates
    prune_inapplicable_cases(db, project_id)
    source = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == project_id).order_by(SourceRegistry.imported_at.desc())).first()
    analysis = load_analysis(db, project_id, source.id) if source else None
    if analysis:
        sync_business_rules(db, project_id, analysis)
    db.commit()
    return {"created": len(created), "duplicates_skipped": skipped, "test_cases": [testcase_out(case) for case in created]}


@app.get("/projects/{project_id}/summary")
def project_summary(project_id: str, db: Session = Depends(get_db)):
    project = get_project(db, project_id)
    return _build_project_summary(db, project, include_qa=True)


@app.get("/projects/{project_id}/approvals")
def approval_queue(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    status = qa_status(db, project_id)
    pending_requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.approval_status == "pending").order_by(Requirement.created_at.desc())).all()
    pending_cases = db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.approval_status == "pending").order_by(TestCase.created_at.desc())).all()
    smoke = next((item for item in pending_cases if item.requirement_id is None and item.eligibility == "AUTO"), None)
    if smoke is None:
        smoke = db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.requirement_id.is_(None), TestCase.eligibility == "AUTO")).first()
    return {
        "analysis_status": status["analysis_status"],
        "pending_requirements": [requirement_out(item) for item in pending_requirements[:20]],
        "pending_requirement_count": len(pending_requirements),
        "pending_scenarios": [testcase_compact(item) for item in pending_cases if item.requirement_id][:20],
        "pending_scenario_count": sum(1 for item in pending_cases if item.requirement_id),
        "smoke": None if smoke is None else testcase_compact(smoke),
        "questions": status["questions"],
        "gaps": status.get("gaps") or [],
    }


@app.get("/projects/{project_id}/business-rules")
def list_business_rules(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    source = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == project_id).order_by(SourceRegistry.imported_at.desc())).first()
    existing = db.scalar(select(func.count()).select_from(BusinessRule).where(BusinessRule.project_id == project_id)) or 0
    if source and existing == 0:
        analysis = ensure_analysis(db, project_id, source)
        sync_business_rules(db, project_id, analysis)
        db.commit()
    rows = db.scalars(select(BusinessRule).where(BusinessRule.project_id == project_id).order_by(BusinessRule.created_at.asc())).all()
    return [{
        "id": item.id, "source_id": item.source_id, "requirement_id": item.requirement_id,
        "page_ref": item.page_ref, "rule_text": item.rule_text, "provenance": item.provenance,
        "approval_status": item.approval_status,
    } for item in rows]


@app.get("/projects/{project_id}/test-cases", response_model=list[TestCaseOut])
def list_test_cases(project_id: str, compact: bool = False, include_rejected: bool = False, db: Session = Depends(get_db)):
    get_project(db, project_id)
    query = select(TestCase).where(TestCase.project_id == project_id)
    if compact and not include_rejected:
        query = query.where(TestCase.approval_status != "rejected")
    if compact:
        query = query.options(defer(TestCase.details_json), defer(TestCase.dedupe_hash))
    rows = db.scalars(query.order_by(TestCase.created_at.desc())).all()
    latest_by_case: dict[str, Execution] = {}
    for run in db.scalars(select(Execution).where(Execution.project_id == project_id).order_by(Execution.executed_at.desc())).all():
        if run.test_case_id not in latest_by_case:
            latest_by_case[run.test_case_id] = run
    if not compact:
        return [testcase_out(item, latest_by_case.get(item.id)) for item in rows]
    requirements = {item.id: item for item in db.scalars(select(Requirement).where(Requirement.project_id == project_id)).all()}
    return [testcase_compact(item, requirements.get(item.requirement_id) if item.requirement_id else None, latest_by_case.get(item.id)) for item in rows]


@app.get("/projects/{project_id}/test-cases/{test_case_id}", response_model=TestCaseOut)
def get_test_case(project_id: str, test_case_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    item = db.scalar(select(TestCase).where(TestCase.id == test_case_id, TestCase.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    latest = db.scalars(select(Execution).where(Execution.project_id == project_id, Execution.test_case_id == item.id).order_by(Execution.executed_at.desc())).first()
    return testcase_out(item, latest)


@app.post("/projects/{project_id}/requirements/bulk")
def bulk_decide_requirements(project_id: str, payload: BulkDecisionIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    rows = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.id.in_(payload.ids))).all()
    updated = 0
    for item in rows:
        item.approval_status = payload.approval_status
        if payload.approval_status == "approved":
            item.provenance = "confirmed"
        linked_cases = db.scalars(select(TestCase).where(TestCase.requirement_id == item.id)).all()
        if payload.approval_status == "rejected":
            for case in linked_cases:
                case.approval_status = "rejected"
        elif payload.approval_status != "approved":
            for case in linked_cases:
                if case.approval_status == "approved":
                    case.approval_status = "pending"
        updated += 1
    record_event(db, project_id=project_id, action="requirements.bulk_reviewed", entity_type="requirement", details={"count": updated, "approval_status": payload.approval_status})
    db.commit()
    return {"updated": updated, "approval_status": payload.approval_status}


@app.post("/projects/{project_id}/test-cases/bulk")
def bulk_decide_test_cases(project_id: str, payload: BulkDecisionIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    rows = db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.id.in_(payload.ids))).all()
    req_status = {req.id: req.approval_status for req in db.scalars(select(Requirement).where(Requirement.project_id == project_id)).all()}
    updated = 0
    skipped = 0
    for item in rows:
        if payload.approval_status == "approved" and item.requirement_id and req_status.get(item.requirement_id) != "approved":
            skipped += 1
            continue
        item.approval_status = payload.approval_status
        item.status = "Reviewed" if payload.approval_status == "approved" else "Generated"
        if payload.approval_status == "approved":
            enrich_case(db, item, force=False)
        updated += 1
    record_event(db, project_id=project_id, action="test_cases.bulk_reviewed", entity_type="test_case", details={"count": updated, "skipped": skipped, "approval_status": payload.approval_status})
    db.commit()
    return {"updated": updated, "skipped": skipped, "approval_status": payload.approval_status}


@app.post("/projects/{project_id}/test-cases/{test_case_id}/manual-run", response_model=ExecutionOut, status_code=201)
def record_manual_run(project_id: str, test_case_id: str, payload: ManualRunRequest, db: Session = Depends(get_db)):
    get_project(db, project_id)
    case = db.scalar(select(TestCase).where(TestCase.id == test_case_id, TestCase.project_id == project_id))
    if case is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    if case.approval_status != "approved":
        raise HTTPException(status_code=403, detail="Approve this test case before recording a run")
    env = db.scalar(select(Environment).where(Environment.id == payload.environment_id, Environment.project_id == project_id))
    if env is None:
        raise HTTPException(status_code=404, detail="Environment not found")
    if env.name.strip().lower() in PRODUCTION_NAMES or env.is_read_only:
        raise HTTPException(status_code=403, detail="Production and read-only environments cannot be executed")
    notes = payload.notes.strip()
    if payload.status in ("FAIL", "BLOCKED") and not notes:
        raise HTTPException(status_code=422, detail="Add a note saying what went wrong before marking Failed or Blocked")
    execution_id = str(uuid4())
    evidence_dir = (PROJECTS_ROOT / project_id / "evidence").resolve()
    evidence_dir.mkdir(parents=True, exist_ok=True)
    log_path = evidence_dir / f"manual-{execution_id}.log"
    log_text = f"Manual execution\nResult: {payload.status}\nEnvironment: {env.name}\nNotes: {notes or 'None'}\n"
    log_hash = write_immutable(log_path, log_text.encode("utf-8"))
    execution = Execution(
        id=execution_id, project_id=project_id, test_case_id=case.id, environment_id=env.id,
        status=payload.status, logs=log_text, screenshot_path=None, db_check_result="manual_execution",
    )
    db.add(execution)
    db.flush()
    evidence = EvidenceItem(
        id=str(uuid4()), project_id=project_id, execution_id=execution.id,
        kind="manual_note", file_path=str(log_path), content_sha256=log_hash,
    )
    db.add(evidence)
    record_event(db, project_id=project_id, action="test_case.manual_executed", entity_type="execution", entity_id=execution.id, details={"test_case_id": case.id, "environment": env.name, "status": payload.status})
    db.commit()
    db.refresh(execution)
    db.refresh(evidence)
    return {
        "id": execution.id, "project_id": execution.project_id, "test_case_id": execution.test_case_id,
        "environment_id": execution.environment_id, "status": execution.status, "logs": execution.logs,
        "screenshot_path": execution.screenshot_path, "db_check_result": execution.db_check_result,
        "executed_at": execution.executed_at, "evidence": [evidence],
    }


@app.get("/projects/{project_id}/validation")
def project_validation(project_id: str, brief: bool = False, checks: bool = False, db: Session = Depends(get_db)):
    get_project(db, project_id)
    report = validate_project(db, project_id, include_traces=not brief, include_checks=checks)
    if brief:
        report.pop("traceability", None)
    return report


@app.get("/projects/{project_id}/qa/status")
def project_qa_status(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    return qa_status(db, project_id)


@app.post("/projects/{project_id}/qa/run")
def project_qa_run(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    return run_qa(db, project_id)


@app.post("/projects/{project_id}/sources/{source_id}/revalidate")
def revalidate_source(project_id: str, source_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    source = _get_project_source(db, project_id, source_id)
    extracted = extract_source_text(source)
    existing_rows = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.source_id == source.id)).all()
    existing = {item.rule_text.split("[Paragraph", 1)[0].strip().casefold() for item in existing_rows}
    added = 0
    for rule_text, page_ref in requirement_candidates(extracted):
        if rule_text.strip().casefold() in existing:
            continue
        existing.add(rule_text.strip().casefold())
        db.add(Requirement(
            id=str(uuid4()), project_id=project_id, source_id=source.id,
            page_ref=page_ref, rule_text=rule_text, actors_json=json.dumps(extract_actors(rule_text)), category="functional",
            provenance="imported", confidence=None, approval_status="pending",
        ))
        added += 1
    ensure_analysis(db, project_id, source, extracted)
    cleaned = 0
    source_requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.source_id == source.id)).all()
    for item in source_requirements:
        if "[Paragraph" in item.rule_text:
            item.rule_text = item.rule_text.split("[Paragraph", 1)[0].strip()
            cleaned += 1
    repaired = repair_requirement_refs(source_requirements, extracted)
    repair_requirement_actors(source_requirements)
    enrich_project_cases(db, project_id, approved_only=False, force=False)
    record_event(db, project_id=project_id, action="source.revalidated", entity_type="source", entity_id=source.id, details={"added_requirements": added, "cleaned_citations": cleaned, "repaired_refs": repaired})
    db.commit()
    report = validate_project(db, project_id, include_checks=True)
    report["added_requirements"] = added
    report["cleaned_citations"] = cleaned
    report["repaired_refs"] = repaired
    return report


@app.post("/projects/{project_id}/test-cases/enrich")
def enrich_test_cases(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    updated = enrich_project_cases(db, project_id, approved_only=False, force=True)
    record_event(db, project_id=project_id, action="test_cases.enriched", entity_type="project", entity_id=project_id, details={"updated": updated})
    db.commit()
    return {"updated": updated, "validation": validate_project(db, project_id)}


@app.post("/projects/{project_id}/test-cases/rewrite")
def rewrite_project_test_cases(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    result = rewrite_test_cases(db, project_id)
    db.commit()
    return result


@app.get("/projects/{project_id}/export.xlsx")
def export_project_xlsx(project_id: str, db: Session = Depends(get_db)):
    project = get_project(db, project_id)
    enrich_project_cases(db, project_id, approved_only=False, force=False)
    db.commit()
    payload = export_workbook(db, project_id)
    filename = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in project.name).strip("-") or "pios"
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}-scenarios-test-cases.xlsx"'},
    )


@app.patch("/projects/{project_id}/test-cases/{test_case_id}", response_model=TestCaseOut)
def approve_test_case(project_id: str, test_case_id: str, payload: TestCaseApproval, db: Session = Depends(get_db)):
    item = db.scalar(select(TestCase).where(TestCase.id == test_case_id, TestCase.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    content_changed = False
    if payload.title is not None:
        item.title = payload.title.strip()
        content_changed = True
    if payload.scenario_type is not None:
        item.scenario_type = payload.scenario_type.strip()
        content_changed = True
    if payload.steps is not None:
        steps = [step.strip() for step in payload.steps if step.strip()]
        if not steps:
            raise HTTPException(status_code=422, detail="A scenario needs at least one step")
        item.steps_json = json.dumps(steps)
        content_changed = True
    if payload.expected_result is not None:
        item.expected_result = payload.expected_result.strip()
        content_changed = True
    if payload.live_plan is not None:
        try:
            plan = parse_plan(payload.live_plan)
        except LivePlanError as exc:
            raise HTTPException(status_code=422, detail=f"Live plan: {exc}") from exc
        details = json.loads(item.details_json or "{}")
        details["live"] = plan.model_dump()
        item.details_json = json.dumps(details, ensure_ascii=False)
        content_changed = True
    if content_changed:
        item.approval_status = "pending"
        item.status = "Generated"
        fingerprint = hashlib.sha256((item.scenario_type + "|" + item.title.casefold() + "|" + "|".join(json.loads(item.steps_json)).casefold()).encode()).hexdigest()
        item.dedupe_hash = fingerprint
        record_event(db, project_id=project_id, action="test_case.edited", entity_type="test_case", entity_id=item.id, details={"approval_status": "pending"})
    if payload.approval_status is not None:
        if payload.approval_status == "approved" and item.requirement_id:
            requirement = get_requirement(db, project_id, item.requirement_id)
            if requirement.approval_status != "approved":
                raise HTTPException(status_code=409, detail="Approve the related requirement before approving this scenario")
        item.approval_status = payload.approval_status
        item.status = "Reviewed" if payload.approval_status == "approved" else "Generated"
        if payload.approval_status == "approved":
            enrich_case(db, item, force=False)
        record_event(db, project_id=project_id, action="test_case.reviewed", entity_type="test_case", entity_id=item.id, details={"approval_status": payload.approval_status})
    if not content_changed and payload.approval_status is None:
        raise HTTPException(status_code=422, detail="Provide scenario text or an approval status")
    db.commit()
    db.refresh(item)
    return testcase_out(item)


def readonly_database_check(path_value: str | None) -> str:
    if not path_value:
        return "not_configured"
    path = Path(path_value).expanduser().resolve()
    if not path.is_file():
        return "not_available"
    try:
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=2)
        try:
            rows = connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
            return json.dumps({"mode": "read-only", "tables": [row[0] for row in rows]})
        finally:
            connection.close()
    except sqlite3.Error:
        return "read_only_check_failed"


@app.post("/projects/{project_id}/test-cases/{test_case_id}/run", response_model=ExecutionOut, status_code=201)
def run_test_case(project_id: str, test_case_id: str, payload: TestRunRequest, db: Session = Depends(get_db)):
    project = get_project(db, project_id)
    case = db.scalar(select(TestCase).where(TestCase.id == test_case_id, TestCase.project_id == project_id))
    if case is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    env = db.scalar(select(Environment).where(Environment.id == payload.environment_id, Environment.project_id == project_id))
    if env is None:
        raise HTTPException(status_code=404, detail="Environment not found")
    if env.name.strip().lower() in PRODUCTION_NAMES or env.is_read_only:
        raise HTTPException(status_code=403, detail="Production and read-only environments cannot be executed")
    if not env.is_allowlisted or not env.base_url:
        raise HTTPException(status_code=403, detail="Set a URL and explicitly allowlist this environment first")
    if case.approval_status != "approved" or case.status not in {"Reviewed", "Automated"}:
        raise HTTPException(status_code=403, detail="Review and approve this test case before running it")
    if case.eligibility != "AUTO":
        raise HTTPException(status_code=422, detail="This test case requires manual execution")
    parsed = urlparse(env.base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(status_code=422, detail="Environment URL is invalid")
    project_root = (PROJECTS_ROOT / project_id).resolve()
    scripts_dir, evidence_dir = project_root / "scripts", project_root / "evidence"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    script_id = str(uuid4())
    script_path = scripts_dir / f"safe-smoke-{script_id}.cjs"
    runner_source = Path(__file__).with_name("safe_playwright_runner.cjs").read_bytes()
    try:
        write_immutable(script_path, runner_source)
    except FileExistsError:
        raise HTTPException(status_code=409, detail="Could not allocate a unique runner script")
    case.script_path = str(script_path)
    execution_id = str(uuid4())
    screenshot_path = evidence_dir / f"{execution_id}.png"
    log_path = evidence_dir / f"{execution_id}.log"
    command = ["node", str(script_path)]
    environment = os.environ.copy()
    environment.update({
        "QA_OS_TARGET_URL": env.base_url,
        "QA_OS_SCREENSHOT_PATH": str(screenshot_path),
        "QA_OS_NODE_MODULES": str(Path(__file__).resolve().parents[3] / "apps" / "web" / "node_modules"),
        "PLAYWRIGHT_BROWSERS_PATH": str(Path(__file__).resolve().parents[3] / ".playwright-browsers"),
    })
    try:
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=environment, check=False)
        logs = ((completed.stdout or "") + (completed.stderr or "")).strip()
        status = "PASS" if completed.returncode == 0 and screenshot_path.is_file() else "FAIL"
    except (OSError, subprocess.TimeoutExpired) as error:
        logs = f"Runner error: {type(error).__name__}"
        status = "BLOCKED"
    try:
        log_hash = write_immutable(log_path, (logs or "No runner output").encode())
    except FileExistsError:
        raise HTTPException(status_code=409, detail="Could not allocate immutable evidence files")
    screenshot_hash = None
    if screenshot_path.is_file():
        screenshot_hash = sha256_bytes(screenshot_path.read_bytes())
        try:
            screenshot_path.chmod(0o444)
        except OSError:
            pass
    db_result = readonly_database_check(env.sqlite_db_path)
    execution = Execution(
        id=execution_id, project_id=project_id, test_case_id=case.id,
        environment_id=env.id, status=status, logs=logs, screenshot_path=str(screenshot_path) if screenshot_hash else None,
        db_check_result=db_result, executed_at=datetime.now(timezone.utc),
    )
    db.add(execution)
    db.flush()
    db.add(EvidenceItem(id=str(uuid4()), project_id=project_id, execution_id=execution_id, kind="log", file_path=str(log_path), content_sha256=log_hash))
    if screenshot_hash:
        db.add(EvidenceItem(id=str(uuid4()), project_id=project_id, execution_id=execution_id, kind="screenshot", file_path=str(screenshot_path), content_sha256=screenshot_hash))
    db.add(EvidenceItem(id=str(uuid4()), project_id=project_id, execution_id=execution_id, kind="database_check", file_path=None, content_sha256=hashlib.sha256(db_result.encode()).hexdigest()))
    record_event(db, project_id=project_id, action="test_case.executed", entity_type="execution", entity_id=execution_id, details={"status": status, "environment": env.name})
    db.commit()
    db.refresh(execution)
    return execution_out(db, execution)


def _credential_environment(db: Session, project_id: str) -> dict[str, str]:
    """Logins for approved scripts as PIOS_USER_<NAME> / PIOS_PASS_<NAME>. Passed to the runner only; never logged or written to disk."""
    env: dict[str, str] = {}
    for name in _credential_names(db, project_id):
        try:
            secret = retrieve_credential(project_id, name)
        except Exception:
            continue
        if not secret:
            continue
        key = re.sub(r"[^A-Z0-9]+", "_", name.upper())
        env[f"PIOS_USER_{key}"] = str(secret.get("username", ""))
        env[f"PIOS_PASS_{key}"] = str(secret.get("secret", ""))
    return env


@app.post("/projects/{project_id}/test-cases/{test_case_id}/automation-run", response_model=ExecutionOut, status_code=201)
def run_automated_test_case(project_id: str, test_case_id: str, payload: TestRunRequest, db: Session = Depends(get_db)):
    """Runs the APPROVED Playwright script for one test case and records the result with evidence."""
    get_project(db, project_id)
    case = db.scalar(select(TestCase).where(TestCase.id == test_case_id, TestCase.project_id == project_id))
    if case is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    env = db.scalar(select(Environment).where(Environment.id == payload.environment_id, Environment.project_id == project_id))
    if env is None:
        raise HTTPException(status_code=404, detail="Environment not found")
    if env.name.strip().lower() in PRODUCTION_NAMES or env.is_read_only:
        raise HTTPException(status_code=403, detail="Production and read-only environments cannot be executed")
    if not env.is_allowlisted or not env.base_url:
        raise HTTPException(status_code=403, detail="Set a URL and explicitly allowlist this environment first")
    parsed = urlparse(env.base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(status_code=422, detail="Environment URL is invalid")
    if case.approval_status != "approved":
        raise HTTPException(status_code=403, detail="Approve this test case before running it")
    finding = approved_script(db, project_id, case.id)
    if finding is None:
        raise HTTPException(status_code=422, detail="No approved automation script for this test case. Approve one under QA Agents → Automation Engineer first.")
    file_name = json.loads(finding.payload_json or "{}").get("file_name", "")
    drafts_dir = (PROJECTS_ROOT / project_id / "automation" / "drafts").resolve()
    spec_path = (drafts_dir / file_name).resolve()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,80}\.spec\.ts", file_name) or not spec_path.is_relative_to(drafts_dir) or not spec_path.is_file():
        raise HTTPException(status_code=422, detail="The approved script file is missing. Run the Automation Engineer again.")

    project_root = (PROJECTS_ROOT / project_id).resolve()
    evidence_dir = project_root / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    execution_id = str(uuid4())
    outcome = run_automation_script(
        project_root / "automation" / "runs" / execution_id, spec_path, env.base_url, env.name, file_name, _credential_environment(db, project_id),
    )
    log_path = evidence_dir / f"automated-{execution_id}.log"
    try:
        log_hash = write_immutable(log_path, outcome.logs.encode("utf-8"))
    except FileExistsError:
        raise HTTPException(status_code=409, detail="Could not allocate immutable evidence files")
    screenshot_path = None
    screenshot_hash = None
    if outcome.screenshot_path is not None:
        target = evidence_dir / f"{execution_id}.png"
        shutil.copy2(outcome.screenshot_path, target)
        screenshot_hash = sha256_bytes(target.read_bytes())
        screenshot_path = str(target)
        try:
            target.chmod(0o444)
        except OSError:
            pass
    execution = Execution(
        id=execution_id, project_id=project_id, test_case_id=case.id, environment_id=env.id,
        status=outcome.status, logs=outcome.logs, screenshot_path=screenshot_path,
        db_check_result="automation_run", executed_at=datetime.now(timezone.utc),
    )
    db.add(execution)
    db.flush()
    db.add(EvidenceItem(id=str(uuid4()), project_id=project_id, execution_id=execution_id, kind="log", file_path=str(log_path), content_sha256=log_hash))
    if screenshot_hash:
        db.add(EvidenceItem(id=str(uuid4()), project_id=project_id, execution_id=execution_id, kind="screenshot", file_path=screenshot_path, content_sha256=screenshot_hash))
    record_event(db, project_id=project_id, action="test_case.automated_run", entity_type="execution", entity_id=execution_id, details={"status": outcome.status, "environment": env.name, "script": file_name})
    db.commit()
    db.refresh(execution)
    return execution_out(db, execution)


@app.post("/projects/{project_id}/live-run", response_model=list[ExecutionOut], status_code=201)
def run_live_checks(project_id: str, payload: LiveRunRequest, db: Session = Depends(get_db)):
    """Runs each selected test case's approved live plan (read-only) and records one execution per case with evidence."""
    env = _runnable_environment(db, project_id, payload.environment_id)

    ordered_ids = list(dict.fromkeys(payload.test_case_ids))
    cases = {c.id: c for c in db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.id.in_(ordered_ids))).all()}
    plans = {}
    for case_id in ordered_ids:
        case = cases.get(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Test case not found")
        if case.approval_status != "approved":
            raise HTTPException(status_code=403, detail=f"Approve '{case.title}' before running it")
        try:
            plan = plan_from_details(json.loads(case.details_json or "{}"))
        except LivePlanError as exc:
            raise HTTPException(status_code=422, detail=f"'{case.title}' has an invalid live plan: {exc}") from exc
        if plan is None:
            raise HTTPException(status_code=422, detail=f"'{case.title}' has no live plan. Add screens to its live plan and approve it first.")
        plans[case_id] = plan

    _require_test_writes(env, list(plans.values()))
    credentials = _credential_environment(db, project_id) if any(p.login_role for p in plans.values()) else {}
    profile = _load_profile(db, project_id)
    project_root = (PROJECTS_ROOT / project_id).resolve()
    evidence_dir = project_root / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    try:
        RUNS.start(project_id, "live")
    except AlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    execution_ids: list[str] = []
    ended, detail = "failed", "The Live QA run stopped with an error."
    try:
        for case_id in ordered_ids:
            if RUNS.stop_requested(project_id, "live"):
                break
            execution_id = _record_live_case(db, project_id, env, cases[case_id], plans[case_id], credentials, profile,
                                             project_root, evidence_dir)
            execution_ids.append(execution_id)
        if RUNS.stop_requested(project_id, "live"):
            forced = any("so the run was ended mid-step" in (db.get(Execution, item).logs or "") for item in execution_ids)
            ended = "force_stopped" if forced else "stopped"
            detail = f"Stopped by user after {len(execution_ids)} of {len(ordered_ids)} test case(s); the rest were not run."
        else:
            ended, detail = "finished", f"Ran {len(execution_ids)} test case(s)."
    finally:
        RUNS.finish(project_id, "live", ended, detail)
    return [execution_out(db, db.get(Execution, execution_id)) for execution_id in execution_ids]


def _runnable_environment(db: Session, project_id: str, environment_id: str) -> Environment:
    """The only checks that let PIOS run anything against a website: allowlisted, not production, not read-only, valid URL."""
    get_project(db, project_id)
    env = db.scalar(select(Environment).where(Environment.id == environment_id, Environment.project_id == project_id))
    if env is None:
        raise HTTPException(status_code=404, detail="Environment not found")
    if env.name.strip().lower() in PRODUCTION_NAMES or env.is_read_only:
        raise HTTPException(status_code=403, detail="Production and read-only environments cannot be executed")
    if not env.is_allowlisted or not env.base_url:
        raise HTTPException(status_code=403, detail="Set a URL and explicitly allowlist this environment first")
    parsed = urlparse(env.base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(status_code=422, detail="Environment URL is invalid")
    return env


def _require_test_writes(env: Environment, plans: list) -> None:
    """A plan with a step that writes data runs only on an environment marked as a test-data sandbox."""
    if any(plan.mode == "full" and any(step.writes_data for step in plan.steps) for plan in plans) and not env.allows_test_writes:
        raise HTTPException(
            status_code=403,
            detail=f"{env.name} is not marked as a test-data sandbox. In Settings, turn on 'May create QA-TEST records' "
                   "for this environment before running steps that write data.",
        )


class ScenarioDraftIn(BaseModel):
    description: str = Field(min_length=10, max_length=4000)
    title: str | None = Field(default=None, max_length=120)
    # Chosen by the person from saved logins; the model never sets sign-in.
    login_role: str | None = Field(default=None, max_length=40)
    # What "done correctly" looks like, in the person's words. Quoted text becomes a screen check.
    outcome: str | None = Field(default=None, max_length=1000)


class ScenarioFromCaseIn(BaseModel):
    login_role: str | None = Field(default=None, max_length=40)


class ScenarioLinkIn(BaseModel):
    test_case_id: str | None = Field(default=None, max_length=64)


class ScenarioRepairIn(BaseModel):
    missing: str = Field(min_length=1, max_length=200)
    replacement: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(button|field)$")


class FlowScheduleIn(BaseModel):
    enabled: bool = False
    environment_id: str | None = Field(default=None, max_length=64)
    plan_ids: list[str] = Field(default_factory=list, max_length=20)
    every_hours: int = Field(default=24, ge=1, le=168)
    review_usability: bool = True


class ScenarioTextIn(BaseModel):
    text: str = Field(min_length=5, max_length=8000)


class ScenarioParseTextIn(BaseModel):
    text: str = Field(min_length=5, max_length=8000)
    title: str | None = Field(default=None, max_length=120)
    login_role: str | None = Field(default=None, max_length=40)


class ScenarioApproveIn(BaseModel):
    fingerprint: str = Field(min_length=64, max_length=64)
    confirm_data_changes: bool = False


class ScenarioRunIn(BaseModel):
    environment_id: str = Field(min_length=1, max_length=64)
    shared_record_name: str | None = Field(default=None, max_length=60)
    review_usability: bool = True


class ScenarioSuiteRunIn(BaseModel):
    environment_id: str = Field(min_length=1, max_length=64)
    plan_ids: list[str] = Field(min_length=1, max_length=20)
    shared_record_name: str | None = Field(default=None, max_length=60)
    review_usability: bool = True


SCENARIO_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _scenario_path(project_id: str, plan_id: str) -> Path:
    if not SCENARIO_ID.fullmatch(plan_id):
        raise HTTPException(status_code=404, detail="Scenario plan not found")
    return PROJECTS_ROOT / project_id / "scenario-plans" / f"{plan_id}.json"


def _load_scenario(project_id: str, plan_id: str) -> tuple[Path, dict, ScenarioPlan]:
    path = _scenario_path(project_id, plan_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Scenario plan not found")
    record = json.loads(path.read_text(encoding="utf-8"))
    try:
        plan = ScenarioPlan.model_validate(record["plan"])
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=f"Saved scenario plan is invalid: {exc.errors()[0]['msg']}") from exc
    return path, record, plan


def _save_scenario(path: Path, record: dict, plan: ScenarioPlan) -> None:
    record["plan"] = plan.model_dump(mode="json")
    record["updated_at"] = datetime.now(timezone.utc).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")


def _structured_steps(outcome, plan: ScenarioPlan) -> list[dict]:
    """Per-step check results for the report, with the modules each step touches (from the plan)."""
    modules = {step.name: step.modules for step in plan.steps}
    sources = {item.step: item.source for item in plan.expectations}
    return [{**step, "modules": modules.get(step.get("name"), []), "expectation_source": sources.get(step.get("name"))}
            for step in outcome.steps]


def _run_safety(env: Environment, plan: ScenarioPlan, outcome) -> dict:
    """What this run can show about safety: the environment settings checked before it started, and what the request guard counted."""
    return {
        "environment": env.name, "base_url": env.base_url, "allowlisted": env.is_allowlisted,
        "not_production": True, "sandbox": env.allows_test_writes,
        "plan_saves_data": any(step.writes_data for step in plan.steps),
        "network": outcome.network,
    }


def _outcome_lines(outcome: str) -> list[str]:
    """Quoted text in "done correctly" becomes a screen check; anything else is a question, never a guess."""
    if not outcome:
        return []
    quoted = [next(group for group in match if group) for match in re.findall(r'"([^"]+)"|“([^”]+)”|\'([^\']{2,})\'', outcome)]
    if quoted:
        return [f"Expect {text}" for text in quoted]
    return [f"Question: What does the screen show when this is done correctly: \"{outcome.strip()[:200]}\"? "
            "Add the exact text, a saved-data check or a calculation."]


def _grounded_draft(project_id: str, sentences: str | list[str], outcome: str, title: str | None, login_role: str | None,
                    source: str) -> tuple[dict, ScenarioPlan] | None:
    catalog = screen_catalog(PROJECTS_ROOT / project_id)
    grounding = ground_task(sentences, catalog, outcome=outcome or None, source=source)
    if not grounding.text:
        return None
    try:
        plan = parse_text_flow(grounding.text, title=title, login_role=login_role)
    except ScenarioPlanError:
        return None
    if not title:
        plan = ScenarioPlan.model_validate({**plan.model_dump(mode="json"), "title": _short_title(sentences)})
    record = {"source": "project_context", "grounding": {
        "matched": grounding.matched[:40], "notes": grounding.notes[:20], "screens_known": len(catalog),
    }}
    return record, plan


def _short_title(sentences: str | list[str]) -> str:
    text = sentences[0] if isinstance(sentences, list) and sentences else str(sentences)
    first = re.split(r"[\n.;]", text.strip())[0].strip()
    return (first[:1].upper() + first[1:])[:80] or "New flow"


def _save_new_draft(project_id: str, record: dict, plan: ScenarioPlan) -> dict:
    plan_id = str(uuid4())
    record = {"id": plan_id, "created_at": datetime.now(timezone.utc).isoformat(), **record}
    _save_scenario(_scenario_path(project_id, plan_id), record, plan)
    return _scenario_summary(plan_id, record, plan)


def _scenario_summary(plan_id: str, record: dict, plan: ScenarioPlan) -> dict:
    return {
        "id": plan_id, "title": plan.title, "source": record.get("source", "manual"),
        "status": plan.status, "created_at": record.get("created_at"), "updated_at": record.get("updated_at"),
        "login_role": plan.login_role, "demo_account": plan.demo_account, "mode": plan.mode,
        "steps": len(plan.steps), "expectations": len(plan.expectations),
        "pending_review": plan.pending_count(), "open_items": plan.open_items(),
        "writes_data": any(step.writes_data for step in plan.steps), "fingerprint": plan.fingerprint(),
        "approved_fingerprint": plan.approved_fingerprint,
        "test_case_id": record.get("test_case_id"),
    }


@app.post("/projects/{project_id}/scenario-plans/draft", status_code=201)
def draft_scenario_plan(project_id: str, payload: ScenarioDraftIn, db: Session = Depends(get_db)):
    """Turns a plain-language business flow into a draft plan with a local model. Nothing runs; a person reviews it."""
    get_project(db, project_id)
    description = payload.description.strip()
    outcome_text = (payload.outcome or "").strip()
    # Text already written as steps (Open / Click / Expect ...) is converted exactly, without a model.
    try:
        parsed = parse_text_flow("\n".join([description, *_outcome_lines(outcome_text)]), title=payload.title, login_role=payload.login_role)
    except ScenarioPlanError:
        parsed = None
    if parsed is not None:
        plan_id = str(uuid4())
        record = {"id": plan_id, "created_at": datetime.now(timezone.utc).isoformat(), "source": "text_parser"}
        _save_scenario(_scenario_path(project_id, plan_id), record, parsed)
        return _scenario_summary(plan_id, record, parsed)
    # Next: match the words to the screens, buttons, fields and choices the Explorer has seen. No model involved.
    grounded = _grounded_draft(project_id, description, outcome_text, payload.title, payload.login_role, "your task")
    if grounded is not None and grounded[0]["grounding"]["matched"]:
        return _save_new_draft(project_id, *grounded)
    try:
        raw_text, _meta = complete_local("ollama", draft_prompt(description + (f"\nDone correctly means: {outcome_text}" if outcome_text else "")))
    except (httpx.HTTPError, ValueError) as exc:
        if grounded is not None:
            return _save_new_draft(project_id, *grounded)
        raise HTTPException(status_code=503, detail="PIOS could not match this task to screens it has seen, and the local model (Ollama) is not reachable. "
                                                    "Run Explore on the app first, start Ollama, or write the steps as lines.") from exc
    try:
        plan = plan_from_model_output(parse_model_json(raw_text), description)
        chosen = {key: value.strip() for key, value in (("title", payload.title), ("login_role", payload.login_role)) if value and value.strip()}
        if chosen:
            plan = ScenarioPlan.model_validate({**plan.model_dump(mode="json"), **chosen})
    except ScenarioPlanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"].replace("Value error, ", "")) from exc
    plan_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    record = {"id": plan_id, "created_at": now, "source": "model"}
    path = _scenario_path(project_id, plan_id)
    _save_scenario(path, record, plan)
    return _scenario_summary(plan_id, record, plan)


@app.post("/projects/{project_id}/scenario-plans/parse-text", status_code=201)
def parse_text_scenario_plan(project_id: str, payload: ScenarioParseTextIn, db: Session = Depends(get_db)):
    """Converts a simple line-by-line user flow (Open / Click / Fill / Expect) into a draft plan with no LLM."""
    get_project(db, project_id)
    try:
        plan = parse_text_flow(payload.text, title=payload.title, login_role=payload.login_role)
    except ScenarioPlanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    plan_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    record = {"id": plan_id, "created_at": now, "source": "text_parser"}
    _save_scenario(_scenario_path(project_id, plan_id), record, plan)
    return _scenario_summary(plan_id, record, plan)


@app.post("/projects/{project_id}/scenario-plans/generate-from-project", status_code=201)
def generate_scenarios_from_project(project_id: str, db: Session = Depends(get_db)):
    """Auto-generates draft End-to-End Flows from the project's approved test cases that have live plans."""
    get_project(db, project_id)
    cases = db.scalars(
        select(TestCase).where(TestCase.project_id == project_id, TestCase.approval_status == "approved")
    ).all()
    if not cases:
        raise HTTPException(status_code=422, detail="No approved test cases in this project yet. Approve test cases first, or use Quick paste flow.")

    created: list[dict] = []
    skipped = 0
    for case in cases:
        if len(created) >= 10:
            break
        plan = _plan_from_live_case(case)
        if plan is None:
            skipped += 1
            continue
        plan_id = str(uuid4())
        now = datetime.now(timezone.utc).isoformat()
        record = {"id": plan_id, "created_at": now, "source": "project_cases", "test_case_id": case.id}
        _save_scenario(_scenario_path(project_id, plan_id), record, plan)
        created.append(_scenario_summary(plan_id, record, plan))

    if not created:
        raise HTTPException(status_code=422, detail="None of the approved test cases have a Live QA plan yet. Use 'Quick paste flow' to create flows in seconds.")
    return {"created": created, "skipped": skipped}


def _plan_from_live_case(case: TestCase) -> ScenarioPlan | None:
    """A draft flow from an approved test case that already has a Live QA plan; None when it has none."""
    live = json.loads(case.details_json or "{}").get("live")
    if not isinstance(live, dict) or not live.get("steps"):
        return None
    steps_out: list[dict] = []
    expectations_out: list[dict] = []
    data_changes: list[str] = []
    for idx, raw_step in enumerate(live.get("steps") or [], start=1):
        if not isinstance(raw_step, dict):
            continue
        step_name = str(raw_step.get("name") or f"Step {idx}")[:120]
        writes = bool(raw_step.get("writes_data"))
        if writes:
            data_changes.append(f"Step '{step_name}' writes QA-TEST data")
        steps_out.append({
            "name": step_name,
            "path": str(raw_step.get("path") or "/"),
            "purpose": f"From approved test case: {case.title}"[:300],
            "writes_data": writes,
            "actions": list(raw_step.get("actions") or []),
        })
        for kind, key, verb in (("screen_text", "expect_text", "Shows"), ("screen_hidden", "forbid_text", "Hides")):
            for text_val in raw_step.get(key) or []:
                expectations_out.append({
                    "id": f"check_{len(expectations_out) + 1}", "step": step_name, "kind": kind,
                    "text": str(text_val)[:200], "statement": f"{verb} '{text_val}'"[:300],
                    "source": "user", "source_ref": f"Test case: {case.title}"[:300], "status": "pending_review",
                })
    if not steps_out:
        return None
    any_writes = any(s["writes_data"] for s in steps_out)
    try:
        return ScenarioPlan.model_validate({
            "title": case.title[:120],
            "business_flow": (case.expected_result or case.title)[:2000],
            "mode": "full" if any_writes else "read_only",
            "record_prefix": "QA-TEST",
            "login_role": live.get("login_role"),
            "demo_account": live.get("demo_account"),
            "steps": steps_out,
            "expectations": expectations_out,
            "data_changes": data_changes,
            "status": "draft",
            "approved_fingerprint": None,
        })
    except ValidationError:
        return None

@app.get("/projects/{project_id}/scenario-plans/context")
def scenario_context(project_id: str, db: Session = Depends(get_db)):
    """What PIOS already knows that can start a flow: discovered screens, approved test cases and requirements, rules."""
    get_project(db, project_id)
    catalog = screen_catalog(PROJECTS_ROOT / project_id)
    cases = db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.approval_status == "approved")
                       .order_by(TestCase.created_at.desc()).limit(300)).all()
    requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.approval_status == "approved")
                              .order_by(Requirement.created_at.desc()).limit(300)).all()
    by_requirement: dict[str, list[str]] = {}
    for case in cases:
        if case.requirement_id:
            by_requirement.setdefault(case.requirement_id, []).append(case.id)
    return {
        "screens": catalog,
        "explored_at": max((screen["seen_at"] for screen in catalog), default=None),
        "test_cases": [{
            "id": case.id, "title": case.title, "expected_result": case.expected_result,
            "steps": case_sentences(case.steps_json)[:20], "requirement_id": case.requirement_id,
            "has_live_plan": isinstance(json.loads(case.details_json or "{}").get("live"), dict),
        } for case in cases],
        "requirements": [{"id": item.id, "text": item.rule_text[:400], "test_case_ids": by_requirement.get(item.id, [])}
                         for item in requirements],
        "rules": [{"name": rule.name, "description": rule.description, "has_source": bool(rule.source)}
                  for rule in _load_profile(db, project_id).rules],
    }


@app.get("/projects/{project_id}/scenario-plans/starters")
def scenario_starters(project_id: str, db: Session = Depends(get_db)):
    """Read-only starter flows built from the explored screen map. Nothing is saved until the person creates one."""
    get_project(db, project_id)
    catalog = screen_catalog(PROJECTS_ROOT / project_id)
    existing = {row.get("title") for row in _scenario_plan_rows(project_id) if not row.get("invalid")}
    return {
        "explored_at": max((screen["seen_at"] for screen in catalog), default=None),
        "screens": len(catalog),
        "starters": [{**item, "exists": item["title"] in existing} for item in starter_flows(catalog)],
    }


@app.post("/projects/{project_id}/scenario-plans/from-test-case/{test_case_id}", status_code=201)
def scenario_from_test_case(project_id: str, test_case_id: str, payload: ScenarioFromCaseIn, db: Session = Depends(get_db)):
    """A draft flow from one approved test case, linked to it so its runs count in execution history."""
    get_project(db, project_id)
    case = db.scalar(select(TestCase).where(TestCase.id == test_case_id, TestCase.project_id == project_id))
    if case is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    if case.approval_status != "approved":
        raise HTTPException(status_code=409, detail="Approve this test case first; flows start only from approved test cases.")
    login_role = (payload.login_role or "").strip() or None
    plan = _plan_from_live_case(case)
    if plan is not None:
        if login_role:
            plan = ScenarioPlan.model_validate({**plan.model_dump(mode="json"), "login_role": login_role, "demo_account": None})
        record = {"source": "project_cases"}
    else:
        grounded = _grounded_draft(project_id, case_sentences(case.steps_json) or [case.title], case.expected_result or "",
                                   case.title[:120], login_role, f"approved test case '{case.title[:60]}'")
        if grounded is None:
            raise HTTPException(status_code=422, detail="PIOS could not turn this test case's steps into a flow. Run Explore on the app "
                                                        "so PIOS knows its screens, or describe the task in New flow.")
        record, plan = grounded
    return _save_new_draft(project_id, {**record, "test_case_id": case.id}, plan)


@app.put("/projects/{project_id}/scenario-plans/{plan_id}/link")
def link_scenario_plan(project_id: str, plan_id: str, payload: ScenarioLinkIn, db: Session = Depends(get_db)):
    """Links a flow to a test case so each run is recorded as an execution of it (or removes the link)."""
    get_project(db, project_id)
    path, record, plan = _load_scenario(project_id, plan_id)
    if payload.test_case_id:
        case = db.scalar(select(TestCase).where(TestCase.id == payload.test_case_id, TestCase.project_id == project_id))
        if case is None:
            raise HTTPException(status_code=404, detail="Test case not found")
    record["test_case_id"] = payload.test_case_id or None
    _save_scenario(path, record, plan)
    return _scenario_summary(plan_id, record, plan)


@app.post("/projects/{project_id}/scenario-plans/{plan_id}/repair")
def repair_scenario_plan(project_id: str, plan_id: str, payload: ScenarioRepairIn, db: Session = Depends(get_db)):
    """Applies a control-name fix a person chose. An approved flow is never changed: the fix becomes a new draft."""
    get_project(db, project_id)
    path, record, plan = _load_scenario(project_id, plan_id)
    try:
        text = apply_repair(plan_to_text(plan), payload.missing, payload.replacement.strip(), payload.kind)
        fixed = parse_text_flow(text)
    except (ScenarioPlanError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if plan.status == "approved":
        summary = _save_new_draft(project_id, {"source": "repair", "repaired_from": plan_id,
                                               "test_case_id": record.get("test_case_id")}, fixed)
        return get_scenario_plan(project_id, summary["id"], db)
    record["edited_as_text"] = True
    _save_scenario(path, record, fixed)
    return get_scenario_plan(project_id, plan_id, db)


class FlowRecordIn(BaseModel):
    environment_id: str = Field(min_length=1, max_length=64)
    login_role: str | None = Field(default=None, max_length=40)
    title: str | None = Field(default=None, max_length=120)
    # Lets the app save while recording, only records carrying QA-TEST, only on a test-data sandbox environment.
    allow_test_writes: bool = False
    max_minutes: int = Field(default=15, ge=1, le=30)


def _recording_path(project_id: str, recording_id: str) -> Path:
    if not SCENARIO_ID.fullmatch(recording_id):
        raise HTTPException(status_code=404, detail="Recording not found")
    return PROJECTS_ROOT / project_id / "scenario-plans" / "recordings" / recording_id / "state.json"


def _write_recording_state(project_id: str, recording_id: str, state: dict) -> None:
    path = _recording_path(project_id, recording_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


@app.post("/projects/{project_id}/scenario-plans/record", status_code=202)
def start_flow_recording(project_id: str, payload: FlowRecordIn, db: Session = Depends(get_db)):
    """Opens a visible browser on the test site and records the person's clicks as a draft flow."""
    env = _runnable_environment(db, project_id, payload.environment_id)
    if payload.allow_test_writes and not env.allows_test_writes:
        raise HTTPException(status_code=403, detail=f"{env.name} is not marked 'May create QA-TEST records', so saving cannot be allowed while recording.")
    login_role = (payload.login_role or "").strip() or None
    credentials = _credential_environment(db, project_id) if login_role else {}
    api_origin = _load_profile(db, project_id).api_origin
    recording_id = str(uuid4())
    run_dir = (PROJECTS_ROOT / project_id / "scenario-plans" / "recordings" / recording_id).resolve()
    try:
        RUNS.start(project_id, "record", run_dir)
    except AlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    state = {"id": recording_id, "status": "recording", "environment": env.name, "started_at": datetime.now(timezone.utc).isoformat(),
             "allow_test_writes": payload.allow_test_writes, "login_role": login_role}
    _write_recording_state(project_id, recording_id, state)
    headless = os.environ.get("QA_OS_RECORD_HEADLESS") == "1"

    def work() -> None:
        ended, detail = "failed", "The recording stopped with an error."
        try:
            outcome = record_flow(run_dir, env.base_url, api_origin, payload.allow_test_writes, login_role, credentials,
                                  should_stop=lambda: RUNS.stop_requested(project_id, "record"), headless=headless,
                                  max_seconds=payload.max_minutes * 60,
                                  storage_state=_saved_session_for(project_id, env.id, login_role))
            final = {**state, "status": outcome.status.lower(), "message": outcome.message, "notes": outcome.notes,
                     "finished_at": datetime.now(timezone.utc).isoformat()}
            if outcome.status == "RECORDED":
                try:
                    plan = parse_text_flow(outcome.text, title=payload.title or f"Recorded flow {datetime.now().strftime('%d %b %H:%M')}",
                                           login_role=login_role)
                    summary = _save_new_draft(project_id, {"source": "recording", "grounding": {
                        "matched": [], "notes": outcome.notes, "screens_known": 0}}, plan)
                    final.update({"status": "recorded", "plan_id": summary["id"]})
                except ScenarioPlanError as exc:
                    final.update({"status": "blocked", "message": f"The recording could not be turned into steps: {exc}", "text": outcome.text})
            _write_recording_state(project_id, recording_id, final)
            ended, detail = "finished", outcome.message
        except Exception as exc:  # noqa: BLE001 - the state file must always say how the recording ended
            logger.exception("Flow recording failed")
            _write_recording_state(project_id, recording_id, {**state, "status": "blocked", "message": f"Recorder error: {type(exc).__name__}"})
        finally:
            RUNS.finish(project_id, "record", ended, detail)

    threading.Thread(target=work, name=f"record-{recording_id[:8]}", daemon=True).start()
    return state


@app.get("/projects/{project_id}/scenario-plans/record/{recording_id}")
def get_flow_recording(project_id: str, recording_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    path = _recording_path(project_id, recording_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Recording not found")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("status") == "recording" and not RUNS.status(project_id)["record"]["running"]:
        data = {**data, "status": "empty", "message": "Recording is no longer active (browser closed or server restarted)."}
    return data


@app.post("/projects/{project_id}/scenario-plans/record/stop")
def stop_flow_recording(project_id: str, db: Session = Depends(get_db)):
    """Ends the recording; what was done so far becomes the draft."""
    get_project(db, project_id)
    return {"stopping": RUNS.request_stop(project_id, "record")}


def _schedule_path(project_id: str) -> Path:
    return PROJECTS_ROOT / project_id / "flow-schedule.json"


def _load_schedule(project_id: str) -> dict:
    path = _schedule_path(project_id)
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_schedule(project_id: str, data: dict) -> None:
    path = _schedule_path(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _schedulable(project_id: str, plan_ids: list[str]) -> list[str]:
    """Why these flows cannot run unattended (empty when they can): only approved flows that never save data."""
    problems = []
    for plan_id in plan_ids:
        _path, _record, plan = _load_scenario(project_id, plan_id)
        if plan.status != "approved" or plan.approved_fingerprint != plan.fingerprint():
            problems.append(f"'{plan.title}' is not approved")
        elif any(step.writes_data for step in plan.steps):
            problems.append(f"'{plan.title}' saves data, and scheduled runs never save data")
    return problems


@app.get("/projects/{project_id}/scenario-plans/schedule")
def get_flow_schedule(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    data = {"enabled": False, "environment_id": None, "plan_ids": [], "every_hours": 24, "review_usability": True, **_load_schedule(project_id)}
    return {**data, "next_run_at": _next_run_at(data)}


@app.put("/projects/{project_id}/scenario-plans/schedule")
def save_flow_schedule(project_id: str, payload: FlowScheduleIn, db: Session = Depends(get_db)):
    """Re-runs approved read-only flows every N hours while PIOS is running. Flows that save data are refused."""
    get_project(db, project_id)
    if payload.enabled:
        if not payload.environment_id or not payload.plan_ids:
            raise HTTPException(status_code=422, detail="Choose an environment and at least one approved flow to schedule.")
        _runnable_environment(db, project_id, payload.environment_id)
        problems = _schedulable(project_id, payload.plan_ids)
        if problems:
            raise HTTPException(status_code=422, detail="Cannot schedule: " + "; ".join(problems) + ".")
    data = {**_load_schedule(project_id), **payload.model_dump()}
    _write_schedule(project_id, data)
    record_event(db, project_id=project_id, action="scenario.schedule_saved", entity_type="scenario_plan", entity_id=project_id,
                 details={"enabled": payload.enabled, "plan_ids": payload.plan_ids, "every_hours": payload.every_hours})
    db.commit()
    return get_flow_schedule(project_id, db)


def _next_run_at(data: dict) -> str | None:
    if not data.get("enabled"):
        return None
    last = data.get("last_run_at")
    if not last:
        return datetime.now(timezone.utc).isoformat()
    return (datetime.fromisoformat(last) + timedelta(hours=int(data.get("every_hours") or 24))).isoformat()


def run_due_schedules(now: datetime | None = None) -> list[str]:
    """Starts every enabled schedule that is due. Returns the project ids that ran. Called by the scheduler thread."""
    now = now or datetime.now(timezone.utc)
    ran = []
    for schedule_file in PROJECTS_ROOT.glob("*/flow-schedule.json") if PROJECTS_ROOT.is_dir() else []:
        project_id = schedule_file.parent.name
        data = _load_schedule(project_id)
        if not data.get("enabled") or (data.get("last_run_at") and datetime.fromisoformat(_next_run_at(data)) > now):
            continue
        with SessionFactory() as db:
            try:
                if db.get(Project, project_id) is None:
                    continue
                problems = _schedulable(project_id, data.get("plan_ids") or [])
                if problems:
                    raise HTTPException(status_code=409, detail="; ".join(problems))
                report = _run_suite(db, project_id, data["environment_id"], data["plan_ids"], None,
                                    bool(data.get("review_usability")), trigger="schedule")
                data.update({"last_run_id": report["run_id"], "last_result": report["result"], "last_error": None})
            except HTTPException as exc:
                if exc.status_code == 409 and "already" in str(exc.detail).lower():
                    continue  # another live run is active; try again on the next tick
                data.update({"last_error": str(exc.detail), "last_result": None})
            data["last_run_at"] = now.isoformat()
            _write_schedule(project_id, data)
            ran.append(project_id)
    return ran


def _flow_scheduler_loop(stop: threading.Event) -> None:
    while not stop.wait(60):
        try:
            run_due_schedules()
        except Exception:  # noqa: BLE001 - the scheduler must keep running; the error is logged
            logger.exception("Scheduled flow run failed")


def _previous_plan_report(project_id: str, plan_id: str) -> dict | None:
    """The latest earlier run of this flow, alone or inside a suite."""
    folder = PROJECTS_ROOT / project_id / "scenario-plans" / "runs"
    found: list[dict] = []
    for entry in folder.iterdir() if folder.is_dir() else []:
        for name in ("suite-report.json", "report.json"):
            path = entry / name
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                break
            items = [{**item, "run_id": data.get("run_id"), "finished_at": data.get("finished_at")} for item in data.get("runs") or []] \
                if name == "suite-report.json" else [data]
            found += [item for item in items if item.get("plan_id") == plan_id]
            break
    return max(found, key=lambda item: item.get("finished_at") or "", default=None)


def _record_flow_execution(db: Session, project_id: str, env: Environment, test_case_id: str | None, outcome,
                           run_dir: Path, run_id: str) -> str | None:
    """Stores a run of a flow linked to a test case as an execution of that case, with hashed log and screenshots."""
    if not test_case_id or db.scalar(select(TestCase.id).where(TestCase.id == test_case_id, TestCase.project_id == project_id)) is None:
        return None
    evidence_dir = (PROJECTS_ROOT / project_id / "evidence").resolve()
    evidence_dir.mkdir(parents=True, exist_ok=True)
    execution_id = str(uuid4())
    log_path = evidence_dir / f"flow-{execution_id}.log"
    log_hash = write_immutable(log_path, f"End-to-End Flow run {run_id}\n{outcome.logs}".encode("utf-8"))
    items: list[EvidenceItem] = []
    screenshot_path = None
    for number, (_label, shot, failed) in enumerate(outcome.screenshots, start=1):
        target = evidence_dir / f"flow-{execution_id}-{number}.png"
        shutil.copy2(shot, target)
        items.append(EvidenceItem(id=str(uuid4()), project_id=project_id, execution_id=execution_id, kind="screenshot",
                                  file_path=str(target), content_sha256=sha256_bytes(target.read_bytes())))
        if failed or screenshot_path is None:
            screenshot_path = str(target)
    db.add(Execution(id=execution_id, project_id=project_id, test_case_id=test_case_id, environment_id=env.id,
                     status=outcome.status, logs=outcome.logs, screenshot_path=screenshot_path,
                     db_check_result=f"flow_run:{run_id}", executed_at=datetime.now(timezone.utc)))
    db.flush()
    db.add(EvidenceItem(id=str(uuid4()), project_id=project_id, execution_id=execution_id, kind="log",
                        file_path=str(log_path), content_sha256=log_hash))
    db.add_all(items)
    record_event(db, project_id=project_id, action="test_case.flow_run", entity_type="execution", entity_id=execution_id,
                 details={"status": outcome.status, "environment": env.name, "flow_run_id": run_id})
    return execution_id


def _hidden_runs_path(project_id: str) -> Path:
    return PROJECTS_ROOT / project_id / "scenario-plans" / "hidden-runs.json"


def _hidden_runs(project_id: str) -> set[str]:
    try:
        return set(json.loads(_hidden_runs_path(project_id).read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, TypeError):
        return set()


def _all_scenario_runs(project_id: str) -> list[dict]:
    folder = PROJECTS_ROOT / project_id / "scenario-plans" / "runs"
    hidden = _hidden_runs(project_id)
    rows = []
    if folder.is_dir():
        for entry in folder.iterdir():
            if not entry.is_dir():
                continue
            for name in ("suite-report.json", "report.json"):
                path = entry / name
                if path.is_file():
                    try:
                        data = json.loads(path.read_text(encoding="utf-8"))
                        rows.append({**data, "hidden": data.get("run_id") in hidden})
                    except (OSError, json.JSONDecodeError):
                        pass
                    break
    return sorted(rows, key=lambda row: row.get("finished_at") or "", reverse=True)


def _scenario_plan_rows(project_id: str) -> list[dict]:
    folder = PROJECTS_ROOT / project_id / "scenario-plans"
    latest: dict[str, dict] = {}
    for run in _all_scenario_runs(project_id):
        for item in run.get("runs") or [run]:
            if item.get("plan_id") and item["plan_id"] not in latest:
                latest[item["plan_id"]] = {"run_id": run.get("run_id"), "result": item.get("result"), "finished_at": run.get("finished_at")}
    rows = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        plan_id = path.stem
        if not SCENARIO_ID.fullmatch(plan_id):
            continue
        try:
            _path, record, plan = _load_scenario(project_id, plan_id)
            rows.append({**_scenario_summary(plan_id, record, plan), "hidden": bool(record.get("hidden")), "last_run": latest.get(plan_id)})
        except HTTPException as exc:
            rows.append({"id": plan_id, "invalid": exc.detail})
    return sorted(rows, key=lambda row: row.get("created_at") or "", reverse=True)


def _flow_status(project_id: str) -> dict:
    """Latest result of each approved, visible end-to-end flow; feeds the Dashboard and Release readiness."""
    plans = [row for row in _scenario_plan_rows(project_id)
             if not row.get("invalid") and not row.get("hidden") and row.get("status") == "approved"]
    status = {"approved": len(plans), "passed": 0, "failed": 0, "not_verified": 0, "not_run": 0, "last_run_at": None, "attention": []}
    for row in plans:
        last = row.get("last_run")
        result = (last or {}).get("result")
        if not last:
            status["not_run"] += 1
            continue
        if last.get("finished_at") and (status["last_run_at"] is None or last["finished_at"] > status["last_run_at"]):
            status["last_run_at"] = last["finished_at"]
        if result == "PASS":
            status["passed"] += 1
            continue
        status["failed" if result in ("FAIL", "BLOCKED") else "not_verified"] += 1
        status["attention"].append({"plan_id": row["id"], "title": row["title"], "result": result,
                                    "run_id": last.get("run_id"), "finished_at": last.get("finished_at")})
    return status


@app.get("/projects/{project_id}/scenario-plans")
def list_scenario_plans(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    return _scenario_plan_rows(project_id)


@app.get("/projects/{project_id}/scenario-plans/runs")
def list_scenario_runs(project_id: str, db: Session = Depends(get_db)):
    """Recent runs, newest first. Hidden runs are included with `hidden: true`; the screen decides whether to show them."""
    get_project(db, project_id)
    return _all_scenario_runs(project_id)[:100]


class HideRunsIn(BaseModel):
    run_ids: list[str] = Field(min_length=1, max_length=200)
    hidden: bool = True


@app.post("/projects/{project_id}/scenario-plans/runs/hide")
def hide_scenario_runs(project_id: str, payload: HideRunsIn, db: Session = Depends(get_db)):
    """Hides runs from the Results list, or shows them again. Reports, screenshots and logs are never deleted."""
    get_project(db, project_id)
    if any(not SCENARIO_ID.fullmatch(run_id) for run_id in payload.run_ids):
        raise HTTPException(status_code=422, detail="Unknown run id")
    hidden = _hidden_runs(project_id)
    hidden = hidden | set(payload.run_ids) if payload.hidden else hidden - set(payload.run_ids)
    path = _hidden_runs_path(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(hidden)), encoding="utf-8")
    record_event(db, project_id=project_id, action="scenario.runs_hidden" if payload.hidden else "scenario.runs_shown",
                 entity_type="project", entity_id=project_id, details={"run_ids": payload.run_ids})
    db.commit()
    return {"hidden": sorted(hidden)}


class HidePlanIn(BaseModel):
    hidden: bool = True


@app.post("/projects/{project_id}/scenario-plans/{plan_id}/hide")
def hide_scenario_plan(project_id: str, plan_id: str, payload: HidePlanIn, db: Session = Depends(get_db)):
    """Hides a flow from Saved flows, or shows it again. The plan, its approval and its runs stay unchanged."""
    get_project(db, project_id)
    path, record, plan = _load_scenario(project_id, plan_id)
    record["hidden"] = payload.hidden
    _save_scenario(path, record, plan)
    record_event(db, project_id=project_id, action="scenario.hidden" if payload.hidden else "scenario.shown",
                 entity_type="scenario_plan", entity_id=plan_id, details={})
    db.commit()
    return {**_scenario_summary(plan_id, record, plan), "hidden": payload.hidden}


@app.post("/projects/{project_id}/scenario-plans/run-suite", status_code=201)
def run_scenario_suite(project_id: str, payload: ScenarioSuiteRunIn, db: Session = Depends(get_db)):
    """Runs multiple approved scenario plans in order (e.g. one per user role) with an optional shared QA-TEST record name."""
    return _run_suite(db, project_id, payload.environment_id, payload.plan_ids, payload.shared_record_name, payload.review_usability)


def _run_suite(db: Session, project_id: str, environment_id: str, plan_ids: list[str], shared_record_name: str | None,
               with_usability: bool, trigger: str = "person") -> dict:
    env = _runnable_environment(db, project_id, environment_id)
    shared_record = (shared_record_name or "").strip() or f"QA-TEST-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    prepared: list[tuple[str, dict, ScenarioPlan, object]] = []
    for plan_id in plan_ids:
        _path, record, plan = _load_scenario(project_id, plan_id)
        try:
            live = plan.to_live_plan(shared_record)
        except ScenarioPlanError as exc:
            raise HTTPException(status_code=409, detail=f"Plan '{plan.title}': {exc}") from exc
        prepared.append((plan_id, record, plan, live))
    _require_test_writes(env, [live for _pid, _record, _plan, live in prepared])

    needs_creds = any(live.login_role for _pid, _record, _plan, live in prepared)
    credentials = _credential_environment(db, project_id) if needs_creds else {}
    profile = _load_profile(db, project_id)
    run_id = str(uuid4())
    project_root = (PROJECTS_ROOT / project_id).resolve()
    suite_dir = project_root / "scenario-plans" / "runs" / run_id
    suite_dir.mkdir(parents=True, exist_ok=True)
    try:
        RUNS.start(project_id, "live")
    except AlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    results: list[dict] = []
    ended, detail = "failed", "The end-to-end suite stopped with an error."
    try:
        for index, (plan_id, record, plan, live) in enumerate(prepared, start=1):
            if RUNS.stop_requested(project_id, "live"):
                break
            step_sub = f"step-{index:02d}-{plan_id[:8]}"
            step_dir = suite_dir / step_sub
            step_dir.mkdir(parents=True, exist_ok=True)
            RUNS.set_dir(project_id, "live", step_dir)
            session = _saved_session_for(project_id, env.id, live.login_role, live.demo_account)
            outcome = run_live_plan(step_dir, env.base_url, env.name, live, credentials, profile,
                                    should_stop=lambda: RUNS.stop_requested(project_id, "live"), storage_state=session)
            steps = _structured_steps(outcome, plan)
            previous = _previous_plan_report(project_id, plan_id)
            execution_id = _record_flow_execution(db, project_id, env, record.get("test_case_id"), outcome, step_dir, run_id)
            item = {
                **({"usability": review_usability(live, steps)} if with_usability else {}),
                "index": index, "plan_id": plan_id, "plan_title": plan.title,
                "login_role": plan.login_role, "demo_account": plan.demo_account, "saved_sign_in": session is not None,
                "plan_fingerprint": plan.approved_fingerprint,
                "result": outcome.status,
                "screenshots": [{"label": label, "file": Path(shot).resolve().relative_to(suite_dir.resolve()).as_posix(), "failed_screen": failed}
                                for label, shot, failed in outcome.screenshots],
                "steps": steps,
                "repairs": repair_proposals(plan.steps, steps),
                "test_case_id": record.get("test_case_id"), "execution_id": execution_id,
                "safety": _run_safety(env, plan, outcome),
                "log": outcome.logs,
            }
            item["since_last_run"] = compare_runs(item, previous)
            results.append(item)
        stopped = RUNS.stop_requested(project_id, "live")
        if any("ended mid-step" in item["log"] for item in results):
            ended = "force_stopped"
        elif any("did not finish within" in item["log"] for item in results):
            ended = "timeout"
        else:
            ended = "stopped" if stopped else "finished"
        detail = f"Ran {len(results)} of {len(prepared)} flow(s); ended as {ended.replace('_', ' ')}."
    finally:
        RUNS.finish(project_id, "live", ended, detail)

    statuses = [item["result"] for item in results]
    if "FAIL" in statuses:
        overall = "FAIL"
    elif "BLOCKED" in statuses or len(results) < len(prepared):
        overall = "BLOCKED"
    elif "NOT_VERIFIED" in statuses:
        overall = "NOT_VERIFIED"
    else:
        overall = "PASS"

    report = {
        "run_id": run_id, "kind": "suite", "environment": env.name, "base_url": env.base_url,
        "shared_record_name": shared_record, "result": overall, "ended": ended, "detail": detail,
        "plans_requested": len(prepared), "plans_completed": len(results), "trigger": trigger,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "runs": results,
    }
    write_immutable(suite_dir / "suite-report.json", json.dumps(report, indent=2).encode("utf-8"))
    record_event(db, project_id=project_id, action="scenario.suite_run", entity_type="scenario_plan", entity_id=run_id,
                 details={"plan_ids": plan_ids, "shared_record_name": shared_record, "result": overall, "trigger": trigger})
    db.commit()
    return report


@app.get("/projects/{project_id}/scenario-plans/{plan_id}")
def get_scenario_plan(project_id: str, plan_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    _path, record, plan = _load_scenario(project_id, plan_id)
    try:
        text, text_note = plan_to_text(plan), None
    except ScenarioPlanError as exc:
        text, text_note = None, str(exc)
    return {**_scenario_summary(plan_id, record, plan), "plan": plan.model_dump(mode="json"), "text": text, "text_note": text_note,
            "grounding": record.get("grounding"), "repaired_from": record.get("repaired_from")}


@app.put("/projects/{project_id}/scenario-plans/{plan_id}/text")
def update_scenario_plan_text(project_id: str, plan_id: str, payload: ScenarioTextIn, db: Session = Depends(get_db)):
    """Replaces a draft's steps and checks with edited step lines. The result is a draft that needs approval again."""
    get_project(db, project_id)
    path, record, current = _load_scenario(project_id, plan_id)
    if current.status == "approved":
        raise HTTPException(status_code=409, detail="An approved plan cannot be edited, so the approval always matches what runs. Create a new plan instead.")
    try:
        plan = parse_text_flow(payload.text)
    except ScenarioPlanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record["edited_as_text"] = True
    _save_scenario(path, record, plan)
    return get_scenario_plan(project_id, plan_id, db)


@app.post("/projects/{project_id}/scenario-plans", status_code=201)
def create_scenario_plan(project_id: str, payload: dict, db: Session = Depends(get_db)):
    """A plan written by hand. Always starts as a draft: approval and expected-result review come later."""
    get_project(db, project_id)
    data = {**payload, "status": "draft", "approved_fingerprint": None}
    for item in data.get("expectations") or []:
        if isinstance(item, dict):
            item["status"] = "pending_review"
    try:
        plan = ScenarioPlan.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"].replace("Value error, ", "")) from exc
    plan_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    record = {"id": plan_id, "created_at": now, "source": "manual"}
    _save_scenario(_scenario_path(project_id, plan_id), record, plan)
    return _scenario_summary(plan_id, record, plan)


@app.put("/projects/{project_id}/scenario-plans/{plan_id}")
def update_scenario_plan(project_id: str, plan_id: str, payload: dict, db: Session = Depends(get_db)):
    get_project(db, project_id)
    path, record, current = _load_scenario(project_id, plan_id)
    if current.status == "approved":
        raise HTTPException(status_code=409, detail="An approved plan cannot be edited, so the approval always matches what runs. Create a new plan instead.")
    data = {**payload, "status": "draft", "approved_fingerprint": None}
    for item in data.get("expectations") or []:
        if isinstance(item, dict):
            item["status"] = "pending_review"
    try:
        plan = ScenarioPlan.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"].replace("Value error, ", "")) from exc
    _save_scenario(path, record, plan)
    return _scenario_summary(plan_id, record, plan)


@app.post("/projects/{project_id}/scenario-plans/{plan_id}/approve")
def approve_scenario_plan(project_id: str, plan_id: str, payload: ScenarioApproveIn, db: Session = Depends(get_db)):
    """A person approves the exact version they reviewed (its fingerprint). Changes after this need a new approval."""
    get_project(db, project_id)
    path, record, plan = _load_scenario(project_id, plan_id)
    try:
        plan.approve(payload.fingerprint, payload.confirm_data_changes)
    except ScenarioPlanError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _save_scenario(path, record, plan)
    record_event(db, project_id=project_id, action="scenario.approved", entity_type="scenario_plan", entity_id=plan_id,
                 details={"fingerprint": plan.approved_fingerprint})
    db.commit()
    return _scenario_summary(plan_id, record, plan)


@app.post("/projects/{project_id}/scenario-plans/{plan_id}/run", status_code=201)
def run_scenario_plan(project_id: str, plan_id: str, payload: ScenarioRunIn, db: Session = Depends(get_db)):
    """Runs an approved plan through the Live QA runner: same-origin only, write window per step, one run per project."""
    env = _runnable_environment(db, project_id, payload.environment_id)
    _path, record, plan = _load_scenario(project_id, plan_id)
    shared_record = (payload.shared_record_name or "").strip() or f"QA-TEST-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    try:
        live = plan.to_live_plan(shared_record)
    except ScenarioPlanError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _require_test_writes(env, [live])
    credentials = _credential_environment(db, project_id) if live.login_role else {}
    profile = _load_profile(db, project_id)
    run_id = str(uuid4())
    project_root = (PROJECTS_ROOT / project_id).resolve()
    run_dir = project_root / "scenario-plans" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        RUNS.start(project_id, "live")
    except AlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    ended, detail = "failed", "The scenario run stopped with an error."
    try:
        RUNS.set_dir(project_id, "live", run_dir)
        session = _saved_session_for(project_id, env.id, live.login_role, live.demo_account)
        outcome = run_live_plan(run_dir, env.base_url, env.name, live, credentials, profile,
                                should_stop=lambda: RUNS.stop_requested(project_id, "live"), storage_state=session)
        stopped = RUNS.stop_requested(project_id, "live")
        if "ended mid-step" in outcome.logs:
            ended = "force_stopped"
        elif "did not finish within" in outcome.logs:
            ended = "timeout"
        else:
            ended = "stopped" if stopped else "finished"
        detail = f"Scenario '{plan.title}' ended as {ended.replace('_', ' ')} with result {outcome.status}."
    finally:
        RUNS.finish(project_id, "live", ended, detail)
    steps = _structured_steps(outcome, plan)
    previous = _previous_plan_report(project_id, plan_id)
    execution_id = _record_flow_execution(db, project_id, env, record.get("test_case_id"), outcome, run_dir, run_id)
    report = {
        "run_id": run_id, "plan_id": plan_id, "plan_title": plan.title,
        "test_case_id": record.get("test_case_id"), "execution_id": execution_id,
        "repairs": repair_proposals(plan.steps, steps),
        "login_role": plan.login_role, "demo_account": plan.demo_account, "saved_sign_in": session is not None,
        "plan_fingerprint": plan.approved_fingerprint, "environment": env.name,
        "result": outcome.status, "ended": ended, "detail": detail, "shared_record_name": shared_record,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "screenshots": [{"label": label, "file": Path(shot).resolve().relative_to(run_dir.resolve()).as_posix(), "failed_screen": failed}
                        for label, shot, failed in outcome.screenshots],
        "steps": steps,
        **({"usability": review_usability(live, steps)} if payload.review_usability else {}),
        "safety": _run_safety(env, plan, outcome),
        "log": outcome.logs,
    }
    report["since_last_run"] = compare_runs(report, previous)
    write_immutable(run_dir / "report.json", json.dumps(report, indent=2).encode("utf-8"))
    record_event(db, project_id=project_id, action="scenario.run", entity_type="scenario_plan", entity_id=plan_id,
                 details={"run_id": run_id, "result": outcome.status})
    db.commit()
    return report


@app.get("/projects/{project_id}/scenario-plans/runs/{run_id}")
def get_scenario_run(project_id: str, run_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    if not SCENARIO_ID.fullmatch(run_id):
        raise HTTPException(status_code=404, detail="Scenario run not found")
    run_dir = PROJECTS_ROOT / project_id / "scenario-plans" / "runs" / run_id
    for name in ("suite-report.json", "report.json"):
        path = run_dir / name
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    raise HTTPException(status_code=404, detail="Scenario run not found")


@app.get("/projects/{project_id}/scenario-plans/runs/{run_id}/screenshots/{file_path:path}")
def get_scenario_run_screenshot(project_id: str, run_id: str, file_path: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    if not SCENARIO_ID.fullmatch(run_id):
        raise HTTPException(status_code=404, detail="Screenshot not found")
    run_dir = (PROJECTS_ROOT / project_id / "scenario-plans" / "runs" / run_id).resolve()
    target = (run_dir / file_path).resolve()
    if run_dir not in target.parents or target.suffix.lower() != ".png" or not target.is_file():
        raise HTTPException(status_code=404, detail="Screenshot not found")
    return FileResponse(target, media_type="image/png")


def _record_live_case(db: Session, project_id: str, env: Environment, case: TestCase, plan, credentials: dict,
                      profile: TestProfile, project_root: Path, evidence_dir: Path) -> str:
    """Runs one approved live plan and stores the execution with immutable log and screenshot evidence."""
    execution_id = str(uuid4())
    run_dir = project_root / "live" / "runs" / execution_id
    RUNS.set_dir(project_id, "live", run_dir)
    outcome = run_live_plan(run_dir, env.base_url, env.name, plan, credentials, profile,
                            should_stop=lambda: RUNS.stop_requested(project_id, "live"),
                            storage_state=_saved_session_for(project_id, env.id, plan.login_role, plan.demo_account))
    log_path = evidence_dir / f"live-{execution_id}.log"
    try:
        log_hash = write_immutable(log_path, outcome.logs.encode("utf-8"))
    except FileExistsError:
        raise HTTPException(status_code=409, detail="Could not allocate immutable evidence files")

    screenshot_path = None
    pending_evidence: list[EvidenceItem] = []
    for number, (label, shot, failed) in enumerate(outcome.screenshots, start=1):
        target = evidence_dir / f"{execution_id}-{number}.png"
        shutil.copy2(shot, target)
        shot_hash = sha256_bytes(target.read_bytes())
        try:
            target.chmod(0o444)
        except OSError:
            pass
        if failed and outcome.failing_screenshot is not None and shot == outcome.failing_screenshot:
            screenshot_path = str(target)
        pending_evidence.append(EvidenceItem(id=str(uuid4()), project_id=project_id, execution_id=execution_id, kind="screenshot", file_path=str(target), content_sha256=shot_hash))
    if screenshot_path is None and pending_evidence:
        screenshot_path = pending_evidence[-1].file_path

    execution = Execution(
        id=execution_id, project_id=project_id, test_case_id=case.id, environment_id=env.id,
        status=outcome.status, logs=outcome.logs, screenshot_path=screenshot_path,
        db_check_result="live_run", executed_at=datetime.now(timezone.utc),
    )
    db.add(execution)
    db.flush()
    db.add(EvidenceItem(id=str(uuid4()), project_id=project_id, execution_id=execution_id, kind="log", file_path=str(log_path), content_sha256=log_hash))
    db.add_all(pending_evidence)
    record_event(db, project_id=project_id, action="test_case.live_run", entity_type="execution", entity_id=execution_id, details={"status": outcome.status, "environment": env.name, "screens": len(plan.steps)})
    db.commit()
    return execution_id


def execution_out(db: Session, item: Execution) -> dict:
    evidence = db.scalars(select(EvidenceItem).where(EvidenceItem.execution_id == item.id)).all()
    return {
        "id": item.id, "project_id": item.project_id, "test_case_id": item.test_case_id,
        "environment_id": item.environment_id, "status": item.status, "logs": item.logs,
        "screenshot_path": item.screenshot_path, "db_check_result": item.db_check_result,
        "executed_at": item.executed_at, "evidence": [{"id": e.id, "kind": e.kind, "file_path": e.file_path, "content_sha256": e.content_sha256, "created_at": e.created_at} for e in evidence],
    }


@app.get("/projects/{project_id}/executions", response_model=list[ExecutionOut])
def list_executions(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    rows = db.scalars(select(Execution).where(Execution.project_id == project_id).order_by(Execution.executed_at.desc())).all()
    return [execution_out(db, item) for item in rows]


@app.get("/projects/{project_id}/evidence/{evidence_id}/file")
def download_evidence(project_id: str, evidence_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    evidence = db.get(EvidenceItem, evidence_id)
    if evidence is None or evidence.project_id != project_id or evidence.kind not in {"log", "screenshot"} or not evidence.file_path:
        raise HTTPException(status_code=404, detail="Evidence file not found")
    path = Path(evidence.file_path).resolve()
    expected_root = (PROJECTS_ROOT / project_id / "evidence").resolve()
    if not path.is_relative_to(expected_root) or not path.is_file():
        raise HTTPException(status_code=404, detail="Evidence file not found")
    media_type = "image/png" if evidence.kind == "screenshot" else "text/plain"
    return FileResponse(path, media_type=media_type, filename=path.name)


@app.post("/projects/{project_id}/agents/requirement/run")
def api_run_requirement_agent(project_id: str, payload: RequirementAgentRunIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        results = run_requirement_agent(db, project_id, payload.source_id, provider=payload.provider)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "agent_name": "requirement_agent",
        "provider": payload.provider,
        "units_run": len(results),
        "items_inserted": sum(r.items_inserted for r in results),
        "items_rejected": sum(r.items_rejected for r in results),
        "runs": [r.model_dump() for r in results],
    }


@app.post("/projects/{project_id}/agents/test-design/run")
def api_run_test_design_agent(project_id: str, payload: TestDesignAgentRunIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        results = run_test_design_agent(db, project_id, provider=payload.provider, rule_ids=payload.rule_ids)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {
        "agent_name": "test_design_agent",
        "provider": payload.provider,
        "batches_run": len(results),
        "items_inserted": sum(r.items_inserted for r in results),
        "items_rejected": sum(r.items_rejected for r in results),
        "runs": [r.model_dump() for r in results],
    }


@app.post("/projects/{project_id}/agents/quality/run")
def api_run_quality_agent(project_id: str, payload: TestDesignAgentRunIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        result = run_quality_agent(db, project_id, provider=payload.provider)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return result.model_dump()


@app.post("/projects/{project_id}/agents/release/run")
def api_run_release_agent(project_id: str, payload: TestDesignAgentRunIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        result = run_release_agent(db, project_id, provider=payload.provider)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return result.model_dump()


def _agent_batch_summary(agent_name: str, provider: str, results: list) -> dict:
    return {
        "agent_name": agent_name,
        "provider": provider,
        "runs_count": len(results),
        "items_inserted": sum(r.items_inserted for r in results),
        "items_rejected": sum(r.items_rejected for r in results),
        "message": "" if results else "Nothing new to work on.",
        "runs": [r.model_dump() for r in results],
    }


@app.get("/agents")
def api_agent_registry():
    return AGENT_REGISTRY


@app.get("/projects/{project_id}/automation/drafts/{file_name}")
def api_automation_draft(project_id: str, file_name: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,80}\.spec\.ts|pios-helpers\.ts", file_name):
        raise HTTPException(status_code=400, detail="Invalid draft file name")
    drafts_dir = (PROJECTS_ROOT / project_id / "automation" / "drafts").resolve()
    path = (drafts_dir / file_name).resolve()
    if not path.is_relative_to(drafts_dir) or not path.is_file():
        raise HTTPException(status_code=404, detail="Draft not found. Run the Automation Engineer again.")
    return Response(content=path.read_text(encoding="utf-8"), media_type="text/plain; charset=utf-8")


@app.post("/projects/{project_id}/agents/automation/run")
def api_run_automation_agent(project_id: str, payload: TestDesignAgentRunIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        results = run_automation_agent(db, project_id, provider=payload.provider, case_ids=payload.rule_ids)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _agent_batch_summary("automation_agent", payload.provider, results)


@app.post("/projects/{project_id}/agents/live-qa/run")
def api_run_live_qa_agent(project_id: str, payload: TestDesignAgentRunIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        results = run_live_qa_agent(db, project_id, provider=payload.provider, case_ids=payload.rule_ids)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _agent_batch_summary("live_qa_agent", payload.provider, results)


EXPLORE_RUN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
EXPLORE_FILE = re.compile(r"shot-\d{1,3}(-form|-mobile)?\.png")


def _project_module_links(db: Session, project_id: str) -> dict:
    """Module needs/feeds links from every analysed document in the project."""
    titles: list[str] = []
    for setting in db.scalars(select(ProjectSetting).where(
        ProjectSetting.project_id == project_id, ProjectSetting.name.like("source_analysis:%"),
    )):
        try:
            titles += [item.get("title", "") for item in json.loads(setting.value_json).get("dependencies", [])]
        except (json.JSONDecodeError, AttributeError):
            continue
    return parse_module_links(titles)
def _load_profile(db: Session, project_id: str) -> TestProfile:
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == PROFILE_SETTING))
    try:
        return parse_profile(json.loads(setting.value_json or "{}") if setting else {})
    except (ProfileError, json.JSONDecodeError):
        return TestProfile()


@app.get("/projects/{project_id}/test-profile")
def api_get_test_profile(project_id: str, db: Session = Depends(get_db)):
    """Product-specific test settings and business rules for this project."""
    get_project(db, project_id)
    return _load_profile(db, project_id).model_dump()


@app.put("/projects/{project_id}/test-profile")
def api_save_test_profile(project_id: str, payload: dict, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        profile = parse_profile(payload)
    except ProfileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    data = _store_profile(db, project_id, profile)
    db.commit()
    return data


def _store_profile(db: Session, project_id: str, profile: TestProfile) -> dict:
    data = profile.model_dump()
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == PROFILE_SETTING))
    if setting is None:
        db.add(ProjectSetting(id=str(uuid4()), project_id=project_id, name=PROFILE_SETTING, value_json=json.dumps(data)))
    else:
        setting.value_json = json.dumps(data)
    return data


class RequestRuleIn(BaseModel):
    # "POST /get-installations" as shown in a run report, or just the path.
    request: str = Field(min_length=1, max_length=220)
    decision: str = Field(pattern=r"^(read|ignore|clear)$")


@app.post("/projects/{project_id}/test-profile/request-rules")
def api_set_request_rule(project_id: str, payload: RequestRuleIn, db: Session = Depends(get_db)):
    """A person classifies a request PIOS blocked: it only reads data (let through), is not needed (stay blocked), or clear."""
    get_project(db, project_id)
    path = re.sub(r"^[A-Z]+\s+", "", payload.request.strip()).split("?", 1)[0]
    profile = _load_profile(db, project_id)
    read = [item for item in profile.read_requests if item != path]
    ignored = [item for item in profile.ignored_requests if item != path]
    if payload.decision == "read":
        read.append(path)
    elif payload.decision == "ignore":
        ignored.append(path)
    try:
        profile = parse_profile({**profile.model_dump(), "read_requests": read, "ignored_requests": ignored})
    except ProfileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _store_profile(db, project_id, profile)
    record_event(db, project_id=project_id, action=f"test_profile.request_{payload.decision}", entity_type="project",
                 entity_id=project_id, details={"path": path})
    db.commit()
    return {"path": path, "decision": payload.decision, "read_requests": profile.read_requests, "ignored_requests": profile.ignored_requests}


EXPLORE_SETTING = "explorer_config"
EXPLORE_STATE_SETTING = "explorer_state"
RUNS = RunRegistry()


@app.get("/projects/{project_id}/runs")
def api_run_status(project_id: str, db: Session = Depends(get_db)):
    """Whether an exploration or Live QA run is going for this project, and how the last one ended."""
    get_project(db, project_id)
    return RUNS.status(project_id)


@app.post("/projects/{project_id}/live-run/stop")
def api_stop_live_run(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    return {"stopping": RUNS.request_stop(project_id, "live")}


def _load_explore_state(db: Session, project_id: str, environment_id: str) -> dict:
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == EXPLORE_STATE_SETTING))
    if setting is None:
        return {"visited_paths": [], "remaining_queue": []}
    all_states = json.loads(setting.value_json or "{}")
    return all_states.get(environment_id) or {"visited_paths": [], "remaining_queue": []}


def _save_explore_state(db: Session, project_id: str, environment_id: str, visited_paths: list[str], remaining_queue: list[dict]) -> None:
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == EXPLORE_STATE_SETTING))
    all_states = json.loads(setting.value_json or "{}") if setting else {}
    all_states[environment_id] = {"visited_paths": visited_paths, "remaining_queue": remaining_queue}
    encoded = json.dumps(all_states)
    if setting is None:
        db.add(ProjectSetting(id=str(uuid4()), project_id=project_id, name=EXPLORE_STATE_SETTING, value_json=encoded))
    else:
        setting.value_json = encoded


def _save_explore_config(db: Session, project_id: str, data: dict) -> dict:
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == EXPLORE_SETTING))
    encoded = json.dumps(data)
    if setting is None:
        db.add(ProjectSetting(id=str(uuid4()), project_id=project_id, name=EXPLORE_SETTING, value_json=encoded))
    else:
        setting.value_json = encoded
    return data


@app.get("/projects/{project_id}/explore/config")
def api_get_explore_config(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == EXPLORE_SETTING))
    base = json.loads(setting.value_json or "{}") if setting else {"environment_id": None, "demo_account": None, "login_role": None, "start_path": "/", "seed_paths": [], "max_screens": 25, "max_minutes": 5}
    env_id = base.get("environment_id")
    state = _load_explore_state(db, project_id, env_id) if env_id else {"visited_paths": [], "remaining_queue": []}
    return {
        **base,
        "visited_count": len(state.get("visited_paths") or []),
        "queued_count": len(state.get("remaining_queue") or []),
        "running": RUNS.is_running(project_id, "explore"),
    }


@app.post("/projects/{project_id}/agents/explorer/stop")
def api_stop_explorer(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    return {"stopping": RUNS.request_stop(project_id, "explore")}


@app.put("/projects/{project_id}/explore/config")
def api_save_explore_config(project_id: str, payload: ExploreConfigIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        validated = ExploreConfig.model_validate(payload.model_dump(exclude={"environment_id"}))
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"].replace("Value error, ", "")) from exc
    data = {"environment_id": payload.environment_id, **validated.model_dump()}
    _save_explore_config(db, project_id, data)
    db.commit()
    return data


def _explore_dir(project_id: str, run_id: str) -> Path:
    if not EXPLORE_RUN_ID.fullmatch(run_id):
        raise HTTPException(status_code=404, detail="Exploration not found")
    root = (PROJECTS_ROOT / project_id / "explore").resolve()
    run_dir = (root / run_id).resolve()
    if not run_dir.is_relative_to(root) or not run_dir.is_dir():
        raise HTTPException(status_code=404, detail="Exploration not found")
    return run_dir


@app.post("/projects/{project_id}/agents/explorer/run")
def api_run_explorer(project_id: str, payload: ExploreRunIn, db: Session = Depends(get_db)):
    """Explores the app on its own (read-only), then files each problem as a pending exploratory finding."""
    get_project(db, project_id)
    env = db.scalar(select(Environment).where(Environment.id == payload.environment_id, Environment.project_id == project_id))
    if env is None:
        raise HTTPException(status_code=404, detail="Environment not found")
    if env.name.strip().lower() in PRODUCTION_NAMES or env.is_read_only:
        raise HTTPException(status_code=403, detail="Production and read-only environments cannot be explored")
    if not env.is_allowlisted or not env.base_url:
        raise HTTPException(status_code=403, detail="Set a URL and explicitly allowlist this environment first")
    parsed = urlparse(env.base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(status_code=422, detail="Environment URL is invalid")
    try:
        config = ExploreConfig.model_validate(payload.model_dump(exclude={"environment_id", "resume"}))
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()[0]["msg"].replace("Value error, ", "")) from exc

    resume_state = _load_explore_state(db, project_id, env.id) if payload.resume else None
    if resume_state and not resume_state.get("remaining_queue"):
        resume_state = None
    if config.demo_account and not config.demo_sign_in_button:
        config = config.model_copy(update={"demo_sign_in_button": _load_profile(db, project_id).demo_sign_in_button})
    credentials = _credential_environment(db, project_id) if config.login_role else {}
    run_id = str(uuid4())
    run_dir = (PROJECTS_ROOT / project_id / "explore" / run_id).resolve()
    try:
        RUNS.start(project_id, "explore", run_dir)
    except AlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    ended, detail = "failed", "The exploration stopped with an error."
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        started = datetime.now(timezone.utc)
        outcome = run_exploration(run_dir, env.base_url, env.name, config, credentials, resume_state=resume_state,
                                  module_links=_project_module_links(db, project_id),
                                  should_stop=lambda: RUNS.stop_requested(project_id, "explore"),
                                  storage_state=_saved_session_for(project_id, env.id, config.login_role, config.demo_account),
                                  read_requests=_load_profile(db, project_id).read_requests)
        stop_asked = RUNS.stop_requested(project_id, "explore")
        if stop_asked and "did not stop within" in outcome.message:
            ended, detail = "force_stopped", outcome.message
        elif stop_asked:
            ended, detail = "stopped", outcome.message
        else:
            ended, detail = ("finished" if outcome.status == "COMPLETED" else "failed"), outcome.message
    finally:
        RUNS.finish(project_id, "explore", ended, detail)
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        write_immutable(run_dir / "report.md", outcome.report_md.encode("utf-8"))
    except FileExistsError:
        raise HTTPException(status_code=409, detail="Could not write the exploration report")
    for shot in run_dir.glob("shot-*.png"):
        try:
            shot.chmod(0o444)
        except OSError:
            pass

    fresh: list[tuple[dict, str]] = []
    for item in outcome.findings:
        dedupe = hashlib.sha256(f"exploratory|{env.id}|{item['path']}|{item['title']}".encode("utf-8")).hexdigest()
        exists = db.scalar(select(models.AgentFinding.id).where(
            models.AgentFinding.project_id == project_id,
            models.AgentFinding.dedupe_hash == dedupe,
            models.AgentFinding.approval_status.in_(["pending", "approved"]),
        ))
        if not exists and all(dedupe != seen for _, seen in fresh):
            fresh.append((item, dedupe))
    created = len(fresh)
    db.add(models.AgentRun(
        id=run_id, project_id=project_id, agent_name="explorer_agent", unit_ref=env.name, provider="local",
        model_version="rule-based", prompt_version="explorer_v1",
        input_hash=hashlib.sha256(json.dumps(config.model_dump(), sort_keys=True).encode("utf-8")).hexdigest(),
        outcome="inserted" if outcome.status == "COMPLETED" else "failed",
        items_proposed=len(outcome.findings), items_inserted=created, items_rejected=0,
        gate_errors_json=json.dumps([] if outcome.status == "COMPLETED" else [{"code": "blocked", "path": env.name, "message": outcome.message}]),
        raw_ref=str(run_dir / "report.md"), duration_ms=int((datetime.now(timezone.utc) - started).total_seconds() * 1000),
    ))
    db.flush()
    for item, dedupe in fresh:
        db.add(models.AgentFinding(
            id=str(uuid4()), project_id=project_id, agent_run_id=run_id, kind="exploratory",
            title=f"[EXPLORE] {item['screen']}: {item['title']}"[:300],
            detail=f"Test type: {item.get('test_type', 'Functional')}. What happened: {item['actual']}",
            payload_json=json.dumps({**item, "run_id": run_id, "environment": env.name}),
            source_ref=item["path"], quote=f"What I did: {item['what_i_did']}. What should happen: {item['expected']}.",
            provenance="ai_suggested", approval_status="pending",
            prompt_version="explorer_v1", model_version="rule-based", provider="local", dedupe_hash=dedupe,
        ))
    record_event(db, project_id=project_id, action="explorer.run", entity_type="agent_run", entity_id=run_id,
                 details={"status": outcome.status, "environment": env.name, **outcome.stats, "findings_created": created})
    _save_explore_config(db, project_id, {"environment_id": env.id, **config.model_dump()})
    if outcome.status == "COMPLETED":
        _save_explore_state(db, project_id, env.id, outcome.visited_paths, outcome.remaining_queue)
    db.commit()
    return {
        "run_id": run_id, "status": outcome.status, "message": outcome.message, "findings_created": created,
        "findings_total": len(outcome.findings), "stats": outcome.stats,
        "visited_count": len(outcome.visited_paths),
        "queued_count": len(outcome.remaining_queue),
        "report_url": f"/projects/{project_id}/explore/{run_id}/report",
        "report_docx_url": f"/projects/{project_id}/explore/{run_id}/report.docx",
    }


@app.get("/projects/{project_id}/explore/{run_id}/report")
def api_explore_report(project_id: str, run_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    report = _explore_dir(project_id, run_id) / "report.md"
    if not report.is_file():
        raise HTTPException(status_code=404, detail="Report not found")
    return Response(content=report.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")


@app.get("/projects/{project_id}/explore/{run_id}/report.docx")
def api_explore_docx(project_id: str, run_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    report = _explore_dir(project_id, run_id) / "report.docx"
    if not report.is_file():
        raise HTTPException(status_code=404, detail="Word report not found")
    return FileResponse(report, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document", filename=f"exploratory-report-{run_id[:8]}.docx")


@app.get("/projects/{project_id}/module-report.docx")
def api_module_report(project_id: str, test_case_ids: list[str] = Query(default=[]), db: Session = Depends(get_db)):
    """One Word report: approved Live QA results (Confirmed) and exploratory failures (Suggested), tagged by source."""
    project = get_project(db, project_id)
    report = module_report.collect(db, project_id, test_case_ids or None)
    content = module_report.build_docx(report, project.name)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="module-report-{project_id[:8]}.docx"'},
    )


@app.get("/projects/{project_id}/explore/{run_id}/files/{name}")
def api_explore_file(project_id: str, run_id: str, name: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    if not EXPLORE_FILE.fullmatch(name):
        raise HTTPException(status_code=404, detail="File not found")
    target = _explore_dir(project_id, run_id) / name
    if not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(target, media_type="image/png")


@app.post("/projects/{project_id}/agents/defect/run")
def api_run_defect_agent(project_id: str, payload: TestDesignAgentRunIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        results = run_defect_agent(db, project_id, provider=payload.provider)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _agent_batch_summary("defect_agent", payload.provider, results)


@app.post("/projects/{project_id}/agents/review/run")
def api_run_review_agent(project_id: str, payload: TestDesignAgentRunIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    try:
        result = run_review_agent(db, project_id, provider=payload.provider)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return result.model_dump()


@app.post("/projects/{project_id}/agents/pipeline/run")
def api_run_agent_pipeline(project_id: str, payload: TestDesignAgentRunIn, db: Session = Depends(get_db)):
    """Run the downstream agents in order. Each one only proposes pending items."""
    get_project(db, project_id)
    steps: list[dict] = []
    try:
        steps.append(_agent_batch_summary("test_design_agent", payload.provider, run_test_design_agent(db, project_id, provider=payload.provider)))
        steps.append(_agent_batch_summary("quality_review_agent", payload.provider, [run_quality_agent(db, project_id, provider=payload.provider)]))
        steps.append(_agent_batch_summary("automation_agent", payload.provider, run_automation_agent(db, project_id, provider=payload.provider)))
        steps.append(_agent_batch_summary("defect_agent", payload.provider, run_defect_agent(db, project_id, provider=payload.provider)))
        steps.append(_agent_batch_summary("review_agent", payload.provider, [run_review_agent(db, project_id, provider=payload.provider)]))
        steps.append(_agent_batch_summary("release_readiness_agent", payload.provider, [run_release_agent(db, project_id, provider=payload.provider)]))
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {"provider": payload.provider, "steps": steps}


@app.get("/projects/{project_id}/agent-runs")
def api_list_agent_runs(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    rows = db.scalars(
        select(models.AgentRun)
        .where(models.AgentRun.project_id == project_id)
        .order_by(models.AgentRun.created_at.desc())
        .limit(100)
    ).all()
    return [
        {
            "id": r.id,
            "source_id": r.source_id,
            "agent_name": r.agent_name,
            "unit_ref": r.unit_ref,
            "provider": r.provider,
            "model_version": r.model_version,
            "prompt_version": r.prompt_version,
            "outcome": r.outcome,
            "items_proposed": r.items_proposed,
            "items_inserted": r.items_inserted,
            "items_rejected": r.items_rejected,
            "gate_errors": json.loads(r.gate_errors_json or "[]"),
            "tokens_in": r.tokens_in,
            "tokens_out": r.tokens_out,
            "input_chars": r.input_chars,
            "output_chars": r.output_chars,
            "raw_ref": r.raw_ref,
            "duration_ms": r.duration_ms,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@app.get("/projects/{project_id}/agent-findings")
def api_list_agent_findings(project_id: str, kind: str | None = None, db: Session = Depends(get_db)):
    get_project(db, project_id)
    query = select(models.AgentFinding).where(models.AgentFinding.project_id == project_id)
    if kind:
        query = query.where(models.AgentFinding.kind == kind)
    rows = db.scalars(query.order_by(models.AgentFinding.created_at.desc()).limit(200)).all()
    return [
        {
            "id": f.id,
            "source_id": f.source_id,
            "agent_run_id": f.agent_run_id,
            "kind": f.kind,
            "title": f.title,
            "detail": f.detail,
            "payload": json.loads(f.payload_json or "{}"),
            "source_ref": f.source_ref,
            "quote": f.quote,
            "provenance": f.provenance,
            "approval_status": f.approval_status,
            "prompt_version": f.prompt_version,
            "model_version": f.model_version,
            "provider": f.provider,
            "created_at": f.created_at,
        }
        for f in rows
    ]


@app.patch("/projects/{project_id}/agent-findings/{finding_id}")
def api_decide_agent_finding(
    project_id: str,
    finding_id: str,
    payload: AgentFindingDecisionIn,
    db: Session = Depends(get_db),
):
    get_project(db, project_id)
    finding = db.get(models.AgentFinding, finding_id)
    if finding is None or finding.project_id != project_id:
        raise HTTPException(status_code=404, detail="Agent finding not found")
    finding.approval_status = payload.approval_status
    if finding.kind == "live_qa" and payload.approval_status == "approved":
        data = json.loads(finding.payload_json or "{}")
        case_id = data.get("test_case_id")
        live_plan = data.get("live_plan")
        if case_id and live_plan:
            case = db.scalar(select(TestCase).where(TestCase.id == case_id, TestCase.project_id == project_id))
            if case is not None:
                details = json.loads(case.details_json or "{}")
                details["live"] = live_plan
                case.details_json = json.dumps(details, ensure_ascii=False)
    record_event(
        db,
        project_id=project_id,
        action=f"agent.finding.{payload.approval_status}",
        entity_type="agent_finding",
        entity_id=finding.id,
        details={"kind": finding.kind, "source_ref": finding.source_ref},
    )
    db.commit()
    return {"id": finding.id, "approval_status": finding.approval_status}


def _inbox_found(db: Session, project_id: str) -> list[dict]:
    approved = {row["id"]: row["title"] for row in _scenario_plan_rows(project_id)
                if not row.get("invalid") and not row.get("hidden") and row.get("status") == "approved"}
    runs = _all_scenario_runs(project_id)
    confirmed = [{"id": row.id, "title": row.title, "detail": row.detail, "payload": json.loads(row.payload_json or "{}")}
                 for row in db.scalars(select(models.AgentFinding).where(
                     models.AgentFinding.project_id == project_id, models.AgentFinding.kind == "exploratory",
                     models.AgentFinding.approval_status == "approved"))]
    envs = {env.id: env.name for env in db.scalars(select(Environment).where(Environment.project_id == project_id))}
    latest: dict[str, dict] = {}
    rows = db.execute(select(Execution, TestCase).join(TestCase, Execution.test_case_id == TestCase.id).where(
        Execution.project_id == project_id, TestCase.approval_status == "approved").order_by(Execution.executed_at.desc()))
    for execution, case in rows:
        if case.id in latest:
            continue
        try:
            steps = [str(step) for step in json.loads(case.steps_json or "[]")][:20]
        except (json.JSONDecodeError, TypeError):
            steps = []
        latest[case.id] = {"test_case_id": case.id, "title": case.title, "expected": case.expected_result, "steps": steps,
                           "status": execution.status, "kind": execution.db_check_result, "logs": execution.logs,
                           "execution_id": execution.id, "environment": envs.get(execution.environment_id),
                           "executed_at": execution.executed_at.isoformat() if execution.executed_at else None}
    uat = [item for row in _uat_rows(db, project_id) for item in findings_inbox.uat_findings(row.id, json.loads(row.results_json))]
    return (findings_inbox.flow_findings(runs, approved) + findings_inbox.usability_findings(runs, approved)
            + findings_inbox.explore_findings(confirmed) + findings_inbox.test_run_findings(latest.values()) + uat)


def _uat_rows(db: Session, project_id: str) -> list[models.UatRound]:
    return list(db.scalars(select(models.UatRound).where(models.UatRound.project_id == project_id)
                           .order_by(models.UatRound.imported_at.desc())))


def _uat_view(row: models.UatRound, db: Session | None = None) -> dict:
    summary = json.loads(row.summary_json)
    if "roles" not in summary:
        # Rounds imported before role counts were stored.
        stored = getattr(row, "results_json", None) or (db.scalar(select(models.UatRound.results_json).where(models.UatRound.id == row.id)) if db else None)
        summary["roles"] = uat_results.role_counts(json.loads(stored)["cases"]) if stored else []
    return {**summary, "id": row.id, "round_key": row.round_key, "screenshots": row.screenshots,
            "imported_at": row.imported_at.isoformat() if row.imported_at else None}


def _uat_round(db: Session, project_id: str, round_id: str) -> models.UatRound:
    get_project(db, project_id)
    row = db.get(models.UatRound, round_id)
    if row is None or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="UAT round not found")
    return row


@app.get("/projects/{project_id}/uat")
def list_uat_rounds(project_id: str, db: Session = Depends(get_db)):
    """Imported UAT rounds, newest first, with their counts."""
    get_project(db, project_id)
    rows = db.execute(select(models.UatRound.id, models.UatRound.round_key, models.UatRound.summary_json,
                             models.UatRound.screenshots, models.UatRound.imported_at)
                      .where(models.UatRound.project_id == project_id).order_by(models.UatRound.imported_at.desc()))
    return [_uat_view(row, db) for row in rows.all()]


@app.get("/projects/{project_id}/uat-coverage")
def get_uat_coverage(project_id: str, db: Session = Depends(get_db)):
    """Workflow coverage across the project's UAT rounds. Each step keeps its best state."""
    get_project(db, project_id)
    rows = db.execute(select(models.UatRound.id, models.UatRound.title, models.UatRound.results_json)
                      .where(models.UatRound.project_id == project_id).order_by(models.UatRound.imported_at)).all()
    rounds = []
    for row in rows:
        results = json.loads(row.results_json)
        rounds.append({"id": row.id, "title": row.title, "basis": results.get("basis") or "",
                       "coverage": results.get("coverage") or []})
    return uat_results.overall_coverage(rounds)


@app.post("/projects/{project_id}/uat", status_code=201)
async def import_uat_round(project_id: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Imports one UAT results file. Nothing is decided or written to test runs."""
    get_project(db, project_id)
    data = await file.read(uat_results.MAX_UPLOAD + 1)
    if len(data) > uat_results.MAX_UPLOAD:
        raise HTTPException(status_code=413, detail="The file is larger than 400 MB")
    round_id = str(uuid4())
    folder = uat_results.folder_for(PROJECTS_ROOT, project_id, round_id)
    try:
        try:
            results, shots = uat_results.read_upload(file.filename or "", data, folder)
        except uat_results.UatError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if db.scalar(select(models.UatRound.id).where(models.UatRound.project_id == project_id,
                                                      models.UatRound.round_key == results["round_key"])):
            raise HTTPException(status_code=409, detail="This UAT round has already been imported")
        row = models.UatRound(id=round_id, project_id=project_id, round_key=results["round_key"], title=results["title"],
                              file_hash=sha256_bytes(data), screenshots=shots,
                              summary_json=json.dumps(uat_results.summarize(results), ensure_ascii=False),
                              results_json=json.dumps(results, ensure_ascii=False))
        db.add(row)
        record_event(db, project_id=project_id, action="uat.imported", entity_type="uat_round", entity_id=round_id,
                     details={"title": row.title, "checks": len(results["cases"]), "screenshots": shots})
        db.commit()
    except BaseException:
        db.rollback()
        if folder.is_dir():
            import shutil
            shutil.rmtree(folder, ignore_errors=True)
        raise
    return _uat_view(row)


@app.get("/projects/{project_id}/uat/{round_id}")
def get_uat_round(project_id: str, round_id: str, db: Session = Depends(get_db)):
    row = _uat_round(db, project_id, round_id)
    prefix = f"uat:{row.id}:"
    decisions = {key[len(prefix):]: decision for key, decision in db.execute(
        select(models.FindingDecision.source_key, models.FindingDecision.decision)
        .where(models.FindingDecision.project_id == project_id, models.FindingDecision.source_key.startswith(prefix)))}
    return {"round": _uat_view(row), "results": json.loads(row.results_json), "decisions": decisions}


@app.get("/projects/{project_id}/uat/{round_id}/screenshots/{name}")
def get_uat_screenshot(project_id: str, round_id: str, name: str, db: Session = Depends(get_db)):
    row = _uat_round(db, project_id, round_id)
    folder = uat_results.folder_for(PROJECTS_ROOT, project_id, row.id).resolve()
    path = (folder / name).resolve()
    if path.parent != folder or path.suffix != ".png" or not path.is_file():
        raise HTTPException(status_code=404, detail="Screenshot not found")
    return FileResponse(path, media_type="image/png")


def _inbox_decisions(db: Session, project_id: str) -> list[dict]:
    return [{"key": row.source_key, "source": row.source, "decision": row.decision, "reason": row.reason,
             "severity": row.severity, "title": row.title, "detail": row.detail,
             "evidence": json.loads(row.evidence_json or "{}"), "actor": row.actor,
             "decided_at": row.decided_at.isoformat() if row.decided_at else None}
            for row in db.scalars(select(models.FindingDecision).where(models.FindingDecision.project_id == project_id))]


@app.get("/projects/{project_id}/findings")
def list_findings(project_id: str, db: Session = Depends(get_db)):
    """The findings inbox: every current finding with its decision, plus decided findings no longer seen."""
    get_project(db, project_id)
    merged = findings_inbox.merge(_inbox_found(db, project_id), _inbox_decisions(db, project_id))
    waiting = db.scalar(select(func.count()).select_from(models.AgentFinding).where(
        models.AgentFinding.project_id == project_id, models.AgentFinding.kind == "exploratory",
        models.AgentFinding.approval_status == "pending")) or 0
    return {**merged, "explore_to_confirm": waiting}


class FindingDecisionIn(BaseModel):
    key: str = Field(min_length=3, max_length=600)
    decision: Literal["defect", "improvement", "question", "not_issue", "open"]
    reason: str = Field(default="", max_length=2000)
    severity: Literal["critical", "high", "medium", "low"] | None = None


@app.put("/projects/{project_id}/findings/decision")
def decide_finding(project_id: str, payload: FindingDecisionIn, db: Session = Depends(get_db)):
    """Decides one finding, changes the decision, or reopens it (`open`). "Not an issue" needs a reason."""
    get_project(db, project_id)
    existing = db.scalar(select(models.FindingDecision).where(
        models.FindingDecision.project_id == project_id, models.FindingDecision.source_key == payload.key))
    reason = payload.reason.strip()
    if payload.decision == "open":
        if existing is None:
            raise HTTPException(status_code=404, detail="This finding has no decision to reopen")
        db.delete(existing)
        record_event(db, project_id=project_id, action="finding.reopened", entity_type="finding", entity_id=existing.id,
                     details={"key": payload.key, "was": existing.decision})
        db.commit()
        return {"key": payload.key, "decision": None}
    if payload.decision == "not_issue" and not reason:
        raise HTTPException(status_code=422, detail="Say why this is not an issue")
    found = next((item for item in _inbox_found(db, project_id) if item["key"] == payload.key), None)
    if found is None and existing is None:
        raise HTTPException(status_code=404, detail="Finding not found; it may have passed in a newer run")
    if existing is None:
        existing = models.FindingDecision(id=str(uuid4()), project_id=project_id, source=found["source"], source_key=payload.key,
                                          title=found["title"], detail=found["detail"],
                                          evidence_json=json.dumps(found["evidence"], ensure_ascii=False))
        db.add(existing)
    elif found is not None:
        existing.title, existing.detail = found["title"], found["detail"]
        existing.evidence_json = json.dumps(found["evidence"], ensure_ascii=False)
    existing.decision = payload.decision
    existing.reason = reason
    existing.severity = payload.severity or (found or {}).get("severity") or existing.severity
    existing.decided_at = datetime.now(timezone.utc)
    db.flush()
    record_event(db, project_id=project_id, action=f"finding.{payload.decision}", entity_type="finding", entity_id=existing.id,
                 details={"key": payload.key, "source": existing.source, "severity": existing.severity,
                          **({"reason": reason} if reason else {})})
    db.commit()
    return {"key": payload.key, "decision": payload.decision, "severity": existing.severity, "reason": reason}


def _report_context(db: Session, project_id: str) -> dict:
    project = get_project(db, project_id)
    merged = findings_inbox.merge(_inbox_found(db, project_id), _inbox_decisions(db, project_id))["items"]
    pipeline = qa_status(db, project_id)
    return {
        "project": project, "items": merged, "flow": _flow_status(project_id),
        "flow_titles": [row["title"] for row in _scenario_plan_rows(project_id)
                        if not row.get("invalid") and not row.get("hidden") and row.get("status") == "approved"],
        "summary": _build_project_summary(db, project, include_qa=False),
        "doc_questions": pipeline.get("questions") or [], "doc_gaps": pipeline.get("gaps") or [],
    }


def _report_image(project_id: str, row: dict) -> Path | None:
    """Screenshot file for a report row, only when it sits inside this project's folder."""
    base = (PROJECTS_ROOT / project_id).resolve()
    if row.get("image_source") == "flow":
        folder = base / "scenario-plans" / "runs" / str(row.get("run_id"))
        name = str(row.get("screenshot"))
    elif row.get("image_source") == "explore":
        folder = base / "explore" / str(row.get("run_id"))
        name = Path(str(row.get("screenshot"))).name
    elif row.get("image_source") == "uat" and row.get("screenshot"):
        folder = base / "evidence" / "uat" / str(row.get("run_id"))
        name = Path(str(row.get("screenshot"))).name
    else:
        return None
    path = (folder / name).resolve()
    return path if path.is_relative_to(base) and path.is_file() else None


@app.get("/projects/{project_id}/reports")
def list_reports(project_id: str, db: Session = Depends(get_db)):
    """The four Phase 4 reports, each with whether it has data yet and the reason when it does not."""
    ctx = _report_context(db, project_id)
    return [reports.card(kind, ctx) for kind in reports.KINDS]


@app.get("/projects/{project_id}/reports/{kind}")
def preview_report(project_id: str, kind: str, db: Session = Depends(get_db)):
    ctx = _report_context(db, project_id)
    try:
        reports.check_kind(kind)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown report")
    return reports.preview(kind, ctx)


@app.get("/projects/{project_id}/reports/{kind}/word")
def download_report_word(project_id: str, kind: str, db: Session = Depends(get_db)):
    ctx = _report_context(db, project_id)
    try:
        reports.check_kind(kind)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown report")
    available, reason, _count = reports.availability(kind, ctx)
    if not available:
        raise HTTPException(status_code=409, detail=reason)
    rows, facts = reports.content(kind, ctx)
    content = reports.build_word(kind, ctx, rows, facts, lambda row: _report_image(project_id, row))
    record_event(db, project_id=project_id, action="report.exported", entity_type="report", entity_id=kind,
                 details={"kind": kind, "format": "word", "items": len(rows)})
    db.commit()
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="pios-{kind}-report-{project_id[:8]}.docx"'})


@app.get("/projects/{project_id}/reports/{kind}/csv")
def download_report_csv(project_id: str, kind: str, db: Session = Depends(get_db)):
    ctx = _report_context(db, project_id)
    try:
        reports.check_kind(kind)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown report")
    if kind == "summary":
        raise HTTPException(status_code=409, detail="The test summary is available as Word only.")
    available, reason, _count = reports.availability(kind, ctx)
    if not available:
        raise HTTPException(status_code=409, detail=reason)
    rows, _facts = reports.content(kind, ctx)
    record_event(db, project_id=project_id, action="report.exported", entity_type="report", entity_id=kind,
                 details={"kind": kind, "format": "csv", "items": len(rows)})
    db.commit()
    return Response(content=reports.build_csv(kind, rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="pios-{kind}-{project_id[:8]}.csv"'})


import sys  # noqa: E402

from . import uat_testing_api  # noqa: E402

uat_testing_api.register(app, sys.modules[__name__])
