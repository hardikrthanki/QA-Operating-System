"""Running live checks and explorations: one of each kind per project, stoppable, with a confirmed outcome.

Stopping is two-stage. A stop request first writes stop.flag so the runner finishes the current screen
(or step) and reports what it did. If the process has not exited after STOP_GRACE_SECONDS it is ended,
together with the browser processes it started, and the outcome says it was force-stopped.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

STOP_FLAG = "stop.flag"
STOP_GRACE_SECONDS = 20
POLL_SECONDS = 0.5
KINDS = {"explore": "exploration", "live": "Live QA run", "record": "flow recording", "session": "browser sign-in"}


class AlreadyRunning(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class _Run:
    run_dir: Path | None
    started_at: str
    stop_requested_at: str | None = None


class RunRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[tuple[str, str], _Run] = {}
        self._last: dict[tuple[str, str], dict] = {}

    def start(self, project_id: str, kind: str, run_dir: Path | None = None) -> None:
        with self._lock:
            if (project_id, kind) in self._active:
                raise AlreadyRunning(f"A {KINDS[kind]} is already running for this project. Stop it or wait for it to finish.")
            self._active[(project_id, kind)] = _Run(run_dir, _now())

    def set_dir(self, project_id: str, kind: str, run_dir: Path) -> None:
        with self._lock:
            run = self._active.get((project_id, kind))
            if run:
                run.run_dir = run_dir
                if run.stop_requested_at:
                    _write_flag(run_dir)

    def is_running(self, project_id: str, kind: str) -> bool:
        with self._lock:
            return (project_id, kind) in self._active

    def any_running(self) -> bool:
        with self._lock:
            return bool(self._active)

    def stop_requested(self, project_id: str, kind: str) -> bool:
        with self._lock:
            run = self._active.get((project_id, kind))
            return bool(run and run.stop_requested_at)

    def request_stop(self, project_id: str, kind: str) -> bool:
        with self._lock:
            run = self._active.get((project_id, kind))
            if run is None:
                return False
            run.stop_requested_at = run.stop_requested_at or _now()
            if run.run_dir:
                _write_flag(run.run_dir)
            return True

    def finish(self, project_id: str, kind: str, ended: str, detail: str = "") -> None:
        """ended is finished | stopped | force_stopped | failed."""
        with self._lock:
            run = self._active.pop((project_id, kind), None)
            self._last[(project_id, kind)] = {
                "ended": ended, "detail": detail, "ended_at": _now(),
                "started_at": run.started_at if run else None,
                "stop_requested_at": run.stop_requested_at if run else None,
            }

    def status(self, project_id: str) -> dict:
        with self._lock:
            out = {}
            for kind in KINDS:
                run = self._active.get((project_id, kind))
                out[kind] = {
                    "running": run is not None,
                    "started_at": run.started_at if run else None,
                    "stop_requested": bool(run and run.stop_requested_at),
                    "last": self._last.get((project_id, kind)),
                }
            return out


def _write_flag(run_dir: Path) -> None:
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / STOP_FLAG).write_text("stop", encoding="utf-8")
    except OSError:
        pass


def _kill_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            process.kill()


@dataclass
class ProcessResult:
    stdout: str
    stderr: str
    ended: str  # finished | stopped | force_stopped | timeout


def run_process(args: list[str], cwd: Path, env: dict, timeout: float, should_stop: Callable[[], bool],
                grace: float = STOP_GRACE_SECONDS) -> ProcessResult:
    """Runs a runner process. When should_stop() turns true, asks it to stop via stop.flag, then ends it after grace."""
    extra = {"start_new_session": True} if os.name != "nt" else {}
    process = subprocess.Popen(args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding="utf-8", errors="replace", **extra)
    deadline = time.monotonic() + timeout
    stop_at: float | None = None
    while True:
        try:
            stdout, stderr = process.communicate(timeout=POLL_SECONDS)
            return ProcessResult(stdout or "", stderr or "", "stopped" if stop_at is not None else "finished")
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        if stop_at is None and should_stop():
            _write_flag(cwd)
            stop_at = now
        forced = stop_at is not None and now - stop_at > grace
        if forced or now > deadline:
            _kill_tree(process)
            stdout, stderr = process.communicate()
            return ProcessResult(stdout or "", stderr or "", "force_stopped" if forced else "timeout")
