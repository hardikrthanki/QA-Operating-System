"""Exploratory testing (Level 1): rule-based, independent of test cases.

safe_explorer.cjs signs in, discovers screens through links, menus and navigation buttons, and runs
fixed safe probes on each screen (error text, server errors, label typos, empty screens, search with no
matches, saving an empty "New" form). Every write request is aborted after sign-in, so exploring
cannot change data. Results become a report plus pending findings that a person reviews.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field, field_validator, model_validator

from .live_runner import BROWSERS_PATH, NODE_MODULES, ROLE_PATTERN, credential_key
from .run_control import STOP_GRACE_SECONDS, run_process
from .screen_planner import default_test_type, plan_for_screen

EXPLORER = Path(__file__).with_name("safe_explorer.cjs")
MARKER = "PIOS_EXPLORE_RESULT "
MAX_MINUTES = 8
ALL_CHECKS = ("performance", "accessibility", "responsive", "security", "usability", "validation")


def _same_site_path(value: str) -> str:
    value = (value or "/").strip()
    if not value.startswith("/") or value.startswith("//") or "://" in value or "\\" in value or len(value) > 300:
        raise ValueError("Path must start with / and stay on this site, for example /organisation/masters/zones")
    return value


class ExploreConfig(BaseModel):
    login_role: str | None = Field(default=None, max_length=40)
    demo_account: str | None = Field(default=None, max_length=60)
    # Label of the demo sign-in button; filled from the project's test profile when the run starts.
    demo_sign_in_button: str | None = Field(default=None, max_length=80)
    start_path: str = Field(default="/", max_length=300)
    seed_paths: list[str] = Field(default_factory=list, max_length=20)
    max_screens: int = Field(default=25, ge=1, le=60)
    max_minutes: int = Field(default=5, ge=1, le=MAX_MINUTES)
    checks: list[str] = Field(default_factory=lambda: list(ALL_CHECKS), max_length=len(ALL_CHECKS))

    @field_validator("checks")
    @classmethod
    def _checks(cls, values: list[str]) -> list[str]:
        unknown = [value for value in values if value not in ALL_CHECKS]
        if unknown:
            raise ValueError(f"Unknown check(s): {', '.join(unknown)}. Allowed: {', '.join(ALL_CHECKS)}")
        return list(dict.fromkeys(values))

    @field_validator("start_path")
    @classmethod
    def _start(cls, value: str) -> str:
        return _same_site_path(value)

    @field_validator("seed_paths")
    @classmethod
    def _seeds(cls, values: list[str]) -> list[str]:
        return [_same_site_path(value) for value in values if value.strip()]

    @field_validator("login_role")
    @classmethod
    def _role(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not ROLE_PATTERN.fullmatch(value):
            raise ValueError("Role name may use letters, digits, spaces, hyphens and underscores")
        return value

    @field_validator("demo_account", "demo_sign_in_button")
    @classmethod
    def _demo(cls, value: str | None) -> str | None:
        return value.strip() if value and value.strip() else None

    @model_validator(mode="after")
    def _one_sign_in(self) -> "ExploreConfig":
        if self.login_role and self.demo_account:
            raise ValueError("Choose either a saved credential or a demo account for sign-in, not both")
        return self


@dataclass
class ExploreOutcome:
    status: str  # COMPLETED | BLOCKED
    message: str
    report_md: str
    screens: list[dict] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    visited_paths: list[str] = field(default_factory=list)
    remaining_queue: list[dict] = field(default_factory=list)


def _cell(value: object) -> str:
    return str(value or "").replace("|", "\\|").replace("\n", " ").strip()


def _parse(stdout: str) -> dict | None:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except json.JSONDecodeError:
                return None
    return None


def _blocked(environment_name: str, base_url: str, message: str) -> ExploreOutcome:
    report = "\n".join([f"# Exploratory test report — {environment_name}", "", f"Site: {base_url}", "", "**Result: BLOCKED**", "", message])
    return ExploreOutcome("BLOCKED", message, report)


def enrich(result: dict, config: ExploreConfig, links: dict | None) -> None:
    """Tag every result row with its test type and attach the per-screen test plan."""
    checks = set(config.checks)
    for row in result.get("site_rows") or []:
        row["test_type"] = default_test_type(row)
    for screen in result.get("screens") or []:
        for row in screen.get("rows", []):
            row["test_type"] = default_test_type(row)
        screen["plan"] = plan_for_screen(screen, links or {}, checks)


def _finding(row: dict, screen: dict) -> dict:
    shot = row.get("screenshot") or screen.get("screenshot")
    return {
        "severity": row.get("severity", "minor"),
        "test_type": row.get("test_type", "Functional"),
        "title": row.get("title") or row.get("action", "Check failed"),
        "screen": screen.get("heading") or screen.get("path"),
        "module": (screen.get("plan") or {}).get("module"),
        "path": screen.get("path", "/"),
        "via": screen.get("via", ""),
        "what_i_did": row.get("action", ""),
        "expected": row.get("expected", ""),
        "actual": row.get("actual", ""),
        "screenshot": Path(shot).name if shot else None,
    }


SITE_SCREEN = {"heading": "Whole site", "path": "/", "via": "Site-wide checks"}


def _tally(result: dict) -> tuple[dict, dict]:
    counts = {"Pass": 0, "Fail": 0, "Note": 0}
    by_type: dict[str, dict[str, int]] = {}
    rows = list(result.get("site_rows") or []) + [row for screen in result.get("screens") or [] for row in screen.get("rows", [])]
    for row in rows:
        verdict = row.get("result", "Note")
        counts[verdict] = counts.get(verdict, 0) + 1
        bucket = by_type.setdefault(row.get("test_type", "Functional"), {"Pass": 0, "Fail": 0, "Note": 0})
        bucket[verdict] = bucket.get(verdict, 0) + 1
    return counts, by_type


def _choices(link: dict) -> str:
    return "type-to-search field" if link.get("choices") is None else f"{link['choices']} choices listed"


def _sign_in(config: ExploreConfig) -> str:
    return f"demo account {config.demo_account}" if config.demo_account else (f"role {config.login_role}" if config.login_role else "none")


def build_report(environment_name: str, base_url: str, config: ExploreConfig, result: dict, links: dict | None = None) -> tuple[str, list[dict], dict]:
    enrich(result, config, links)
    screens = result.get("screens") or []
    site_rows = result.get("site_rows") or []
    findings = [_finding(row, SITE_SCREEN) for row in site_rows if row.get("result") == "Fail"]
    findings += [_finding(row, screen) for screen in screens for row in screen.get("rows", []) if row.get("result") == "Fail"]
    counts, by_type = _tally(result)
    login = result.get("login") or {}
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Exploratory test report — {environment_name}", "",
        f"- Site: {base_url}",
        f"- Date: {stamp}",
        "- Mode: read-only (every write request is blocked after sign-in, nothing is saved)",
        f"- Sign-in ({_sign_in(config)}): {login.get('status', 'UNKNOWN')} — {login.get('detail', '')}",
        f"- Screens checked: {len(screens)} (limit {config.max_screens}, {config.max_minutes} min)",
        f"- Stopped because: {result.get('stopped') or 'finished'}",
        f"- Test types run: {', '.join(config.checks) or 'basic checks only'}"
        + ("" if result.get("axe_available", True) else " (accessibility scanner not installed; basic checks used)"),
        f"- Write requests blocked: {result.get('blocked_writes', 0)}"
        + (f" ({', '.join(result.get('blocked_write_urls') or [])})" if result.get("blocked_write_urls") else ""),
        f"- Checks: {counts.get('Pass', 0)} passed, {counts.get('Fail', 0)} failed, {counts.get('Note', 0)} notes",
        "", "## Results by test type", "", "| Test type | Passed | Failed | Notes |", "|---|---|---|---|",
    ]
    for kind, tally in sorted(by_type.items()):
        lines.append(f"| {kind} | {tally.get('Pass', 0)} | {tally.get('Fail', 0)} | {tally.get('Note', 0)} |")
    lines += ["", "## Problems found", ""]
    if findings:
        lines += ["| # | Severity | Type | Screen | Problem |", "|---|---|---|---|---|"]
        for number, item in enumerate(findings, 1):
            lines.append(f"| {number} | {item['severity']} | {_cell(item['test_type'])} | {_cell(item['screen'])} ({_cell(item['path'])}) | {_cell(item['title'])} |")
    else:
        lines.append("No problems found by the automatic checks.")
    if site_rows:
        lines += ["", "## Site-wide checks", "", "| Type | What I did | What should happen | What happened | Result |", "|---|---|---|---|---|"]
        for row in site_rows:
            lines.append(f"| {_cell(row.get('test_type'))} | {_cell(row.get('action'))} | {_cell(row.get('expected'))} | {_cell(row.get('actual'))} | {_cell(row.get('result'))} |")
    lines += ["", "## Screens", ""]
    for screen in screens:
        plan = screen.get("plan") or {}
        lines += [f"### {screen.get('index')}. {screen.get('heading') or screen.get('path')} ({screen.get('path')})", "", f"Found via: {screen.get('via', '')}", ""]
        lines.append(f"- Module: {plan.get('module') or 'not identified from the screen (shared or settings screen)'}")
        if plan.get("needs"):
            lines.append(f"- Needs first: {', '.join(plan['needs'])}")
        for link in plan.get("field_links") or []:
            lines.append(f"- Field \"{_cell(link['field'])}\" comes from {link['module']} ({_choices(link)})")
        if plan.get("affected"):
            lines.append(f"- A change here affects: {', '.join(plan['affected'])}")
        form = screen.get("form") or {}
        if form.get("fields"):
            described = [f"{f['label']}{' *' if f.get('required') else ''} ({f.get('type') or f.get('tag')})" for f in form["fields"]]
            lines.append(f"- Form \"{_cell(form.get('button'))}\" fields: {_cell(', '.join(described))}")
        if plan.get("test_types"):
            lines += ["", "Test plan:", "", "| Test type | Why it applies | How it is covered |", "|---|---|---|"]
            for item in plan["test_types"]:
                lines.append(f"| {_cell(item['type'])} | {_cell(item['why'])} | {_cell(item['status'])} |")
        lines += ["", "| Type | What I did | What should happen | What happened | Result |", "|---|---|---|---|---|"]
        for row in screen.get("rows", []):
            lines.append(f"| {_cell(row.get('test_type'))} | {_cell(row.get('action'))} | {_cell(row.get('expected'))} | {_cell(row.get('actual'))} | {_cell(row.get('result'))} |")
        if screen.get("screenshot"):
            lines += ["", f"![Screen {screen.get('index')}]({Path(screen['screenshot']).name})"]
        for row in screen.get("rows", []):
            if row.get("screenshot") and row.get("screenshot") != screen.get("screenshot"):
                lines += ["", f"![{_cell(row.get('title') or row.get('action'))}]({Path(row['screenshot']).name})"]
        lines.append("")
    menus = result.get("menus_explored") or []
    if menus:
        lines += ["## Menus explored", ""]
        for menu in menus:
            lines.append(f"- **{_cell(menu.get('menu'))}**: {', '.join(_cell(item) for item in menu.get('items', []))}")
        lines.append("")
    stats = {
        "screens": len(screens), "passed": counts.get("Pass", 0), "failed": counts.get("Fail", 0), "notes": counts.get("Note", 0),
        "blocked_writes": result.get("blocked_writes", 0), "stopped": result.get("stopped"), "console_errors": result.get("console_errors", 0),
        "by_type": by_type,
    }
    return "\n".join(lines), findings, stats


RESULT_FILE = "result.json"
DOCX_FILE = "report.docx"
RESULT_COLORS = {"Pass": "1E7B34", "Fail": "B42318", "Note": "5B6B7F"}


def write_docx(run_dir: Path, environment_name: str, base_url: str, config: ExploreConfig, result: dict, findings: list[dict], stats: dict) -> Path:
    """Word report in the same layout as the module testing report: summary, problems, then each screen with its plan, results and screenshots."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.shared import Inches, Pt, RGBColor

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10)

    def grid(headers: list[str], rows: list[list[str]], verdict_column: int | None = None):
        table = doc.add_table(rows=1, cols=len(headers))
        table.style = "Light Grid Accent 1"
        table.alignment = WD_TABLE_ALIGNMENT.LEFT
        for cell, title in zip(table.rows[0].cells, headers):
            cell.text = title
            cell.paragraphs[0].runs[0].bold = True
        for values in rows:
            cells = table.add_row().cells
            for index, value in enumerate(values):
                cells[index].text = str(value or "")
            if verdict_column is not None and cells[verdict_column].paragraphs[0].runs:
                run = cells[verdict_column].paragraphs[0].runs[0]
                run.bold = True
                run.font.color.rgb = RGBColor.from_string(RESULT_COLORS.get(str(values[verdict_column]), "5B6B7F"))
        return table

    def result_rows(rows: list[dict]) -> list[list[str]]:
        return [[r.get("test_type", ""), r.get("action", ""), r.get("expected", ""), r.get("actual", ""), r.get("result", "Note")] for r in rows]

    doc.add_heading(f"Exploratory test report — {environment_name}", level=0)
    login = result.get("login") or {}
    summary = [
        ("Site", base_url),
        ("Date", datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")),
        ("Mode", "Read-only: every save request is blocked after sign-in; nothing is created or changed"),
        ("Sign-in", f"{_sign_in(config)}: {login.get('status', 'UNKNOWN')} — {login.get('detail', '')}"),
        ("Screens checked", f"{stats['screens']} (limit {config.max_screens}, time limit {config.max_minutes} min)"),
        ("Stopped because", str(stats.get("stopped") or "finished")),
        ("Test types run", ", ".join(config.checks) or "basic checks only"),
        ("Checks", f"{stats['passed']} passed, {stats['failed']} failed, {stats['notes']} notes"),
        ("Write requests blocked", str(stats.get("blocked_writes", 0))),
    ]
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Grid Accent 1"
    for key, value in summary:
        cells = table.add_row().cells
        cells[0].text, cells[1].text = key, value
        cells[0].paragraphs[0].runs[0].bold = True

    doc.add_heading("Results by test type", level=1)
    grid(["Test type", "Passed", "Failed", "Notes"], [[k, v.get("Pass", 0), v.get("Fail", 0), v.get("Note", 0)] for k, v in sorted((stats.get("by_type") or {}).items())])

    doc.add_heading("Problems found", level=1)
    if findings:
        grid(["#", "Severity", "Type", "Screen", "Problem"],
             [[n, f["severity"], f["test_type"], f"{f['screen']} ({f['path']})", f["title"]] for n, f in enumerate(findings, 1)])
    else:
        doc.add_paragraph("No problems found by the automatic checks.")

    if result.get("site_rows"):
        doc.add_heading("Site-wide checks", level=1)
        grid(["Type", "What I did", "What should happen", "What happened", "Result"], result_rows(result["site_rows"]), verdict_column=4)

    doc.add_heading("Screens", level=1)
    for screen in result.get("screens") or []:
        plan = screen.get("plan") or {}
        doc.add_heading(f"{screen.get('index')}. {screen.get('heading') or screen.get('path')} ({screen.get('path')})", level=2)
        doc.add_paragraph(f"Found via: {screen.get('via', '')}")
        facts = [f"Module: {plan.get('module') or 'not identified from the screen (shared or settings screen)'}"]
        if plan.get("needs"):
            facts.append(f"Needs first: {', '.join(plan['needs'])}")
        facts += [f"Field \"{link['field']}\" comes from {link['module']} ({_choices(link)})" for link in plan.get("field_links") or []]
        if plan.get("affected"):
            facts.append(f"A change here affects: {', '.join(plan['affected'])}")
        form = screen.get("form") or {}
        if form.get("fields"):
            described = [f"{f['label']}{' *' if f.get('required') else ''} ({f.get('type') or f.get('tag')})" for f in form["fields"]]
            facts.append(f"Form \"{form.get('button')}\" fields: {', '.join(described)}")
        for fact in facts:
            doc.add_paragraph(fact, style="List Bullet")
        if plan.get("test_types"):
            doc.add_paragraph().add_run("Test plan").bold = True
            grid(["Test type", "Why it applies", "How it is covered"], [[t["type"], t["why"], t["status"]] for t in plan["test_types"]])
        doc.add_paragraph().add_run("Results").bold = True
        grid(["Type", "What I did", "What should happen", "What happened", "Result"], result_rows(screen.get("rows", [])), verdict_column=4)
        shot = screen.get("screenshot")
        if shot and Path(shot).is_file():
            doc.add_picture(shot, width=Inches(6.0))
        for row in screen.get("rows", []):
            extra = row.get("screenshot")
            if extra and extra != shot and Path(extra).is_file():
                doc.add_paragraph(str(row.get("title") or row.get("action", "")))
                doc.add_picture(extra, width=Inches(3.0 if "mobile" in Path(extra).name else 6.0))

    menus = result.get("menus_explored") or []
    if menus:
        doc.add_heading("Menus explored", level=1)
        for menu in menus:
            doc.add_paragraph(f"{menu.get('menu')}: {', '.join(str(item) for item in menu.get('items', []))}", style="List Bullet")

    target = run_dir / DOCX_FILE
    doc.save(target)
    return target


def run_exploration(
    run_dir: Path,
    base_url: str,
    environment_name: str,
    config: ExploreConfig,
    credentials: dict[str, str],
    resume_state: dict | None = None,
    module_links: dict | None = None,
    should_stop: Callable[[], bool] = lambda: False,
    storage_state: Path | None = None,
    read_requests: list[str] | None = None,
) -> ExploreOutcome:
    if not (NODE_MODULES / "playwright").is_dir() or not EXPLORER.is_file():
        return _blocked(environment_name, base_url, "Playwright is not installed in apps/web.")
    login_user = login_pass = None
    if config.login_role:
        key = credential_key(config.login_role)
        login_user = credentials.get(f"PIOS_USER_{key}")
        login_pass = credentials.get(f"PIOS_PASS_{key}")
        if not login_user or not login_pass:
            return _blocked(environment_name, base_url, f"No saved credential for role {config.login_role}. Add one named {config.login_role} under Credentials.")

    run_dir.mkdir(parents=True, exist_ok=True)
    config_path = run_dir / "config.json"
    cfg_payload = config.model_dump()
    cfg_payload["read_requests"] = list(read_requests or [])
    if resume_state:
        cfg_payload["already_visited"] = list(resume_state.get("visited_paths") or [])
        cfg_payload["resume_queue"] = list(resume_state.get("remaining_queue") or [])
    config_path.write_text(json.dumps(cfg_payload), encoding="utf-8")
    environment = os.environ.copy()
    environment.update({
        "QA_OS_TARGET_URL": base_url,
        "QA_OS_EXPLORE_CONFIG": str(config_path),
        "QA_OS_EXPLORE_OUT_DIR": str(run_dir),
        "QA_OS_NODE_MODULES": str(NODE_MODULES),
        "PLAYWRIGHT_BROWSERS_PATH": str(BROWSERS_PATH),
        **({"QA_OS_STORAGE_STATE": str(storage_state)} if storage_state and storage_state.is_file() else {}),
        "FORCE_COLOR": "0",
    })
    environment.pop("QA_OS_LOGIN_USER", None)
    environment.pop("QA_OS_LOGIN_PASS", None)
    if login_user and login_pass:
        environment["QA_OS_LOGIN_USER"] = login_user
        environment["QA_OS_LOGIN_PASS"] = login_pass

    timeout = config.max_minutes * 60 + 90
    try:
        completed = run_process(["node", str(EXPLORER)], run_dir, environment, timeout, should_stop)
    except OSError as error:
        return _blocked(environment_name, base_url, f"Explorer error: {type(error).__name__}")
    if completed.ended == "timeout":
        return _blocked(environment_name, base_url, f"Exploration did not finish within {timeout} seconds, so it was ended.")
    if completed.ended == "force_stopped":
        return _blocked(environment_name, base_url, f"Stopped by user. The explorer did not stop within {STOP_GRACE_SECONDS} seconds, so it was ended; screens in progress were not reported.")

    result = _parse(completed.stdout)
    if result is None:
        tail = (completed.stderr or "").strip()[-600:]
        return _blocked(environment_name, base_url, "The explorer produced no result." + (f" {tail}" if tail else ""))
    if result.get("fatal"):
        return _blocked(environment_name, base_url, f"Explorer stopped: {result['fatal']}")
    login = result.get("login") or {}
    if login.get("status") == "BLOCKED":
        return _blocked(environment_name, base_url, f"Sign-in did not complete: {login.get('detail', '')}")

    report, findings, stats = build_report(environment_name, base_url, config, result, module_links)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / RESULT_FILE).write_text(json.dumps({"environment_name": environment_name, "base_url": base_url, "config": config.model_dump(), "result": result}), encoding="utf-8")
    write_docx(run_dir, environment_name, base_url, config, result, findings, stats)
    message = f"Checked {stats['screens']} screens: {stats['failed']} problems, {stats['notes']} notes. {stats['stopped'] or ''}".strip()
    return ExploreOutcome(
        "COMPLETED", message, report, result.get("screens") or [], findings, stats,
        visited_paths=list(result.get("visited_paths") or []),
        remaining_queue=list(result.get("remaining_queue") or []),
    )
