"""Record a flow by doing it once: a person clicks through the task in a visible browser and PIOS writes the steps.

safe_recorder.cjs records screens opened, buttons clicked, values typed and choices picked (names and values only,
never selectors, and never anything on a sign-in screen or in a password, PIN, OTP or secret field). This module turns
those events into step lines for the normal parser, so the result is an ordinary draft that a person reviews, adds
expected results to, and approves. Typed values containing QA-TEST become {{record_name}}, so every run uses a fresh
name; a choice picked from a list is kept as it is.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .live_runner import BROWSERS_PATH, NODE_MODULES, credential_key
from .run_control import run_process

RECORDER = Path(__file__).with_name("safe_recorder.cjs")
MARKER = "PIOS_RECORD_RESULT "
MAX_SECONDS = 900
WRITE_WORDS = re.compile(r"\b(save|create|submit|update|delete|remove|deactivate|approve|reject|place|post|book|confirm)\b", re.I)
RECORD_ID = re.compile(r"/(?:\d{2,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[a-z]+-\d{2,})(?=/|$|\?)", re.I)
FOLLOW_MS = 3000


@dataclass
class Recording:
    status: str  # RECORDED | EMPTY | BLOCKED
    message: str
    text: str = ""
    notes: list[str] = field(default_factory=list)
    events: int = 0
    blocked_writes: int = 0


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").replace("=", " ").replace(":", " ")).strip()[:80]


def events_to_lines(events: list[dict]) -> tuple[str, list[str]]:
    """Step lines from recorded events. A link (or typed address) starts a new step; a button that changes the
    screen continues the same step, because the runner follows the app wherever the click leads."""
    started = next((i for i, event in enumerate(events) if event.get("type") == "recording_started"), -1)
    events = [event for event in events[started + 1:] if not event.get("sign_in") or event.get("type") == "open"]
    lines: list[str] = []
    notes: list[str] = []
    steps = 0
    current_path: str | None = None
    last_click: dict | None = None
    pending: list[str] = []
    marked_values = False
    secrets = 0

    def open_step(route: str) -> None:
        nonlocal steps, current_path
        flush()
        if lines and lines[-1].startswith("Open "):
            del lines[-2:]  # the previous screen was only passed through
            steps -= 1
        steps += 1
        current_path = route
        lines.extend(["", f"Open {route} as Step {steps}"])
        if RECORD_ID.search(route):
            notes.append(f"Step {steps} opens {route}, which looks like one specific record. Runs will open that same record.")

    def flush() -> None:
        lines.extend(pending)
        pending.clear()

    for event in events:
        kind = event.get("type")
        if kind == "open":
            route = str(event.get("path") or "/")
            if route == current_path:
                continue
            followed = last_click is not None and 0 <= (event.get("at") or 0) - (last_click.get("at") or 0) <= FOLLOW_MS
            if followed and not last_click.get("link"):
                current_path = route  # the button led here; the same step continues on this screen
                last_click = None
                continue
            if followed and last_click.get("link") and pending and pending[-1] == f"Click {last_click['target']}":
                pending.pop()  # the new step opens the address directly, so the link click is not needed
            open_step(route)
            last_click = None
            continue
        if current_path is None:
            open_step(str(event.get("path") or "/"))
        if kind == "secret_skipped":
            secrets += 1
            continue
        if kind == "click":
            target = _clean(event.get("target"))
            if not target:
                continue
            if WRITE_WORDS.search(target):
                pending.append(f"Writes: clicks '{target}'")
            pending.append(f"Click {target}")
            last_click = {**event, "target": target}
        elif kind in {"fill", "select"}:
            label = _clean(event.get("label"))
            value = str(event.get("value") or "").strip()
            if not label:
                notes.append("A field without a visible name was typed into; it was not recorded.")
                continue
            if kind == "fill" and "qa-test" in value.lower():
                value, marked_values = "{{record_name}}", True
            if not value:
                continue
            verb = "Fill" if kind == "fill" else "Select"
            # Typing into the same field again replaces the earlier value.
            pending[:] = [line for line in pending if not line.startswith(f"{verb} {label} = ")]
            pending.append(f"{verb} {label} = {value.replace(chr(10), ' ')[:200]}")
    flush()
    if secrets:
        notes.append(f"{secrets} password, PIN or secret field(s) were not recorded. The run signs in with the saved login.")
    if marked_values:
        notes.append("Values that contained QA-TEST were replaced with the run's record name, so each run makes a new test record.")
    return "\n".join(lines).strip(), notes


def _parse(stdout: str) -> dict | None:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except json.JSONDecodeError:
                return None
    return None


def record_flow(run_dir: Path, base_url: str, api_origin: str | None, allow_test_writes: bool, login_role: str | None,
                credentials: dict[str, str], should_stop: Callable[[], bool], headless: bool = False,
                max_seconds: int = MAX_SECONDS, storage_state: Path | None = None) -> Recording:
    if not (NODE_MODULES / "playwright").is_dir() or not RECORDER.is_file():
        return Recording("BLOCKED", "Playwright is not installed in apps/web.")
    environment = os.environ.copy()
    for key in ("QA_OS_LOGIN_USER", "QA_OS_LOGIN_PASS"):
        environment.pop(key, None)
    if login_role:
        key = credential_key(login_role)
        user, password = credentials.get(f"PIOS_USER_{key}"), credentials.get(f"PIOS_PASS_{key}")
        if not user or not password:
            return Recording("BLOCKED", f"No saved credential for role {login_role}. Add one named {login_role} under Credentials.")
        environment.update({"QA_OS_LOGIN_USER": user, "QA_OS_LOGIN_PASS": password})
    run_dir.mkdir(parents=True, exist_ok=True)
    environment.update({
        "QA_OS_TARGET_URL": base_url,
        "QA_OS_API_ORIGIN": api_origin or "",
        "QA_OS_RECORD_WRITES": "1" if allow_test_writes else "0",
        "QA_OS_RECORD_OUT_DIR": str(run_dir),
        "QA_OS_RECORD_MAX_SECONDS": str(max_seconds),
        **({"QA_OS_STORAGE_STATE": str(storage_state)} if storage_state and storage_state.is_file() else {}),
        "QA_OS_RECORD_HEADLESS": "1" if headless else "0",
        "QA_OS_NODE_MODULES": str(NODE_MODULES),
        "PLAYWRIGHT_BROWSERS_PATH": str(BROWSERS_PATH),
        "FORCE_COLOR": "0",
    })
    try:
        completed = run_process(["node", str(RECORDER)], run_dir, environment, max_seconds + 60, should_stop)
    except OSError as error:
        return Recording("BLOCKED", f"Recorder error: {type(error).__name__}")
    result = _parse(completed.stdout)
    if result is None:
        tail = (completed.stderr or "").strip()[-400:]
        return Recording("BLOCKED", "The recorder produced no result." + (f" {tail}" if tail else ""))
    if result.get("fatal"):
        return Recording("BLOCKED", f"Recording stopped: {result['fatal']}")
    if login_role and result.get("signed_in") is False:
        return Recording("BLOCKED", "Sign-in with the saved login did not complete, so nothing was recorded.")
    text, notes = events_to_lines(result.get("events") or [])
    if result.get("blocked_writes"):
        notes.append(f"{result['blocked_writes']} save request(s) were blocked while recording"
                     + (" because they did not carry QA-TEST." if allow_test_writes else " because saving was not allowed for this recording."))
    if result.get("blocked_offsite"):
        notes.append(f"{result['blocked_offsite']} request(s) to other sites were blocked.")
    if not text:
        return Recording("EMPTY", "Nothing was recorded. Open a screen and use it, then stop the recording.", notes=notes,
                         events=len(result.get("events") or []))
    return Recording("RECORDED", f"Recorded {text.count(chr(10) + 'Open ') + 1} screen(s).", text, notes,
                     len(result.get("events") or []), int(result.get("blocked_writes") or 0))
