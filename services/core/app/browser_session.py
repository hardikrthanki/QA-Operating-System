"""Saved browser sessions for OTP / SSO sign-in on allowlisted non-production environments.

A person signs in once in a visible browser window (entering OTP / SSO themselves). Playwright's
storageState (cookies + localStorage) is saved under runtime_data/projects/<project_id>/sessions/<env_id>.json
and reused by Explorer, Record it, and End-to-End Flows until cleared or expired.
Session contents are never returned by any API endpoint.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .automation_runner import PLAYWRIGHT_CLI
from .config import PROJECTS_ROOT
from .run_control import STOP_FLAG, run_process

RUNNER = Path(__file__).with_name("safe_session_capture.cjs")
MARKER = "PIOS_SESSION_RESULT "
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass
class SessionCaptureOutcome:
    status: str  # SAVED | EMPTY | BLOCKED
    message: str
    cookies: int = 0
    origins: int = 0


def session_path(project_id: str, environment_id: str) -> Path:
    if not SAFE_ID.fullmatch(project_id) or not SAFE_ID.fullmatch(environment_id):
        raise ValueError("Invalid project or environment id")
    return PROJECTS_ROOT / project_id / "sessions" / f"{environment_id}.json"


def session_info(project_id: str, environment_id: str) -> dict:
    path = session_path(project_id, environment_id)
    empty = {"saved": False, "saved_at": None, "cookies": 0, "origins": 0, "expires_at": None, "expired": False}
    if not path.is_file():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        saved_at = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        cookies = data.get("cookies") or []
        # The latest cookie expiry is when the site stops accepting this sign-in at the latest; each run refreshes it.
        expiries = [float(c["expires"]) for c in cookies if isinstance(c.get("expires"), (int, float)) and c["expires"] > 0]
        expires_at = datetime.fromtimestamp(max(expiries), tz=timezone.utc) if expiries else None
        return {
            "saved": True,
            "saved_at": saved_at.isoformat(),
            "cookies": len(cookies),
            "origins": len(data.get("origins") or []),
            "expires_at": expires_at.isoformat() if expires_at else None,
            "expired": bool(expires_at and expires_at <= datetime.now(timezone.utc)),
        }
    except (OSError, json.JSONDecodeError, TypeError, ValueError, OverflowError):
        return empty


def delete_session(project_id: str, environment_id: str) -> bool:
    path = session_path(project_id, environment_id)
    if path.is_file():
        path.unlink()
        return True
    return False


def capture_session(
    run_dir: Path,
    target_path: Path,
    base_url: str,
    should_stop: Callable[[], bool] | None = None,
    headless: bool = False,
    max_seconds: int = 600,
) -> SessionCaptureOutcome:
    run_dir.mkdir(parents=True, exist_ok=True)
    if not PLAYWRIGHT_CLI.is_file():
        return SessionCaptureOutcome("BLOCKED", "Playwright is not installed in apps/web.")
    env = {
        **os.environ,
        "QA_OS_NODE_MODULES": str(PLAYWRIGHT_CLI.parents[2]),
        "PLAYWRIGHT_BROWSERS_PATH": os.environ.get("PLAYWRIGHT_BROWSERS_PATH", str(Path(__file__).resolve().parents[3] / ".playwright-browsers")),
        "QA_OS_TARGET_URL": base_url,
        "QA_OS_STORAGE_STATE": str(target_path),
        "QA_OS_STOP_FLAG": str(run_dir / STOP_FLAG),
        "QA_OS_SESSION_HEADLESS": "1" if headless else "0",
        "QA_OS_SESSION_MAX_MS": str(max(10, max_seconds) * 1000),
    }
    try:
        completed = run_process(["node", str(RUNNER)], run_dir, env, max_seconds + 30, should_stop)
    except OSError as error:
        return SessionCaptureOutcome("BLOCKED", f"Could not start browser sign-in: {type(error).__name__}")
    raw = None
    for line in reversed((completed.stdout or "").splitlines()):
        if line.startswith(MARKER):
            try:
                raw = json.loads(line[len(MARKER):])
                break
            except json.JSONDecodeError:
                pass
    try:
        (run_dir / "capture.log").write_text(
            f"ended={completed.ended}\n--- stderr (tail) ---\n{(completed.stderr or '')[-4000:]}\n--- stdout (tail) ---\n{(completed.stdout or '')[-4000:]}\n",
            encoding="utf-8",
        )
    except OSError:
        pass
    if raw is None:
        return SessionCaptureOutcome("BLOCKED", f"Browser sign-in ended ({completed.ended}) without reporting a result. Details are in its capture.log.")
    if raw.get("fatal"):
        return SessionCaptureOutcome("BLOCKED", f"Browser sign-in stopped: {raw['fatal']}")
    status = raw.get("status", "EMPTY")
    cookies, origins = int(raw.get("cookies") or 0), int(raw.get("origins") or 0)
    if status == "SAVED":
        return SessionCaptureOutcome("SAVED", f"Session saved ({cookies} cookie(s), {origins} origin(s)).", cookies, origins)
    return SessionCaptureOutcome("EMPTY", "No session cookies or storage were saved. Finish signing in before closing the browser.")
