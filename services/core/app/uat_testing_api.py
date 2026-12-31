"""HTTP routes for UAT Testing. main.py registers them and supplies the shared safety helpers."""
from __future__ import annotations

import json
import logging
import re
import os
import shutil
import subprocess
import tempfile
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import uat_build_api, uat_discovery, uat_results
from . import uat_testing as ut
from .ai_adapters import complete
from .audit import record_event
from .config import PROJECTS_ROOT
from .db import SessionFactory, get_db
from .live_runner import BROWSERS_PATH, NODE_MODULES, UPLOAD_NAME, UPLOAD_TYPES, RoundContext, run_live_plan
from .models import Environment, ProjectSetting, TestCase, UatRound, UatTestCheck, UatTestRound
from .paths import sha256_bytes
from .run_control import AlreadyRunning

logger = logging.getLogger("qa_os.uat_testing")
MAX_UPLOAD_FILE = 10 * 1024 * 1024
MAX_WORKFLOW = 20 * 1024 * 1024
_ACTIVE: dict[str, dict] = {}
_LOCK = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load(text: str | None) -> dict:
    return json.loads(text or "{}")


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def root_for(project_id: str) -> Path:
    return (PROJECTS_ROOT / project_id / "uat-testing").resolve()


def round_dir(project_id: str, round_id: str) -> Path:
    return root_for(project_id) / round_id


def upload_dir(project_id: str) -> Path:
    return root_for(project_id) / "uploads"


class SharedBrowser:
    """One browser kept open for a whole run. A check starts its own browser when this one is not available."""

    def __init__(self) -> None:
        self.process: subprocess.Popen | None = None
        self.address: str | None = None

    def ready(self) -> str | None:
        if self.process is not None:
            return self.address if self.process.poll() is None else None
        env = {**os.environ, "QA_OS_NODE_MODULES": str(NODE_MODULES), "PLAYWRIGHT_BROWSERS_PATH": str(BROWSERS_PATH)}
        for name in [key for key in env if key.startswith(("PIOS_USER_", "PIOS_PASS_", "QA_OS_LOGIN", "QA_OS_TEST_"))]:
            env.pop(name)
        try:
            self.process = subprocess.Popen(["node", str(Path(__file__).with_name("shared_browser.cjs"))], env=env, text=True,
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            return None
        line: list[str] = []
        reader = threading.Thread(target=lambda: line.append(self.process.stdout.readline().strip()), daemon=True)
        reader.start()
        reader.join(30)
        self.address = line[0] if line and line[0].startswith("ws://") else None
        return self.address

    def close(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        try:
            process.stdin.close()
            process.wait(15)
        except (OSError, subprocess.TimeoutExpired):
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
            else:
                process.kill()


class RoundIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    environment_id: str | None = Field(default=None, max_length=36)
    settings: dict = Field(default_factory=dict)


class ChecksIn(BaseModel):
    checks: list[dict] = Field(min_length=1, max_length=ut.MAX_CHECKS)


class ApproveItem(BaseModel):
    id: str
    fingerprint: str = Field(min_length=64, max_length=64)


class ApproveIn(BaseModel):
    checks: list[ApproveItem] = Field(min_length=1, max_length=ut.MAX_CHECKS)
    confirm_data_changes: bool = False


class IdsIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=ut.MAX_CHECKS)


class RunIn(BaseModel):
    # pending: checks not yet run. failed: rerun failed and blocked. all: start over. selected: the given ids.
    scope: Literal["pending", "failed", "all", "selected"] = "pending"
    ids: list[str] = Field(default_factory=list, max_length=ut.MAX_CHECKS)


class StopIn(BaseModel):
    pause: bool = False


class RoleCopy(BaseModel):
    role: str = Field(min_length=1, max_length=60)
    access: Literal["", "allowed", "denied"] = ""
    steps: str | None = Field(default=None, max_length=12000)


class CopyRolesIn(BaseModel):
    roles: list[RoleCopy] = Field(min_length=1, max_length=40)


class FromSourceIn(BaseModel):
    kind: Literal["flow", "test_case"]
    source_id: str = Field(min_length=1, max_length=64)
    module: str = Field(default="General", min_length=1, max_length=120)
    role: str = Field(default="", max_length=60)


class BulkReviewIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=ut.MAX_CHECKS)
    result: Literal["pass", "fail", "improve", "info", "blocked"]
    severity: Literal["critical", "high", "medium", "low"] | None = None


def register(app: FastAPI, core) -> None:
    router = APIRouter(prefix="/projects/{project_id}/uat-testing")

    def roles_of(db: Session, project_id: str) -> dict[str, dict]:
        row = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id,
                                                     ProjectSetting.name == ut.ROLES_SETTING))
        return {role["name"]: role for role in _load(row.value_json).get("roles", [])} if row else {}

    def get_round(db: Session, project_id: str, round_id: str) -> UatTestRound:
        core.get_project(db, project_id)
        row = db.get(UatTestRound, round_id)
        if row is None or row.project_id != project_id:
            raise HTTPException(status_code=404, detail="UAT Testing round not found")
        return row

    def get_check(db: Session, rnd: UatTestRound, check_id: str) -> UatTestCheck:
        row = db.get(UatTestCheck, check_id)
        if row is None or row.round_id != rnd.id:
            raise HTTPException(status_code=404, detail="Check not found")
        return row

    def checks_of(db: Session, round_id: str) -> list[UatTestCheck]:
        return list(db.scalars(select(UatTestCheck).where(UatTestCheck.round_id == round_id)
                               .order_by(UatTestCheck.position, UatTestCheck.created_at)))

    def active(rnd: UatTestRound) -> dict | None:
        with _LOCK:
            return _ACTIVE.get(rnd.id)

    def editable(rnd: UatTestRound) -> None:
        if active(rnd):
            raise HTTPException(status_code=409, detail="Pause or stop the round before changing it")

    def status_of(rnd: UatTestRound) -> str:
        if rnd.status == "running" and not active(rnd):
            return "interrupted"
        return rnd.status

    def check_view(row: UatTestCheck, roles: dict, full: bool = False) -> dict:
        d = _load(row.definition_json)
        run = _load(row.run_json)
        review = _load(row.review_json)
        fp = ut.fingerprint(d, roles)
        approved = row.approval_status == "approved" and row.approved_fingerprint == fp
        run_status = row.run_status
        if run_status == "running" and row.round_id not in _ACTIVE:
            run_status = "not_run"
        view = {
            "id": row.id, "ref": row.ref, "position": row.position, "definition": d,
            "approval_status": "approved" if approved else "draft", "fingerprint": fp,
            "approval_problem": None if approved else ut.approval_problem(d, roles),
            "run_status": run_status, "review": review,
            "run": run if full else {k: run.get(k) for k in ("status", "finished_at", "signals", "duration_ms") if k in run},
        }
        return view

    def round_view(db: Session, rnd: UatTestRound, rows: list[UatTestCheck] | None = None, roles: dict | None = None) -> dict:
        rows = checks_of(db, rnd.id) if rows is None else rows
        roles = roles_of(db, rnd.project_id) if roles is None else roles
        views = [check_view(r, roles) for r in rows]
        results = Counter(v["review"].get("result") for v in views if v["run_status"] == "done")
        env = db.get(Environment, rnd.environment_id) if rnd.environment_id else None
        job = active(rnd)
        state = _load(rnd.state_json)
        return {
            "id": rnd.id, "title": rnd.title, "environment_id": rnd.environment_id,
            "environment": env.name if env else None, "status": status_of(rnd),
            "created_at": rnd.created_at.isoformat(), "updated_at": rnd.updated_at.isoformat(),
            "published_round_id": rnd.published_round_id,
            "counts": {
                "total": len(views), "approved": sum(v["approval_status"] == "approved" for v in views),
                "done": sum(v["run_status"] == "done" for v in views),
                "needs_review": results.get(None, 0),
                **{name: results.get(name, 0) for name in uat_results.RESULTS},
            },
            "progress": {k: job.get(k) for k in ("total", "done", "current", "pausing", "stopping")} if job else None,
            "last_run": state.get("last_run"), "retest_of": state.get("retest_of"),
        }

    def fresh_state(rnd: UatTestRound) -> dict:
        """Forgets records and saved values, but not which round this one retests."""
        old = _load(rnd.state_json)
        return {"retest_of": old["retest_of"]} if old.get("retest_of") else {}

    def touch(rnd: UatTestRound) -> None:
        rnd.updated_at = _now()

    def audit(db: Session, project_id: str, action: str, entity_id: str, details: dict | None = None) -> None:
        record_event(db, project_id=project_id, action=f"uat_testing.{action}", entity_type="uat_test_round",
                     entity_id=entity_id, details=details or {})

    def check_env(db: Session, project_id: str, environment_id: str | None) -> None:
        if environment_id:
            env = db.get(Environment, environment_id)
            if env is None or env.project_id != project_id:
                raise HTTPException(status_code=404, detail="Environment not found")

    def add_checks(db: Session, rnd: UatTestRound, items: list[dict]) -> list[UatTestCheck]:
        existing = checks_of(db, rnd.id)
        if len(existing) + len(items) > ut.MAX_CHECKS:
            raise HTTPException(status_code=422, detail=f"A round can hold up to {ut.MAX_CHECKS} checks")
        position = max((c.position for c in existing), default=0)
        number = max((int(c.ref.split("-")[-1]) for c in existing if c.ref.split("-")[-1].isdigit()), default=0)
        refs = {c.ref for c in existing}
        added = []
        for index, raw in enumerate(items, 1):
            try:
                d = ut.definition(ut.validate(ut.CheckIn, raw))
            except ut.UatTestError as exc:
                label = raw.get("title") if isinstance(raw, dict) else None
                raise HTTPException(status_code=422, detail=f"Check {index}{f' ({label})' if label else ''}: {exc}") from exc
            position += 1
            number += 1
            ref = f"UAT-{number:03d}"
            if d["depends_on"] and d["depends_on"] not in refs:
                raise HTTPException(status_code=422, detail=f"{ref} depends on {d['depends_on']}, which is not an earlier check")
            refs.add(ref)
            row = UatTestCheck(id=str(uuid4()), project_id=rnd.project_id, round_id=rnd.id, position=position, ref=ref,
                               definition_json=_dump(d))
            db.add(row)
            added.append(row)
        touch(rnd)
        return added

    @router.get("/setup")
    def setup(project_id: str, db: Session = Depends(get_db)):
        core.get_project(db, project_id)
        folder = upload_dir(project_id)
        profile = core._load_profile(db, project_id)
        return {
            "roles": list(roles_of(db, project_id).values()),
            "credentials": core._credential_names(db, project_id),
            "demo_sign_in_button": profile.demo_sign_in_button,
            "uploads": sorted(p.name for p in folder.iterdir() if p.is_file()) if folder.is_dir() else [],
            "templates": ut.templates(), "types": list(ut.CHECK_TYPES),
        }

    @router.put("/roles")
    def save_roles(project_id: str, payload: dict, db: Session = Depends(get_db)):
        core.get_project(db, project_id)
        if core.RUNS.is_running(project_id, "live"):
            raise HTTPException(status_code=409, detail="Wait for the current run to finish before changing roles")
        roles = ut.validate(ut.RoleList, payload).model_dump()
        known = set(core._credential_names(db, project_id))
        for role in roles["roles"]:
            if role["kind"] == "credential" and role["account"] not in known:
                raise HTTPException(status_code=422, detail=f"No saved login named {role['account']}")
        row = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id,
                                                     ProjectSetting.name == ut.ROLES_SETTING))
        if row is None:
            db.add(ProjectSetting(id=str(uuid4()), project_id=project_id, name=ut.ROLES_SETTING, value_json=_dump(roles)))
        else:
            row.value_json = _dump(roles)
        record_event(db, project_id=project_id, action="uat_testing.roles_saved", entity_type="project",
                     entity_id=project_id, details={"roles": [r["name"] for r in roles["roles"]]})
        db.commit()
        return roles

    @router.post("/uploads", status_code=201)
    async def add_upload(project_id: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
        core.get_project(db, project_id)
        name = Path(file.filename or "").name
        if not UPLOAD_NAME.fullmatch(name) or ".." in name or Path(name).suffix.lower() not in UPLOAD_TYPES:
            raise HTTPException(status_code=422, detail="Use a CSV, PDF, PNG, JPG, XLSX or TXT file with a plain name")
        data = await file.read(MAX_UPLOAD_FILE + 1)
        if len(data) > MAX_UPLOAD_FILE:
            raise HTTPException(status_code=413, detail="The file is larger than 10 MB")
        folder = upload_dir(project_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        record_event(db, project_id=project_id, action="uat_testing.upload_added", entity_type="project",
                     entity_id=project_id, details={"file": name})
        db.commit()
        return {"name": name}

    @router.get("/rounds")
    def list_rounds(project_id: str, db: Session = Depends(get_db)):
        core.get_project(db, project_id)
        roles = roles_of(db, project_id)
        rows = db.scalars(select(UatTestRound).where(UatTestRound.project_id == project_id)
                          .order_by(UatTestRound.created_at.desc()))
        return [round_view(db, r, roles=roles) for r in rows]

    @router.post("/rounds", status_code=201)
    def create_round(project_id: str, payload: RoundIn, db: Session = Depends(get_db)):
        core.get_project(db, project_id)
        check_env(db, project_id, payload.environment_id)
        settings = ut.validate(ut.RoundSettings, payload.settings).model_dump()
        rnd = UatTestRound(id=str(uuid4()), project_id=project_id, title=payload.title.strip(),
                           environment_id=payload.environment_id or None, settings_json=_dump(settings))
        db.add(rnd)
        audit(db, project_id, "round_created", rnd.id, {"title": rnd.title})
        db.commit()
        return round_view(db, rnd)

    @router.get("/rounds/{round_id}")
    def read_round(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        roles = roles_of(db, project_id)
        rows = checks_of(db, rnd.id)
        views = [check_view(r, roles) for r in rows]
        settings = _load(rnd.settings_json)
        state = _load(rnd.state_json)
        return {**round_view(db, rnd, rows, roles), "settings": settings, "checks": views,
                "coverage": ut.coverage_for(settings, views), "access": ut.access_matrix(views),
                "records": state.get("records") or [], "record_name": state.get("record_name")}

    @router.put("/rounds/{round_id}")
    def update_round(project_id: str, round_id: str, payload: RoundIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        check_env(db, project_id, payload.environment_id)
        settings = ut.validate(ut.RoundSettings, payload.settings).model_dump()
        old = _load(rnd.settings_json)
        browser_keys = ("viewport_width", "viewport_height", "latitude", "longitude")
        if (payload.environment_id or None) != rnd.environment_id or any(old.get(k) != settings.get(k) for k in browser_keys):
            # Records and values from another setup must not carry over.
            rnd.state_json = _dump(fresh_state(rnd))
        rnd.title = payload.title.strip()
        rnd.environment_id = payload.environment_id or None
        rnd.settings_json = _dump(settings)
        touch(rnd)
        audit(db, project_id, "round_updated", rnd.id)
        db.commit()
        return round_view(db, rnd)

    @router.post("/rounds/{round_id}/copy", status_code=201)
    def copy_round(project_id: str, round_id: str, db: Session = Depends(get_db)):
        """A new round with the same checks, for a retest. Approvals carry over because the content is unchanged."""
        src = get_round(db, project_id, round_id)
        rnd = UatTestRound(id=str(uuid4()), project_id=project_id, title=f"{src.title[:180]} (retest)",
                           environment_id=src.environment_id, settings_json=src.settings_json,
                           state_json=_dump({"retest_of": src.id}))
        db.add(rnd)
        db.flush()
        for c in checks_of(db, src.id):
            db.add(UatTestCheck(id=str(uuid4()), project_id=project_id, round_id=rnd.id, position=c.position, ref=c.ref,
                                definition_json=c.definition_json, approval_status=c.approval_status,
                                approved_fingerprint=c.approved_fingerprint))
        audit(db, project_id, "round_copied", rnd.id, {"from": src.id})
        db.commit()
        uat_discovery.copy_discovery(round_dir(project_id, src.id), round_dir(project_id, rnd.id))
        return round_view(db, rnd)

    @router.delete("/rounds/{round_id}")
    def delete_round(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        if uat_discovery.is_mapping(rnd.id):
            raise HTTPException(status_code=409, detail="Pause the site map before deleting this round")
        for c in checks_of(db, rnd.id):
            db.delete(c)
        db.flush()
        db.delete(rnd)
        audit(db, project_id, "round_deleted", round_id, {"title": rnd.title})
        db.commit()
        shutil.rmtree(round_dir(project_id, round_id), ignore_errors=True)
        return {"deleted": round_id}

    @router.post("/rounds/{round_id}/workflow")
    async def upload_workflow(project_id: str, round_id: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        data = await file.read(MAX_WORKFLOW + 1)
        if len(data) > MAX_WORKFLOW:
            raise HTTPException(status_code=413, detail="The file is larger than 20 MB")
        steps = ut.read_workflow(file.filename or "", data)
        settings = ut.validate(ut.RoundSettings, {**_load(rnd.settings_json), "coverage": steps,
                                                  "basis": Path(file.filename or "").name[:300]}).model_dump()
        rnd.settings_json = _dump(settings)
        touch(rnd)
        audit(db, project_id, "workflow_loaded", rnd.id, {"steps": len(steps), "file": settings["basis"]})
        db.commit()
        return {"steps": len(steps), "basis": settings["basis"]}

    @router.post("/rounds/{round_id}/checks", status_code=201)
    def create_checks(project_id: str, round_id: str, payload: ChecksIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        added = add_checks(db, rnd, payload.checks)
        audit(db, project_id, "checks_added", rnd.id, {"count": len(added)})
        db.commit()
        roles = roles_of(db, project_id)
        return [check_view(c, roles) for c in added]

    @router.post("/rounds/{round_id}/checks/import", status_code=201)
    async def import_checks(project_id: str, round_id: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        data = await file.read(MAX_WORKFLOW + 1)
        if len(data) > MAX_WORKFLOW:
            raise HTTPException(status_code=413, detail="The file is larger than 20 MB")
        try:
            body = json.loads(data.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail="This file is not readable JSON") from exc
        items = body.get("checks") if isinstance(body, dict) else body
        if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
            raise HTTPException(status_code=422, detail="The file needs a list of checks")
        # Dependencies are written with the file's own refs and remapped to the new ones.
        existing = checks_of(db, rnd.id)
        start = max((int(c.ref.split("-")[-1]) for c in existing if c.ref.split("-")[-1].isdigit()), default=0)
        mapping = {str(i.get("ref")): f"UAT-{start + n:03d}" for n, i in enumerate(items, 1) if i.get("ref")}
        cleaned = []
        for item in items:
            entry = {k: v for k, v in item.items() if k != "ref"}
            if entry.get("depends_on"):
                entry["depends_on"] = mapping.get(str(entry["depends_on"]), entry["depends_on"])
            cleaned.append(entry)
        added = add_checks(db, rnd, cleaned)
        audit(db, project_id, "checks_imported", rnd.id, {"count": len(added)})
        db.commit()
        return {"imported": len(added)}

    @router.get("/rounds/{round_id}/checks/export")
    def export_checks(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        items = []
        for c in checks_of(db, rnd.id):
            d = _load(c.definition_json)
            items.append({"ref": c.ref, **{k: d[k] for k in ut.CheckIn.model_fields if k in d}})
        return Response(content=json.dumps({"checks": items}, ensure_ascii=False, indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="uat-checks-{rnd.id[:8]}.json"'})

    @router.post("/rounds/{round_id}/checks/from-source", status_code=201)
    def from_source(project_id: str, round_id: str, payload: FromSourceIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        expected = ""
        if payload.kind == "flow":
            _path, _record, plan = core._load_scenario(project_id, payload.source_id)
            title = plan.title
        else:
            case = db.scalar(select(TestCase).where(TestCase.id == payload.source_id, TestCase.project_id == project_id))
            if case is None:
                raise HTTPException(status_code=404, detail="Test case not found")
            if case.approval_status != "approved":
                raise HTTPException(status_code=409, detail="Approve this test case first")
            plan = core._plan_from_live_case(case)
            if plan is None:
                grounded = core._grounded_draft(project_id, core.case_sentences(case.steps_json) or [case.title],
                                                case.expected_result or "", case.title[:120], None,
                                                f"approved test case '{case.title[:60]}'")
                if grounded is None:
                    raise HTTPException(status_code=422, detail="PIOS could not turn this test case into steps. Run Explore first or write the steps.")
                plan = grounded[1]
            title, expected = case.title, case.expected_result or ""
        steps = ut.steps_from_plan(plan)
        added = add_checks(db, rnd, [{"title": title[:300], "module": payload.module, "role": payload.role,
                                      "expected": expected[:2000], "steps": steps[:12000]}])
        audit(db, project_id, "checks_added", rnd.id, {"count": 1, "from": payload.kind})
        db.commit()
        return check_view(added[0], roles_of(db, project_id))

    @router.post("/rounds/{round_id}/checks/approve")
    def approve_checks(project_id: str, round_id: str, payload: ApproveIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        roles = roles_of(db, project_id)
        rows = {c.id: c for c in checks_of(db, rnd.id)}
        chosen = []
        for item in payload.checks:
            row = rows.get(item.id)
            if row is None:
                raise HTTPException(status_code=404, detail="Check not found")
            d = _load(row.definition_json)
            fp = ut.fingerprint(d, roles)
            if fp != item.fingerprint:
                raise HTTPException(status_code=409, detail=f"{row.ref} changed after you reviewed it. Review it again.")
            problem = ut.approval_problem(d, roles)
            if problem:
                raise HTTPException(status_code=409, detail=f"{row.ref}: {problem}")
            if d.get("writes_data") and not payload.confirm_data_changes:
                raise HTTPException(status_code=409, detail="Confirm the data changes these checks make before approving")
            chosen.append((row, fp))
        for row, fp in chosen:
            row.approval_status, row.approved_fingerprint = "approved", fp
        touch(rnd)
        audit(db, project_id, "checks_approved", rnd.id, {"checks": [r.ref for r, _ in chosen][:200], "count": len(chosen)})
        db.commit()
        return {"approved": len(chosen)}

    @router.post("/rounds/{round_id}/checks/unapprove")
    def unapprove_checks(project_id: str, round_id: str, payload: IdsIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        rows = [c for c in checks_of(db, rnd.id) if c.id in set(payload.ids)]
        for row in rows:
            row.approval_status, row.approved_fingerprint = "draft", None
        touch(rnd)
        audit(db, project_id, "checks_unapproved", rnd.id, {"count": len(rows)})
        db.commit()
        return {"unapproved": len(rows)}

    @router.post("/rounds/{round_id}/checks/review")
    def bulk_review(project_id: str, round_id: str, payload: BulkReviewIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        wanted = set(payload.ids)
        rows = [c for c in checks_of(db, rnd.id) if c.id in wanted and c.run_status == "done"]
        for row in rows:
            review = _load(row.review_json)
            review.update(result=payload.result, severity=payload.severity if payload.result in {"fail", "improve"} else None,
                          by="person", at=_now().isoformat())
            row.review_json = _dump(review)
        touch(rnd)
        audit(db, project_id, "checks_reviewed", rnd.id, {"count": len(rows), "result": payload.result})
        db.commit()
        return {"reviewed": len(rows)}

    @router.get("/rounds/{round_id}/checks/{check_id}")
    def read_check(project_id: str, round_id: str, check_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        return check_view(get_check(db, rnd, check_id), roles_of(db, project_id), full=True)

    @router.put("/rounds/{round_id}/checks/{check_id}")
    def update_check(project_id: str, round_id: str, check_id: str, payload: dict, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        row = get_check(db, rnd, check_id)
        d = ut.definition(ut.validate(ut.CheckIn, payload))
        if d["depends_on"]:
            earlier = {c.ref for c in checks_of(db, rnd.id) if c.position < row.position}
            if d["depends_on"] not in earlier:
                raise HTTPException(status_code=422, detail=f"{d['depends_on']} is not an earlier check in this round")
        if not ut.same_content(_load(row.definition_json), d):
            row.definition_json = _dump(d)
            row.approval_status, row.approved_fingerprint = "draft", None
            row.run_status, row.run_json, row.review_json = "not_run", "{}", "{}"
            touch(rnd)
            audit(db, project_id, "check_edited", rnd.id, {"check": row.ref})
            db.commit()
        return check_view(row, roles_of(db, project_id), full=True)

    @router.delete("/rounds/{round_id}/checks/{check_id}")
    def delete_check(project_id: str, round_id: str, check_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        row = get_check(db, rnd, check_id)
        dependants = [c.ref for c in checks_of(db, rnd.id) if _load(c.definition_json).get("depends_on") == row.ref]
        if dependants:
            raise HTTPException(status_code=409, detail=f"{', '.join(dependants[:5])} depend on this check")
        db.delete(row)
        touch(rnd)
        audit(db, project_id, "check_deleted", rnd.id, {"check": row.ref})
        db.commit()
        shutil.rmtree(round_dir(project_id, rnd.id) / check_id, ignore_errors=True)
        return {"deleted": check_id}

    @router.post("/rounds/{round_id}/checks/{check_id}/copy-roles", status_code=201)
    def copy_roles(project_id: str, round_id: str, check_id: str, payload: CopyRolesIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        row = get_check(db, rnd, check_id)
        d = _load(row.definition_json)
        base = {k: d[k] for k in ut.CheckIn.model_fields if k in d}
        group = d.get("group") or row.ref
        if not d.get("group"):
            row.definition_json = _dump({**d, "group": group})
        items = []
        for item in payload.roles:
            if item.role == d.get("role"):
                continue
            items.append({**base, "role": item.role, "access": item.access, "group": group,
                          "steps": item.steps or base["steps"], "write_exceptions": [], "source_key": ""})
        if not items:
            raise HTTPException(status_code=422, detail="Choose at least one other role")
        added = add_checks(db, rnd, items)
        audit(db, project_id, "checks_added", rnd.id, {"count": len(added), "copied_from": row.ref})
        db.commit()
        return {"added": len(added)}

    @router.put("/rounds/{round_id}/checks/{check_id}/review")
    def review_check(project_id: str, round_id: str, check_id: str, payload: dict, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        row = get_check(db, rnd, check_id)
        if row.run_status != "done":
            raise HTTPException(status_code=409, detail="Run this check before reviewing it")
        review = ut.validate(ut.ReviewIn, payload).model_dump()
        if review["result"] not in {"fail", "improve"}:
            review["severity"] = None
        previous = _load(row.review_json)
        review["actual"] = review["actual"] or previous.get("actual") or ""
        row.review_json = _dump({**review, "by": "person", "at": _now().isoformat()})
        touch(rnd)
        audit(db, project_id, "check_reviewed", rnd.id, {"check": row.ref, "result": review["result"]})
        db.commit()
        return check_view(row, roles_of(db, project_id), full=True)

    @router.post("/rounds/{round_id}/checks/{check_id}/suggest")
    def suggest(project_id: str, round_id: str, check_id: str, db: Session = Depends(get_db)):
        """A suggestion from the local model. Nothing is saved."""
        rnd = get_round(db, project_id, round_id)
        row = get_check(db, rnd, check_id)
        if row.run_status != "done":
            raise HTTPException(status_code=409, detail="Run this check first")
        try:
            raw, _meta = complete("ollama", ut.suggestion_prompt(_load(row.definition_json), _load(row.run_json)))
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(status_code=503, detail="The local AI model is not available. Start Ollama and try again.") from exc
        return ut.parse_suggestion(raw)

    @router.get("/rounds/{round_id}/checks/{check_id}/screenshots/{name}")
    def screenshot(project_id: str, round_id: str, check_id: str, name: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        row = get_check(db, rnd, check_id)
        run = _load(row.run_json)
        if name not in {s["file"] for s in run.get("screenshots") or []}:
            raise HTTPException(status_code=404, detail="Screenshot not found")
        path = shot_path(project_id, rnd.id, row.id, run, name)
        if path is None:
            raise HTTPException(status_code=404, detail="Screenshot not found")
        return FileResponse(path, media_type="image/png")

    def shot_path(project_id: str, round_id: str, check_id: str, run: dict, name: str) -> Path | None:
        folder = (round_dir(project_id, round_id) / check_id / str(run.get("attempt") or "") / "screens").resolve()
        path = (folder / name).resolve()
        return path if path.parent == folder and path.suffix == ".png" and path.is_file() else None

    @router.post("/rounds/{round_id}/run", status_code=202)
    def run_round(project_id: str, round_id: str, payload: RunIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        if not rnd.environment_id:
            raise HTTPException(status_code=422, detail="Choose the test website for this round first")
        env = core._runnable_environment(db, project_id, rnd.environment_id)
        roles = roles_of(db, project_id)
        rows = checks_of(db, rnd.id)
        approved = [c for c in rows if c.approval_status == "approved"
                    and c.approved_fingerprint == ut.fingerprint(_load(c.definition_json), roles)]
        if not approved:
            raise HTTPException(status_code=409, detail="Approve at least one check before running the round")
        if payload.scope == "pending":
            queue = [c for c in approved if c.run_status != "done"]
        elif payload.scope == "failed":
            queue = [c for c in approved if c.run_status == "done" and (
                _load(c.review_json).get("result") in {"fail", "blocked"} or _load(c.run_json).get("status") in {"FAIL", "BLOCKED"})]
        elif payload.scope == "selected":
            wanted = set(payload.ids)
            queue = [c for c in approved if c.id in wanted]
            if len(queue) != len(wanted):
                raise HTTPException(status_code=409, detail="Only approved checks can be run")
        else:
            queue = approved
        if not queue:
            raise HTTPException(status_code=409, detail="There are no checks to run for this choice")
        state = fresh_state(rnd) if payload.scope == "all" else _load(rnd.state_json)
        record = state.get("record_name") or f"QA-TEST-{_now().strftime('%Y%m%d-%H%M%S')}"
        plans = [ut.live_plan(_load(c.definition_json), record) for c in queue]
        core._require_test_writes(env, plans)
        try:
            core.RUNS.start(project_id, "live")
        except AlreadyRunning as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            for c in queue:
                c.run_status, c.run_json, c.review_json = "not_run", "{}", "{}"
            state["record_name"] = record
            rnd.state_json = _dump(state)
            rnd.status = "running"
            touch(rnd)
            audit(db, project_id, "run_started", rnd.id, {"scope": payload.scope, "checks": len(queue), "environment": env.name})
            db.commit()
            job = {"total": len(queue), "done": 0, "current": None, "pausing": False, "stopping": False}
            with _LOCK:
                _ACTIVE[rnd.id] = job
            threading.Thread(target=work, args=(project_id, rnd.id, [c.id for c in queue], job),
                             name=f"uat-{rnd.id[:8]}", daemon=True).start()
        except BaseException:
            with _LOCK:
                _ACTIVE.pop(rnd.id, None)
            core.RUNS.finish(project_id, "live", "failed", "The UAT Testing round could not start.")
            raise
        return round_view(db, rnd)

    def work(project_id: str, round_id: str, ids: list[str], job: dict) -> None:
        ended, detail = "failed", "The UAT Testing round stopped with an error."
        sessions = Path(tempfile.mkdtemp(prefix="pios-uat-"))
        browser = SharedBrowser()
        db = SessionFactory()
        try:
            rnd = db.get(UatTestRound, round_id)
            env = core._runnable_environment(db, project_id, rnd.environment_id)
            roles = roles_of(db, project_id)
            profile = core._load_profile(db, project_id)
            settings = _load(rnd.settings_json)
            credentials = core._credential_environment(db, project_id) if any(r["kind"] == "credential" for r in roles.values()) else {}
            saved = core.session_path(project_id, env.id)
            viewport = (settings["viewport_width"], settings["viewport_height"]) if settings.get("viewport_width") else None
            location = (settings["latitude"], settings["longitude"]) if settings.get("latitude") is not None else None
            state = _load(rnd.state_json)
            for check_id in ids:
                if job["pausing"] or core.RUNS.stop_requested(project_id, "live"):
                    break
                row = db.get(UatTestCheck, check_id)
                d = _load(row.definition_json)
                job["current"] = f"{row.ref} {d['title']}"
                row.run_status = "running"
                db.commit()
                blocked = None
                if d.get("depends_on"):
                    dep = db.scalar(select(UatTestCheck).where(UatTestCheck.round_id == round_id, UatTestCheck.ref == d["depends_on"]))
                    dep_run = _load(dep.run_json) if dep else {}
                    dep_result = _load(dep.review_json).get("result") if dep else None
                    if dep is None or dep.run_status != "done":
                        blocked = f"Depends on {d['depends_on']}, which has not run."
                    elif dep_result in {"fail", "blocked"} or (dep_result is None and dep_run.get("status") in {"FAIL", "BLOCKED"}):
                        blocked = f"Depends on {d['depends_on']}, which did not pass."
                attempt = uuid4().hex[:8]
                started = _now()
                if blocked:
                    run = {"status": "BLOCKED", "steps": [], "screenshots": [], "log": blocked, "signals": []}
                    actual = blocked
                else:
                    folder = round_dir(project_id, round_id) / check_id
                    shutil.rmtree(folder, ignore_errors=True)
                    context = RoundContext(
                        role=d.get("role") or None, roles=roles, created_ids=state.get("created_ids") or [],
                        values=state.get("values") or {}, write_exceptions=d.get("write_exceptions") or [],
                        linked_creates=bool(d.get("linked_creates")), viewport=viewport, location=location,
                        upload_dir=upload_dir(project_id), session_dir=sessions,
                        saved_session=saved if saved.is_file() else None, browser_ws=browser.ready())
                    plan = ut.live_plan(d, state["record_name"])
                    first_try = None
                    while True:
                        run_dir = folder / attempt
                        run_dir.mkdir(parents=True, exist_ok=True)
                        core.RUNS.set_dir(project_id, "live", run_dir)
                        outcome = run_live_plan(run_dir, env.base_url, env.name, plan, credentials, profile,
                                                should_stop=lambda: core.RUNS.stop_requested(project_id, "live"),
                                                round_context=context)
                        # A check that only reads is tried once more, so a slow moment is not reported as a failure.
                        if (first_try is not None or d.get("writes_data") or outcome.status != "FAIL"
                                or core.RUNS.stop_requested(project_id, "live")):
                            break
                        first_try = ut.outcome_text(outcome.status, outcome.steps, outcome.logs)
                        attempt = uuid4().hex[:8]
                    cut_short = outcome.status == "BLOCKED" or any(
                        (step.get("error") or "").startswith("Not run: stopped by user") for step in outcome.steps)
                    if core.RUNS.stop_requested(project_id, "live") and cut_short:
                        # A check cut short by Stop stays waiting, so Resume runs it again.
                        state["created_ids"] = list(dict.fromkeys([*(state.get("created_ids") or []), *outcome.created_ids]))
                        row.run_status = "not_run"
                        rnd.state_json = _dump(state)
                        db.commit()
                        break
                    if outcome.steps:
                        state["created_ids"] = list(dict.fromkeys([*(state.get("created_ids") or []), *outcome.created_ids]))[-5000:]
                        state["values"] = {k: v for k, v in outcome.values.items() if isinstance(v, (str, int, float, bool))}
                        records = state.setdefault("records", [])
                        known = {r.get("id") for r in records}
                        for change in outcome.changes:
                            if change.get("id") and change["id"] not in known and change["change"].startswith("POST"):
                                known.add(change["id"])
                                path = re.sub(r"\s*->.*", "", change["change"].removeprefix("POST "))
                                records.append({"id": change["id"], "module": d["module"], "name": f"{path} ({change['id']})"})
                        state["records"] = records[-2000:]
                    run = {"status": outcome.status, "steps": outcome.steps, "log": outcome.logs[:60000],
                           "screenshots": [{"label": label, "file": Path(p).name} for label, p, _f in outcome.screenshots],
                           "safety": outcome.network, "signals": ut.signals(outcome.steps)}
                    actual = ut.outcome_text(outcome.status, outcome.steps, outcome.logs)
                    if first_try is not None:
                        run["first_try"] = first_try
                        if outcome.status == "PASS":
                            actual = f"Passed on the second try. The first try found: {first_try}"[:4000]
                            run["signals"] = ["Passed only on the second try", *run["signals"]]
                run.update(attempt=attempt, finished_at=_now().isoformat(),
                           duration_ms=int((_now() - started).total_seconds() * 1000))
                row.run_json = _dump(run)
                row.review_json = _dump(ut.initial_review(d, run["status"], actual))
                row.run_status = "done"
                rnd.state_json = _dump(state)
                db.commit()
                job["done"] += 1
            # Closed before the round says it ended, so the next action is not refused while the browser shuts down.
            browser.close()
            stopped = core.RUNS.stop_requested(project_id, "live")
            ended = "stopped" if stopped or job["pausing"] else "finished"
            detail = f"Ran {job['done']} of {job['total']} checks."
            rnd.status = "paused" if job["pausing"] and not stopped else "stopped" if stopped else "finished"
        except Exception as exc:  # noqa: BLE001 - the round must always record how it ended
            logger.exception("UAT Testing round failed")
            db.rollback()
            rnd = db.get(UatTestRound, round_id)
            detail = f"The round stopped with an error ({type(exc).__name__})."
            if rnd is not None:
                rnd.status = "failed"
                for c in checks_of(db, round_id):
                    if c.run_status == "running":
                        c.run_status = "not_run"
        finally:
            try:
                rnd = db.get(UatTestRound, round_id)
                if rnd is not None:
                    state = _load(rnd.state_json)
                    state["last_run"] = {"ended": ended, "detail": detail, "at": _now().isoformat()}
                    rnd.state_json = _dump(state)
                    touch(rnd)
                    audit(db, project_id, "run_ended", round_id, {"ended": ended, "detail": detail})
                    db.commit()
            finally:
                db.close()
                browser.close()
                shutil.rmtree(sessions, ignore_errors=True)
                with _LOCK:
                    _ACTIVE.pop(round_id, None)
                core.RUNS.finish(project_id, "live", ended, detail)

    @router.post("/rounds/{round_id}/stop")
    def stop_round(project_id: str, round_id: str, payload: StopIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        job = active(rnd)
        if job is None:
            raise HTTPException(status_code=409, detail="This round is not running")
        if payload.pause:
            job["pausing"] = True
        else:
            job["stopping"] = True
            core.RUNS.request_stop(project_id, "live")
        return {"pausing": job["pausing"], "stopping": job["stopping"]}

    def results_for(db: Session, rnd: UatTestRound, require_review: bool) -> tuple[dict, dict[str, Path]]:
        roles = roles_of(db, rnd.project_id)
        views = [check_view(c, roles, full=True) for c in checks_of(db, rnd.id)]
        done = [v for v in views if v["run_status"] == "done"]
        waiting = [v for v in done if not v["review"].get("result")]
        if require_review and waiting:
            raise HTTPException(status_code=409, detail=f"Review the {len(waiting)} checks that still need a result first")
        env = db.get(Environment, rnd.environment_id) if rnd.environment_id else None
        finished = [v["run"].get("finished_at") for v in done if v["run"].get("finished_at")]
        tested = datetime.fromisoformat(max(finished)).strftime("%d %b %Y") if finished else ""
        settings = _load(rnd.settings_json)
        state = _load(rnd.state_json)
        not_run = [v for v in views if v["run_status"] != "done"]
        if not_run:
            settings = {**settings, "remaining": [*(settings.get("remaining") or []),
                                                  f"{len(not_run)} checks in this round were not run."][:200]}
        results, copies = ut.publishable(rnd.id, rnd.title, f"{env.name} · {env.base_url}" if env else "",
                                         settings, state, views, tested)
        by_ref = {v["ref"]: v for v in done}
        files = {}
        for source, target in copies:
            view = by_ref[target.rsplit("-", 1)[0]]
            path = shot_path(rnd.project_id, rnd.id, view["id"], view["run"], source)
            if path:
                files[target] = path
        for case in results["cases"]:
            case["screenshots"] = [s for s in case["screenshots"] if s in files]
        return results, files

    @router.post("/rounds/{round_id}/publish", status_code=201)
    def publish(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        results, files = results_for(db, rnd, True)
        key = results["round_key"]
        taken = db.scalar(select(UatRound.id).where(UatRound.project_id == project_id, UatRound.round_key == key))
        if taken:
            # Earlier publications stay as they were; a later one is a new version.
            results["round_key"] = f"{key[:60]}-{_now().strftime('%Y%m%d%H%M%S')}"
            results["title"] = f"{results['title'][:170]} ({_now().strftime('%d %b %H:%M')})"
        new_id = str(uuid4())
        folder = uat_results.folder_for(PROJECTS_ROOT, project_id, new_id)
        try:
            if files:
                folder.mkdir(parents=True, exist_ok=True)
                for name, path in files.items():
                    shutil.copy2(path, folder / name)
            body = _dump(results)
            db.add(UatRound(id=new_id, project_id=project_id, round_key=results["round_key"], title=results["title"],
                            file_hash=sha256_bytes(body.encode()), screenshots=len(files),
                            summary_json=_dump(uat_results.summarize(results)), results_json=body))
            rnd.published_round_id = new_id
            touch(rnd)
            audit(db, project_id, "published", rnd.id, {"uat_round": new_id, "checks": len(results["cases"])})
            db.commit()
        except BaseException:
            db.rollback()
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return {"uat_round_id": new_id, "checks": len(results["cases"])}

    @router.get("/rounds/{round_id}/report/{kind}")
    def report(project_id: str, round_id: str, kind: Literal["validation", "actions"], db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        project = core.get_project(db, project_id)
        results, files = results_for(db, rnd, False)
        content = ut.build_report(kind, project.name, results, files.get)
        audit(db, project_id, "report_exported", rnd.id, {"kind": kind})
        db.commit()
        name = "uat-validation-report" if kind == "validation" else "developer-action-required"
        return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{name}-{rnd.id[:8]}.docx"'})

    @router.get("/rounds/{round_id}/compare/{uat_round_id}")
    def compare(project_id: str, round_id: str, uat_round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        other = core._uat_round(db, project_id, uat_round_id)
        results, _files = results_for(db, rnd, False)
        return {"against": other.title, **ut.compare(results["cases"], _load(other.results_json).get("cases") or [])}

    @router.get("/rounds/{round_id}/compare-round/{other_id}")
    def compare_round(project_id: str, round_id: str, other_id: str, db: Session = Depends(get_db)):
        """Compares with another UAT Testing round, published or not. Used to see what a retest fixed or broke."""
        rnd, other = get_round(db, project_id, round_id), get_round(db, project_id, other_id)
        now, before = results_for(db, rnd, False)[0], results_for(db, other, False)[0]
        return {"against": other.title, **ut.compare(now["cases"], before["cases"])}

    uat_discovery.register(router, core, get_round=get_round, roles_of=roles_of, round_dir=round_dir, audit=audit, touch=touch)
    uat_build_api.register(router, core, get_round=get_round, roles_of=roles_of, round_dir=round_dir, upload_dir=upload_dir,
                           checks_of=checks_of, check_view=check_view, editable=editable, add_checks=add_checks,
                           audit=audit, touch=touch)
    app.include_router(router)
