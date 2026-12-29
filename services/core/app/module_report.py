"""One Word report that merges Live QA results (Confirmed) with Exploratory Tester findings (Suggested).

Live QA rows come from approved test cases: each screen check in the execution log becomes a row.
Exploratory rows come from explorer runs: every failed check becomes a Suggested row, with its screenshot.
"""
from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .config import PROJECTS_ROOT
from .screen_planner import default_test_type

SCREEN_LINE = re.compile(r"^Screen (\d+): (.*?) \((.*?)\) — (PASS|FAIL|BLOCKED|NEEDS EXPECTATION)\s*$")
CHECK_LINE = re.compile(r"^\s+\[(PASS|FAIL|NEEDS EXPECTATION)\] (.*?) — (.*)$")
CONFIRMED = "Confirmed (Live QA)"
SUGGESTED = "Suggested (Exploratory)"
VERDICT = {"PASS": "Pass", "FAIL": "Fail", "BLOCKED": "Blocked", "NEEDS EXPECTATION": "Not verified"}
COLORS = {"Pass": "1E7B34", "Fail": "B42318", "Blocked": "B54708", "Note": "5B6B7F"}


@dataclass
class ReportRow:
    source: str
    screen: str
    what_i_did: str
    expected: str
    actual: str
    result: str
    evidence: str = ""
    image: Path | None = None
    test_type: str = "Functional"


@dataclass
class ModuleReport:
    rows: list[ReportRow] = field(default_factory=list)
    cases: int = 0
    live_runs: int = 0
    explore_runs: int = 0
    explore_checks: int = 0


def parse_live_logs(logs: str, case_title: str, execution_id: str, screenshot: Path | None) -> list[ReportRow]:
    """Turns a Live QA log into one row per screen check. Screen lines show the path; check lines show what was verified."""
    rows: list[ReportRow] = []
    current: tuple[str, str] | None = None
    for line in (logs or "").splitlines():
        screen = SCREEN_LINE.match(line)
        if screen:
            current = (screen.group(3), screen.group(2))
            if screen.group(4) == "BLOCKED":
                rows.append(ReportRow(CONFIRMED, screen.group(3), f"{case_title}: open {screen.group(2)}", "Screen can be checked", "Blocked before checks ran", "Blocked", execution_id, screenshot))
            continue
        check = CHECK_LINE.match(line)
        if check and current:
            verdict = VERDICT[check.group(1)]
            rows.append(ReportRow(
                CONFIRMED, current[0], f"{case_title} · {current[1]}: {check.group(2)}", check.group(2),
                check.group(3), verdict, execution_id, screenshot if verdict == "Fail" else None,
            ))
    return rows


def explore_rows(result: dict, run_id: str, run_dir: Path) -> tuple[list[ReportRow], int]:
    """Failed checks from one explorer run become Suggested rows. Returns the rows and the number of checks run."""
    rows: list[ReportRow] = []
    checks = 0
    site = {"path": "Whole site", "heading": "site-wide", "rows": result.get("site_rows") or []}
    for screen in [site, *(result.get("screens") or [])]:
        for row in screen.get("rows") or []:
            checks += 1
            if row.get("result") != "Fail":
                continue
            shot = row.get("screenshot") or screen.get("screenshot")
            image = None
            if shot:
                candidate = run_dir / Path(shot).name  # screenshots are kept next to result.json, whatever path the runner saw
                image = candidate if candidate.is_file() else None
            rows.append(ReportRow(
                SUGGESTED, f"{screen.get('path')} ({screen.get('heading') or 'screen'})", str(row.get("action", "")),
                str(row.get("expected", "")), str(row.get("actual", "")), "Fail", f"explorer run {run_id[:8]}", image,
                default_test_type(row),
            ))
    return rows, checks


def collect(db: Session, project_id: str, test_case_ids: list[str] | None = None) -> ModuleReport:
    report = ModuleReport()
    executions = db.scalars(
        select(models.Execution)
        .where(models.Execution.project_id == project_id, models.Execution.db_check_result == "live_run")
        .order_by(models.Execution.executed_at.desc())
    ).all()
    latest: dict[str, models.Execution] = {}
    for execution in executions:
        if test_case_ids and execution.test_case_id not in test_case_ids:
            continue
        latest.setdefault(execution.test_case_id, execution)
    titles = {c.id: c.title for c in db.scalars(select(models.TestCase).where(models.TestCase.id.in_(list(latest)))).all()} if latest else {}
    for case_id, execution in latest.items():
        report.cases += 1
        report.live_runs += 1
        shot = Path(execution.screenshot_path) if execution.screenshot_path and Path(execution.screenshot_path).is_file() else None
        report.rows.extend(parse_live_logs(execution.logs or "", titles.get(case_id, "Test case"), execution.id, shot))

    seen_fail: set[tuple[str, str]] = set()
    runs = db.scalars(
        select(models.AgentRun)
        .where(models.AgentRun.project_id == project_id, models.AgentRun.agent_name == "explorer_agent")
        .order_by(models.AgentRun.created_at.desc())
    ).all()
    for run in runs:
        run_dir = (PROJECTS_ROOT / project_id / "explore" / run.id).resolve()
        state = run_dir / "result.json"
        if not state.is_file():
            continue
        payload = json.loads(state.read_text(encoding="utf-8"))
        report.explore_runs += 1
        rows, checks = explore_rows(payload.get("result") or {}, run.id, run_dir)
        report.explore_checks += checks
        for row in rows:
            key = (row.screen, row.what_i_did)
            if key in seen_fail:
                continue
            seen_fail.add(key)
            report.rows.append(row)
    return report


def build_docx(report: ModuleReport, project_name: str) -> bytes:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.shared import Inches, Pt, RGBColor

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(9.5)
    doc.add_heading(f"Module test report — {project_name}", level=0)

    failed = sum(1 for r in report.rows if r.result == "Fail" and r.source == CONFIRMED)
    passed = sum(1 for r in report.rows if r.result == "Pass" and r.source == CONFIRMED)
    suggested = sum(1 for r in report.rows if r.source == SUGGESTED)
    summary = [
        ("Date", datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")),
        ("Confirmed (Live QA)", f"{report.cases} approved test cases · {passed} checks pass · {failed} checks fail"),
        ("Suggested (Exploratory)", f"{report.explore_runs} explorer runs · {report.explore_checks} automatic checks · {suggested} problems to verify"),
        ("How to read this", "Confirmed rows come from approved test cases with precise steps: treat a Fail as a real defect after review. Suggested rows came from the automatic scan: check them by hand before raising a defect."),
    ]
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Grid Accent 1"
    for key, value in summary:
        cells = table.add_row().cells
        cells[0].text, cells[1].text = key, value
        cells[0].paragraphs[0].runs[0].bold = True

    doc.add_heading("Results", level=1)
    if not report.rows:
        doc.add_paragraph("No Live QA results or exploratory findings yet. Run a Live QA plan or the Exploratory Tester first.")
    else:
        table = doc.add_table(rows=1, cols=8)
        table.style = "Light Grid Accent 1"
        table.alignment = WD_TABLE_ALIGNMENT.LEFT
        for cell, title in zip(table.rows[0].cells, ["Source", "Type", "Screen", "What I did", "Should happen", "What happened", "Result", "Evidence"]):
            cell.text = title
            cell.paragraphs[0].runs[0].bold = True
        for row in report.rows:
            cells = table.add_row().cells
            cells[0].text = row.source
            cells[1].text = row.test_type
            cells[2].text = row.screen
            cells[3].text = row.what_i_did
            cells[4].text = row.expected
            cells[5].text = row.actual
            cells[6].text = row.result
            run = cells[6].paragraphs[0].runs[0]
            run.bold = True
            run.font.color.rgb = RGBColor.from_string(COLORS.get(row.result, "5B6B7F"))
            cells[7].text = row.evidence

        images = [r for r in report.rows if r.image is not None]
        if images:
            doc.add_heading("Screenshots of failures", level=1)
            for row in images:
                doc.add_paragraph(f"{row.screen}: {row.what_i_did}")
                doc.add_picture(str(row.image), width=Inches(6.0))

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
