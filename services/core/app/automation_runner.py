"""Runs an APPROVED Playwright script drafted by the Automation Engineer.

Safety rules (enforced by the caller in main.py and here):
- the script must be an approved automation finding for this exact test case;
- the target is the allowlisted, non-production environment base URL (via playwright config baseURL);
- credentials are injected as environment variables only; they are never written to the script or the log;
- every run gets its own folder, so evidence from an earlier run is never overwritten.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AgentFinding

REPO_ROOT = Path(__file__).resolve().parents[3]
PLAYWRIGHT_CLI = REPO_ROOT / "apps" / "web" / "node_modules" / "@playwright" / "test" / "cli.js"
BROWSERS_PATH = REPO_ROOT / ".playwright-browsers"
RUN_TIMEOUT_SECONDS = 240
HELPER_FILE = "pios-helpers.ts"
ANSI = re.compile(r"\x1b\[[0-9;]*m")
FAILED_STATUSES = {"failed", "timedOut", "interrupted"}


@dataclass
class AutomationOutcome:
    status: str  # PASS | FAIL | BLOCKED
    logs: str
    screenshot_path: Path | None


def approved_script(db: Session, project_id: str, test_case_id: str) -> AgentFinding | None:
    """Latest approved automation script for this test case, or None."""
    rows = db.scalars(
        select(AgentFinding)
        .where(AgentFinding.project_id == project_id, AgentFinding.kind == "automation", AgentFinding.approval_status == "approved")
        .order_by(AgentFinding.created_at.desc())
    ).all()
    for row in rows:
        if json.loads(row.payload_json or "{}").get("test_case_id") == test_case_id:
            return row
    return None


def _link_node_modules(run_dir: Path) -> None:
    """Scripts import '@playwright/test'; point the run folder at the app's installed copy (no copy, no download)."""
    link = run_dir / "node_modules"
    target = PLAYWRIGHT_CLI.parents[2]
    if link.exists():
        return
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        os.symlink(target, link, target_is_directory=True)


def _config_source(spec_name: str, base_url: str, report_path: Path, output_dir: Path) -> str:
    return f"""import {{ defineConfig }} from '@playwright/test';

export default defineConfig({{
  testDir: '.',
  testMatch: {json.dumps(spec_name)},
  outputDir: {json.dumps(str(output_dir))},
  timeout: 120000,
  expect: {{ timeout: 15000 }},
  retries: 0,
  workers: 1,
  reporter: [['json', {{ outputFile: {json.dumps(str(report_path))} }}]],
  use: {{
    baseURL: {json.dumps(base_url)},
    headless: true,
    viewport: {{ width: 1440, height: 900 }},
    actionTimeout: 15000,
    navigationTimeout: 30000,
    screenshot: 'on',
    trace: 'retain-on-failure',
  }},
}});
"""


def _walk_specs(suite: dict):
    yield from suite.get("specs", [])
    for child in suite.get("suites", []):
        yield from _walk_specs(child)


def _parse_report(report_path: Path) -> tuple[list[dict], list[str]]:
    """Returns (tests, load_errors) from Playwright's JSON report."""
    if not report_path.is_file():
        return [], []
    data = json.loads(report_path.read_text(encoding="utf-8"))
    errors = [ANSI.sub("", str(item.get("message") or "")).strip() for item in data.get("errors", []) if item.get("message")]
    tests: list[dict] = []
    for suite in data.get("suites", []):
        for spec in _walk_specs(suite):
            for test in spec.get("tests", []):
                results = test.get("results") or []
                if not results:
                    tests.append({"title": spec.get("title", ""), "status": "skipped", "error": None, "screenshot": None})
                    continue
                last = results[-1]
                message = (last.get("error") or {}).get("message")
                shots = [a.get("path") for a in last.get("attachments", []) if a.get("name") == "screenshot" and a.get("path")]
                tests.append({
                    "title": spec.get("title", ""),
                    "status": last.get("status", "skipped"),
                    "error": ANSI.sub("", message).strip() if message else None,
                    "screenshot": shots[-1] if shots else None,
                })
    return tests, errors


def run_automation_script(
    run_dir: Path,
    spec_path: Path,
    base_url: str,
    environment_name: str,
    file_name: str,
    extra_env: dict[str, str],
) -> AutomationOutcome:
    run_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(spec_path, run_dir / spec_path.name)
    helper = spec_path.with_name(HELPER_FILE)
    if helper.is_file():
        shutil.copy2(helper, run_dir / HELPER_FILE)
    header = [f"Automated run (Playwright) on {environment_name}", f"Script: {file_name}"]

    if not PLAYWRIGHT_CLI.is_file():
        return AutomationOutcome("BLOCKED", "\n".join(header + ["Result: BLOCKED", "Playwright is not installed in apps/web."]), None)
    try:
        _link_node_modules(run_dir)
    except (OSError, subprocess.CalledProcessError) as error:
        return AutomationOutcome("BLOCKED", "\n".join(header + ["Result: BLOCKED", f"Could not link Playwright: {type(error).__name__}"]), None)

    report_path = run_dir / "report.json"
    output_dir = run_dir / "test-results"
    config_path = run_dir / "playwright.config.ts"
    config_path.write_text(_config_source(spec_path.name, base_url, report_path, output_dir), encoding="utf-8")

    environment = os.environ.copy()
    environment.update(extra_env)
    environment["PLAYWRIGHT_BROWSERS_PATH"] = str(BROWSERS_PATH)
    environment["FORCE_COLOR"] = "0"
    command = ["node", str(PLAYWRIGHT_CLI), "test", "--config", str(config_path)]
    try:
        completed = subprocess.run(
            command, cwd=run_dir, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=RUN_TIMEOUT_SECONDS, env=environment, check=False,
        )
        runner_output = ANSI.sub("", (completed.stdout or "") + (completed.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        return AutomationOutcome("BLOCKED", "\n".join(header + ["Result: BLOCKED", f"The script did not finish within {RUN_TIMEOUT_SECONDS} seconds."]), None)
    except OSError as error:
        return AutomationOutcome("BLOCKED", "\n".join(header + ["Result: BLOCKED", f"Runner error: {type(error).__name__}"]), None)

    tests, load_errors = _parse_report(report_path)
    lines = list(header)
    if load_errors or not tests:
        lines += ["Result: BLOCKED", *(load_errors or ["Playwright produced no test results."])]
        return AutomationOutcome("BLOCKED", "\n".join(lines + ["", "--- runner output ---", runner_output[-8000:]]), None)

    failed = [t for t in tests if t["status"] in FAILED_STATUSES]
    if failed:
        status = "FAIL"
    elif all(t["status"] == "passed" for t in tests):
        status = "PASS"
    else:
        status = "BLOCKED"
    shot = next((Path(t["screenshot"]) for t in (failed or tests) if t.get("screenshot")), None)
    lines.append(f"Result: {status}")
    for test in tests:
        lines.append(f"Test: {test['title']} — {test['status']}")
        if test.get("error"):
            lines.append(f"Error: {test['error'][:2000]}")
    lines += ["", "--- runner output ---", runner_output[-8000:]]
    return AutomationOutcome(status, "\n".join(lines), shot if shot and shot.is_file() else None)
