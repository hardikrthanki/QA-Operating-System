from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import subprocess
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import keyring
import httpx
from docx import Document
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models  # noqa: F401 - register mapped tables before create_all
from .ai_adapters import TEMPLATE_VERSION, invoke as invoke_ai
from .audit import record_event
from .config import DATABASE_URL, PROJECTS_ROOT, RUNTIME_ROOT, ensure_runtime_directories
from .db import Base, SessionFactory, engine, get_db
from .models import (
    AuditEvent, Environment, EvidenceItem, Execution, Project, ProjectSetting,
    Requirement, SourceRegistry, TestCase,
)
from .paths import merge_directory_without_overwrite, safe_filename, sha256_bytes, write_immutable
from .schemas import (
    AIInvokeIn, AIInvokeOut, ApprovalUpdate, AuditEventOut, CredentialInput,
    CredentialStatusOut, EnvironmentCreate, EnvironmentUpdate, ExecutionOut,
    GenerateTestsOut, HealthOut, ProjectCreate, ProjectOut, ProjectReconnect,
    ProjectUpdate, ReconnectOut, RequirementApproval, RequirementOut,
    SourceOut, TestCaseApproval, TestCaseOut, TestRunRequest,
)
from .services import (
    PRODUCTION_NAMES, create_project, create_test_cases, git_identity,
    project_dict, requirement_candidates, update_project,
)

logging.basicConfig(level=os.environ.get("QA_OS_LOG_LEVEL", "INFO"))
logger = logging.getLogger("qa_os")
APP_VERSION = "0.1.0"
@asynccontextmanager
async def lifespan(_application: FastAPI):
    ensure_runtime_directories()
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="AI QA Platform API", version=APP_VERSION, lifespan=lifespan)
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
    return {
        "id": item.id, "project_id": item.project_id, "source_id": item.source_id,
        "page_ref": item.page_ref, "rule_text": item.rule_text,
        "actors": json.loads(item.actors_json or "[]"), "category": item.category,
        "provenance": item.provenance, "confidence": item.confidence,
        "approval_status": item.approval_status, "created_at": item.created_at,
    }


def testcase_out(item: TestCase) -> dict:
    return {
        "id": item.id, "project_id": item.project_id, "requirement_id": item.requirement_id,
        "title": item.title, "scenario_type": item.scenario_type,
        "steps": json.loads(item.steps_json or "[]"), "expected_result": item.expected_result,
        "eligibility": item.eligibility, "script_path": item.script_path,
        "status": item.status, "approval_status": item.approval_status,
        "created_at": item.created_at,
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
    return {"status": "ok", "database": "ok", "runtime_root": str(RUNTIME_ROOT), "version": APP_VERSION}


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
    return {"id": env.id, "name": env.name, "base_url": env.base_url, "is_read_only": env.is_read_only, "is_allowlisted": env.is_allowlisted, "sqlite_db_path": env.sqlite_db_path}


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
    for key, value in updates.items():
        setattr(env, key, value)
    if production:
        env.is_read_only = True
        env.is_allowlisted = False
    record_event(db, project_id=project_id, action="environment.updated", entity_type="environment", entity_id=env.id)
    db.commit()
    db.refresh(env)
    return {"id": env.id, "name": env.name, "base_url": env.base_url, "is_read_only": env.is_read_only, "is_allowlisted": env.is_allowlisted, "sqlite_db_path": env.sqlite_db_path}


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
async def upload_source(project_id: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    project = get_project(db, project_id)
    filename = safe_filename(file.filename or "upload")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".docx", ".txt", ".md"}:
        raise HTTPException(status_code=415, detail="Upload a DOCX, TXT, or Markdown file")
    data = await file.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File exceeds the 20 MB upload limit")
    file_hash = sha256_bytes(data)
    existing = db.scalar(select(SourceRegistry).where(SourceRegistry.project_id == project_id, SourceRegistry.file_hash == file_hash))
    if existing:
        return {"id": existing.id, "project_id": existing.project_id, "file_name": existing.file_name, "file_hash": existing.file_hash, "page_count": existing.page_count, "imported_at": existing.imported_at, "candidate_count": db.query(Requirement).filter_by(source_id=existing.id).count()}
    if suffix == ".docx":
        stored = (PROJECTS_ROOT / project_id / "specs" / f"{file_hash[:12]}-{filename}").resolve()
        if not stored.is_relative_to((PROJECTS_ROOT / project_id / "specs").resolve()):
            raise HTTPException(status_code=400, detail="Invalid upload name")
        stored.write_bytes(data)
        try:
            document = Document(str(stored))
            blocks, heading = [], None
            for index, paragraph in enumerate(document.paragraphs, 1):
                content = paragraph.text.strip()
                if not content:
                    continue
                if paragraph.style.name.lower().startswith("heading"):
                    heading = content[:100]
                    blocks.append(f"# {content}")
                else:
                    blocks.append(f"{content}  [Paragraph {index}" + (f" · {heading}" if heading else "") + "]")
            extracted = "\n".join(blocks)
        except Exception as error:
            stored.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail="The uploaded DOCX file could not be read") from error
        page_count = None  # python-docx does not reliably expose rendered page numbers.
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
    db.add(source)
    db.flush()
    candidates = requirement_candidates(extracted)
    for rule_text, page_ref in candidates:
        db.add(Requirement(
            id=str(uuid4()), project_id=project_id, source_id=source.id,
            page_ref=page_ref, rule_text=rule_text, actors_json="[]", category="functional",
            provenance="imported", confidence=None, approval_status="pending",
        ))
    record_event(db, project_id=project_id, action="source.imported", entity_type="source", entity_id=source.id, details={"file_name": filename, "candidate_count": len(candidates)})
    db.commit()
    db.refresh(source)
    return {"id": source.id, "project_id": source.project_id, "file_name": source.file_name, "file_hash": source.file_hash, "page_count": source.page_count, "imported_at": source.imported_at, "candidate_count": len(candidates)}


@app.get("/projects/{project_id}/sources", response_model=list[SourceOut])
def list_sources(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    sources = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == project_id).order_by(SourceRegistry.imported_at.desc())).all()
    return [{"id": s.id, "project_id": s.project_id, "file_name": s.file_name, "file_hash": s.file_hash, "page_count": s.page_count, "imported_at": s.imported_at, "candidate_count": db.query(Requirement).filter_by(source_id=s.id).count()} for s in sources]


@app.get("/projects/{project_id}/requirements", response_model=list[RequirementOut])
def list_requirements(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    rows = db.scalars(select(Requirement).where(Requirement.project_id == project_id).order_by(Requirement.created_at.desc())).all()
    return [requirement_out(item) for item in rows]


@app.patch("/projects/{project_id}/requirements/{requirement_id}", response_model=RequirementOut)
def approve_requirement(project_id: str, requirement_id: str, payload: RequirementApproval, db: Session = Depends(get_db)):
    item = get_requirement(db, project_id, requirement_id)
    item.approval_status = payload.approval_status
    if payload.approval_status == "approved":
        item.provenance = "confirmed"
    record_event(db, project_id=project_id, action="requirement.reviewed", entity_type="requirement", entity_id=item.id, details={"approval_status": payload.approval_status})
    db.commit()
    db.refresh(item)
    return requirement_out(item)


@app.post("/projects/{project_id}/ai/invoke", response_model=AIInvokeOut)
def ai_invoke(project_id: str, payload: AIInvokeIn, db: Session = Depends(get_db)):
    get_project(db, project_id)
    if payload.project_id != project_id:
        raise HTTPException(status_code=422, detail="Project id does not match URL")
    try:
        result, message = invoke_ai(payload.provider, payload.operation, payload.input_text)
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
                actors_json=json.dumps(candidate["actors"]), category=candidate["category"],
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
    record_event(db, project_id=project_id, action="ai.invoked", entity_type="ai_request", details={"provider": payload.provider, "operation": payload.operation, "template_version": TEMPLATE_VERSION})
    db.commit()
    return {"provider": payload.provider, "template_version": TEMPLATE_VERSION, "result": result, "approval_status": "pending", "message": message}


@app.post("/projects/{project_id}/requirements/{requirement_id}/test-cases", response_model=GenerateTestsOut)
def generate_test_cases(project_id: str, requirement_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    requirement = get_requirement(db, project_id, requirement_id)
    if requirement.approval_status != "approved":
        raise HTTPException(status_code=409, detail="Approve the requirement before generating test cases")
    try:
        created, skipped = create_test_cases(db, project_id, requirement)
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="A matching test case already exists") from error
    return {"created": len(created), "duplicates_skipped": skipped, "test_cases": [testcase_out(case) for case in created]}


@app.get("/projects/{project_id}/test-cases", response_model=list[TestCaseOut])
def list_test_cases(project_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    return [testcase_out(item) for item in db.scalars(select(TestCase).where(TestCase.project_id == project_id).order_by(TestCase.created_at.desc())).all()]


@app.patch("/projects/{project_id}/test-cases/{test_case_id}", response_model=TestCaseOut)
def approve_test_case(project_id: str, test_case_id: str, payload: TestCaseApproval, db: Session = Depends(get_db)):
    item = db.scalar(select(TestCase).where(TestCase.id == test_case_id, TestCase.project_id == project_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    item.approval_status = payload.approval_status
    item.status = "Reviewed" if payload.approval_status == "approved" else "Generated"
    record_event(db, project_id=project_id, action="test_case.reviewed", entity_type="test_case", entity_id=item.id, details={"approval_status": payload.approval_status})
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
        "QA_OS_NODE_MODULES": str(Path(__file__).resolve().parents[2] / "frontend" / "node_modules"),
        "PLAYWRIGHT_BROWSERS_PATH": str(Path(__file__).resolve().parents[2] / ".playwright-browsers"),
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

