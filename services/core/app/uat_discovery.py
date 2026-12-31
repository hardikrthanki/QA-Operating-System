"""Test plan and site map for a UAT Testing round. Both are kept as files in the round's folder."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import uat_plan
from . import uat_testing as ut
from .db import SessionFactory, get_db
from .live_runner import BROWSERS_PATH, NODE_MODULES, credential_key, same_site
from .models import UatTestRound
from .run_control import AlreadyRunning, run_process
from .traceability import ensure_analysis

logger = logging.getLogger("qa_os.uat_discovery")
MAPPER = Path(__file__).with_name("safe_site_mapper.cjs")
FOLDER = "discovery"
PREVIOUS = "previous-map"
MAX_SCREENS = 600
MAX_MINUTES = 120
_JOBS: dict[str, dict] = {}
_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_json(path: Path) -> dict | None:
    for _ in range(10):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (PermissionError, json.JSONDecodeError):
            time.sleep(0.05)
    return None


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def is_mapping(round_id: str) -> bool:
    with _LOCK:
        return round_id in _JOBS


def _role_file(folder: Path, role: str) -> Path:
    return folder / "site-map" / f"{hashlib.sha256(role.encode()).hexdigest()[:16]}.json"


def map_role(run_dir: Path, state_file: Path, base_url: str, role: dict, credentials: dict, profile,
             should_stop: Callable[[], bool], saved_session: Path | None = None,
             viewport=None, location=None, max_screens: int = MAX_SCREENS, max_minutes: int = MAX_MINUTES) -> dict:
    """Maps the website as one role, continuing from state_file when it exists."""
    state = read_json(state_file) or {}

    def blocked(detail: str) -> dict:
        state.update(ended="blocked", login={"status": "BLOCKED", "detail": detail})
        write_json(state_file, state)
        return state

    if not (NODE_MODULES / "playwright").is_dir() or not MAPPER.is_file():
        return blocked("Playwright is not installed in apps/web.")
    api_origin = profile.api_origin if profile else None
    if api_origin and not same_site(api_origin, base_url):
        return blocked(f"API origin {api_origin} is not on the same site as {base_url}.")
    kind, account = role.get("kind"), (role.get("account") or "").strip()
    env = os.environ.copy()
    for key in ("QA_OS_LOGIN_USER", "QA_OS_LOGIN_PASS", "QA_OS_STORAGE_STATE", "QA_OS_ROLE_SECRETS"):
        env.pop(key, None)
    if kind == "credential":
        key = credential_key(account)
        user, secret = credentials.get(f"PIOS_USER_{key}"), credentials.get(f"PIOS_PASS_{key}")
        if not user or not secret:
            return blocked(f"No saved login named {account}.")
        env.update(QA_OS_LOGIN_USER=user, QA_OS_LOGIN_PASS=secret)
    elif kind == "demo" and not (profile and profile.demo_sign_in_button):
        return blocked("Demo sign-in needs the label of the demo sign-in button. Set it in the project's test profile.")
    elif kind == "session":
        if not saved_session or not saved_session.is_file():
            return blocked("The saved browser sign-in is missing for this website.")
        env["QA_OS_STORAGE_STATE"] = str(saved_session)
    run_dir.mkdir(parents=True, exist_ok=True)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    config = run_dir / "config.json"
    config.write_text(json.dumps({
        "role": {"kind": kind, "account": account if kind == "demo" else ""},
        "api_origin": api_origin,
        "demo_sign_in_button": profile.demo_sign_in_button if profile else None,
        "read_requests": profile.read_requests if profile else [],
        "ignored_requests": profile.ignored_requests if profile else [],
        "error_texts": profile.error_texts if profile else [],
        "viewport": list(viewport) if viewport else None,
        "location": list(location) if location else None,
        # Each resume gets a fresh allowance on top of what was already mapped.
        "max_screens": len(state.get("screens") or []) + max_screens,
        "max_minutes": max_minutes,
    }), encoding="utf-8")
    env.update(QA_OS_TARGET_URL=base_url, QA_OS_MAP_CONFIG=str(config), QA_OS_MAP_OUT_DIR=str(run_dir),
               QA_OS_MAP_STATE=str(state_file), QA_OS_NODE_MODULES=str(NODE_MODULES),
               PLAYWRIGHT_BROWSERS_PATH=str(BROWSERS_PATH), FORCE_COLOR="0")
    try:
        done = run_process(["node", str(MAPPER)], run_dir, env, max_minutes * 60 + 300, should_stop, grace=45)
    except OSError as exc:
        return blocked(f"The site mapper could not start ({type(exc).__name__}).")
    state = read_json(state_file) or {}
    if done.ended in ("stopped", "force_stopped") and state.get("ended") != "finished":
        state["ended"] = "paused"
    elif done.ended == "timeout":
        state.update(ended="limit", limit="The site mapper ran out of time")
    elif not state.get("ended"):
        state.update(ended="failed", fatal=(done.stderr or "").strip()[-300:] or "The site mapper stopped unexpectedly.")
    state["current"] = None
    write_json(state_file, state)
    return state


class PlanIn(BaseModel):
    source_id: str = Field(min_length=1, max_length=36)


class MapIn(BaseModel):
    roles: list[str] = Field(default_factory=list, max_length=40)
    resume: bool = False


def site_screens(folder: Path, meta: dict | None) -> list[dict]:
    """One entry per screen across roles."""
    merged: dict[str, dict] = {}
    for role in (meta or {}).get("roles", []):
        state = read_json(_role_file(folder, role)) or {}
        for s in state.get("screens") or []:
            if s.get("error") or s.get("denied"):
                continue
            entry = merged.setdefault(s["key"], {"path": s.get("landed") or s["path"], "title": s.get("title") or s["path"],
                                                 "menu": s.get("menu") or [], "kind": s.get("kind"), "roles": []})
            if not entry["menu"] and s.get("menu"):
                entry["menu"] = s["menu"]
            entry["roles"].append(role)
    return list(merged.values())


def _summary(s: dict) -> dict:
    return {"key": s["key"], "path": s.get("landed") or s["path"], "title": s.get("title") or s["path"],
            "menu": s.get("menu") or [], "kind": s.get("kind"), "via": s.get("via"), "error": s.get("error"),
            "denied": s.get("denied"), "actions": len(s.get("actions") or []) + len(s.get("row_actions") or []),
            "forms": len(s.get("forms") or []), "tabs": len(s.get("tabs") or []),
            "fields": len(s.get("fields") or []) + sum(len(f.get("fields") or []) for f in s.get("forms") or [])}


def copy_discovery(source: Path, target: Path) -> None:
    """A retest starts with the same test plan, access rules and site map. Mapping again then shows what changed."""
    for name in ("plan.json", "access.json", "site-map.json"):
        if (source / FOLDER / name).is_file():
            (target / FOLDER).mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / FOLDER / name, target / FOLDER / name)
    if (source / FOLDER / "site-map").is_dir():
        shutil.copytree(source / FOLDER / "site-map", target / FOLDER / "site-map", dirs_exist_ok=True)


def role_states(folder: Path, previous: bool = False) -> dict[str, dict]:
    """What was mapped for each role, in the order the roles were mapped."""
    base = folder / PREVIOUS if previous else folder
    meta = read_json(base / "site-map.json")
    return {role: read_json(_role_file(base, role)) or {} for role in (meta or {}).get("roles", [])}


def keep_previous(folder: Path) -> None:
    """Moves a site map aside before the website is mapped again, so the two can be compared."""
    if not any((state.get("screens") or []) for state in role_states(folder).values()):
        return
    shutil.rmtree(folder / PREVIOUS, ignore_errors=True)
    (folder / PREVIOUS).mkdir(parents=True, exist_ok=True)
    shutil.copy2(folder / "site-map.json", folder / PREVIOUS / "site-map.json")
    shutil.copytree(folder / "site-map", folder / PREVIOUS / "site-map")


def register(router: APIRouter, core, *, get_round, roles_of, round_dir, audit, touch) -> None:
    def folder_of(rnd: UatTestRound) -> Path:
        return round_dir(rnd.project_id, rnd.id) / FOLDER

    def load_plan(rnd: UatTestRound) -> dict:
        plan = read_json(folder_of(rnd) / "plan.json")
        if plan is None:
            raise HTTPException(status_code=404, detail="This round has no test plan yet")
        return plan

    def plan_view(db: Session, rnd: UatTestRound, plan: dict) -> dict:
        folder = folder_of(rnd)
        screens = site_screens(folder, read_json(folder / "site-map.json"))
        return uat_plan.view(plan, list(roles_of(db, rnd.project_id)), screens)

    def save_plan(db: Session, rnd: UatTestRound, plan: dict, action: str, details: dict) -> dict:
        write_json(folder_of(rnd) / "plan.json", plan)
        touch(rnd)
        audit(db, rnd.project_id, action, rnd.id, details)
        db.commit()
        return plan_view(db, rnd, plan)

    @router.get("/rounds/{round_id}/plan")
    def read_plan(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        plan = read_json(folder_of(rnd) / "plan.json")
        return {"plan": plan_view(db, rnd, plan) if plan else None}

    @router.post("/rounds/{round_id}/plan", status_code=201)
    def create_plan(project_id: str, round_id: str, payload: PlanIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        source = core._get_project_source(db, project_id, payload.source_id)
        try:
            analysis = ensure_analysis(db, project_id, source)
            plan = uat_plan.build_plan(source, analysis)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="PIOS could not read this document") from exc
        if not plan["items"]:
            raise HTTPException(status_code=422, detail="PIOS found nothing to test in this document")
        with _LOCK:
            old = read_json(folder_of(rnd) / "plan.json")
            if old and old.get("roles_confirmed"):
                names = {r["name"] for r in uat_plan.document_roles(plan)}
                kept = {k: v for k, v in (old.get("role_map") or {}).items() if k in names}
                plan["role_map"] = kept
                plan["roles_confirmed"] = bool(names) and names <= set(kept)
            return {"plan": save_plan(db, rnd, plan, "plan_created", {"source": source.file_name, "items": len(plan["items"])})}

    @router.delete("/rounds/{round_id}/plan")
    def delete_plan(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        with _LOCK:
            load_plan(rnd)
            (folder_of(rnd) / "plan.json").unlink()
        audit(db, project_id, "plan_deleted", rnd.id)
        db.commit()
        return {"plan": None}

    @router.post("/rounds/{round_id}/plan/items", status_code=201)
    def add_item(project_id: str, round_id: str, payload: dict, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        item = ut.validate(uat_plan.NewItemIn, payload)
        with _LOCK:
            plan = load_plan(rnd)
            if len(plan["items"]) >= 1500:
                raise HTTPException(status_code=422, detail="This test plan is full")
            added = uat_plan.new_item(plan, item)
            return {"plan": save_plan(db, rnd, plan, "plan_item_added", {"item": added["id"]})}

    @router.post("/rounds/{round_id}/plan/status")
    def set_status(project_id: str, round_id: str, payload: uat_plan.StatusIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        with _LOCK:
            plan = load_plan(rnd)
            wanted = set(payload.ids)
            for item in plan["items"]:
                if item["id"] in wanted:
                    item["status"] = payload.status
            return {"plan": save_plan(db, rnd, plan, "plan_items_reviewed", {"count": len(wanted), "status": payload.status})}

    @router.put("/rounds/{round_id}/plan/items/{item_id}")
    def edit_item(project_id: str, round_id: str, item_id: str, payload: dict, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        changes = ut.validate(uat_plan.PlanItemIn, payload).model_dump()
        with _LOCK:
            plan = load_plan(rnd)
            item = next((i for i in plan["items"] if i["id"] == item_id), None)
            if item is None:
                raise HTTPException(status_code=404, detail="Plan item not found")
            if any(item.get(k) != v for k, v in changes.items() if k not in ("screen", "answer")):
                item["edited"] = True
            item.update(changes)
            return {"plan": save_plan(db, rnd, plan, "plan_item_edited", {"item": item_id})}

    @router.put("/rounds/{round_id}/plan/roles")
    def confirm_roles(project_id: str, round_id: str, payload: uat_plan.RoleMapIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        known = set(roles_of(db, project_id))
        unknown = sorted({v for v in payload.roles.values() if v and v not in known})
        if unknown:
            raise HTTPException(status_code=422, detail=f"Set up the role {unknown[0]} first")
        with _LOCK:
            plan = load_plan(rnd)
            plan["role_map"] = {k[:60]: v for k, v in payload.roles.items()}
            plan["roles_confirmed"] = True
            return {"plan": save_plan(db, rnd, plan, "plan_roles_confirmed", {"roles": len(plan["role_map"])})}

    @router.get("/rounds/{round_id}/prepared")
    def read_prepared(project_id: str, round_id: str, db: Session = Depends(get_db)):
        """How far the preparation is, without the plan or the screens themselves."""
        rnd = get_round(db, project_id, round_id)
        folder = folder_of(rnd)
        plan, meta = read_json(folder / "plan.json"), read_json(folder / "site-map.json")
        return {"plan": {"items": len(plan["items"]), "open": sum(i["status"] == "open" for i in plan["items"])} if plan else None,
                "map": map_status(rnd, meta) if meta else None,
                "access": bool((read_json(folder / "access.json") or {}).get("rules"))}

    # ---------- site map ----------
    def map_status(rnd: UatTestRound, meta: dict) -> str:
        with _LOCK:
            job = _JOBS.get(rnd.id)
        return "interrupted" if meta["status"] == "running" and job is None else meta["status"]

    def map_view(rnd: UatTestRound) -> dict | None:
        folder = folder_of(rnd)
        meta = read_json(folder / "site-map.json")
        if meta is None:
            return None
        with _LOCK:
            job = _JOBS.get(rnd.id)
        status = map_status(rnd, meta)
        roles = []
        for name in meta["roles"]:
            state = read_json(_role_file(folder, name)) or {}
            screens = state.get("screens") or []
            ended = state.get("ended")
            if job and job.get("role") == name:
                ended = "running"
            elif ended is None:
                ended = "waiting"
            roles.append({
                "role": name, "status": ended, "login": state.get("login"), "limit": state.get("limit"),
                "fatal": state.get("fatal"), "current": state.get("current"), "waiting": len(state.get("queue") or []),
                "screens": [_summary(s) for s in screens], "menus": state.get("menus") or [],
                "problems": (state.get("problems") or []) + [
                    {"where": s.get("landed") or s["path"], "what": s["error"]} for s in screens if s.get("error")],
                "blocked_writes": state.get("blocked_writes") or 0, "blocked_write_urls": state.get("blocked_write_urls") or [],
            })
        return {**meta, "status": status, "pausing": bool(job and job["pausing"]), "roles": roles}

    @router.get("/rounds/{round_id}/site-map")
    def read_map(project_id: str, round_id: str, db: Session = Depends(get_db)):
        return {"site_map": map_view(get_round(db, project_id, round_id))}

    @router.get("/rounds/{round_id}/site-map/screen")
    def read_screen(project_id: str, round_id: str, role: str, key: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        state = read_json(_role_file(folder_of(rnd), role)) or {}
        screen = next((s for s in state.get("screens") or [] if s["key"] == key), None)
        if screen is None:
            raise HTTPException(status_code=404, detail="Screen not found")
        return screen

    @router.post("/rounds/{round_id}/site-map", status_code=202)
    def start_map(project_id: str, round_id: str, payload: MapIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        if not rnd.environment_id:
            raise HTTPException(status_code=422, detail="Choose the test website for this round first")
        env = core._runnable_environment(db, project_id, rnd.environment_id)
        roles = roles_of(db, project_id)
        folder = folder_of(rnd)
        meta = read_json(folder / "site-map.json")
        if payload.resume:
            if meta is None:
                raise HTTPException(status_code=409, detail="There is no site map to resume")
            if meta.get("environment_id") != env.id or meta.get("base_url") != env.base_url:
                raise HTTPException(status_code=409, detail="The test website changed. Start a new site map.")
            chosen = [r for r in meta["roles"] if r in roles and (read_json(_role_file(folder, r)) or {}).get("ended") != "finished"]
            if not chosen:
                raise HTTPException(status_code=409, detail="Every role in this site map is finished")
        else:
            chosen = list(dict.fromkeys(payload.roles or list(roles)))
            if not chosen:
                raise HTTPException(status_code=422, detail="Add at least one role first")
            missing = [r for r in chosen if r not in roles]
            if missing:
                raise HTTPException(status_code=422, detail=f"Set up the role {missing[0]} first")
        try:
            core.RUNS.start(project_id, "live")
        except AlreadyRunning as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            if not payload.resume:
                keep_previous(folder)
                shutil.rmtree(folder / "site-map", ignore_errors=True)
                meta = {"roles": chosen, "environment_id": env.id, "environment": env.name, "base_url": env.base_url,
                        "started_at": _now()}
            for name in chosen:
                path = _role_file(folder, name)
                state = read_json(path)
                if state:
                    state.update(ended=None, fatal=None, limit=None)
                    write_json(path, state)
            meta.update(status="running", detail="")
            write_json(folder / "site-map.json", meta)
            audit(db, project_id, "site_map_started", rnd.id, {"roles": chosen, "resume": payload.resume, "environment": env.name})
            db.commit()
            job = {"role": None, "pausing": False}
            with _LOCK:
                _JOBS[rnd.id] = job
            threading.Thread(target=work, args=(project_id, rnd.id, chosen, job), name=f"map-{rnd.id[:8]}", daemon=True).start()
        except BaseException:
            with _LOCK:
                _JOBS.pop(rnd.id, None)
            core.RUNS.finish(project_id, "live", "failed", "The site map could not start.")
            raise
        return {"site_map": map_view(rnd)}

    def work(project_id: str, round_id: str, names: list[str], job: dict) -> None:
        folder = round_dir(project_id, round_id) / FOLDER
        run_dir = folder / "mapping"
        ended, detail, status = "failed", "The site map stopped with an error.", "failed"
        db = SessionFactory()
        try:
            rnd = db.get(UatTestRound, round_id)
            env = core._runnable_environment(db, project_id, rnd.environment_id)
            roles = roles_of(db, project_id)
            profile = core._load_profile(db, project_id)
            settings = json.loads(rnd.settings_json or "{}")
            credentials = core._credential_environment(db, project_id) if any(roles[n]["kind"] == "credential" for n in names) else {}
            saved = core.session_path(project_id, env.id)
            viewport = (settings["viewport_width"], settings["viewport_height"]) if settings.get("viewport_width") else None
            location = (settings["latitude"], settings["longitude"]) if settings.get("latitude") is not None else None
            base_url = env.base_url
            db.close()

            def should_stop() -> bool:
                return job["pausing"] or core.RUNS.stop_requested(project_id, "live")

            outcomes = []
            for name in names:
                if should_stop():
                    break
                job["role"] = name
                shutil.rmtree(run_dir, ignore_errors=True)
                run_dir.mkdir(parents=True, exist_ok=True)
                core.RUNS.set_dir(project_id, "live", run_dir)
                state = map_role(run_dir, _role_file(folder, name), base_url, roles[name], credentials, profile,
                                 should_stop, saved if saved.is_file() else None, viewport, location)
                outcomes.append(state.get("ended"))
                if state.get("ended") == "paused":
                    break
            if should_stop() or "paused" in outcomes:
                status, ended, detail = "paused", "stopped", "Paused. Resume to carry on where it stopped."
            elif all(o == "finished" for o in outcomes):
                status, ended, detail = "finished", "finished", "Every screen PIOS could reach was mapped."
            elif "limit" in outcomes:
                status, ended, detail = "paused", "stopped", "A limit was reached. Resume to map the rest."
            else:
                status, ended, detail = "partial", "finished", "Some roles could not be mapped. See each role for the reason."
        except Exception as exc:  # noqa: BLE001 - the map must always record how it ended
            logger.exception("Site map failed")
            detail = f"The site map stopped with an error ({type(exc).__name__})."
        finally:
            db.close()
            shutil.rmtree(run_dir, ignore_errors=True)
            try:
                meta = read_json(folder / "site-map.json")
                if meta:
                    meta.update(status=status, detail=detail, finished_at=_now())
                    write_json(folder / "site-map.json", meta)
                with SessionFactory() as session:
                    audit(session, project_id, "site_map_ended", round_id, {"status": status})
                    session.commit()
            finally:
                with _LOCK:
                    _JOBS.pop(round_id, None)
                core.RUNS.finish(project_id, "live", ended, detail)

    @router.post("/rounds/{round_id}/site-map/pause")
    def pause_map(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        with _LOCK:
            job = _JOBS.get(rnd.id)
            if job is None:
                raise HTTPException(status_code=409, detail="The site map is not running")
            job["pausing"] = True
        return {"pausing": True}

    @router.delete("/rounds/{round_id}/site-map")
    def delete_map(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        if is_mapping(rnd.id):
            raise HTTPException(status_code=409, detail="Pause the site map first")
        folder = folder_of(rnd)
        (folder / "site-map.json").unlink(missing_ok=True)
        shutil.rmtree(folder / "site-map", ignore_errors=True)
        shutil.rmtree(folder / PREVIOUS, ignore_errors=True)
        audit(db, project_id, "site_map_deleted", rnd.id)
        db.commit()
        return {"site_map": None}
