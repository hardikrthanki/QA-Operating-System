from __future__ import annotations

import io
from pathlib import Path

from docx import Document

from app.module_report import CONFIRMED, SUGGESTED, ModuleReport, ReportRow, build_docx, explore_rows, parse_live_logs
from test_agents import _make_project

LOG = """Live check on QA
Screens: 2
Mode: read-only (write requests are blocked after sign-in)
Sign-in (demo account 9999000003): PASS — Signed in with demo account 9999000003
Write requests blocked: 0

Screen 1: Zones (/organisation/masters/zones) — PASS
  [PASS] HTTP status below 400 — HTTP 200
  [PASS] Shows "Zones" — found on screen

Screen 2: States (/organisation/masters/states) — FAIL
  [PASS] HTTP status below 400 — HTTP 200
  [FAIL] Shows "Districts" — not found on screen
"""


def test_live_log_becomes_one_confirmed_row_per_check():
    rows = parse_live_logs(LOG, "Zones smoke", "exec-1", None)
    assert [r.result for r in rows] == ["Pass", "Pass", "Pass", "Fail"]
    assert all(r.source == CONFIRMED for r in rows)
    assert rows[0].screen == "/organisation/masters/zones"
    failed = rows[-1]
    assert failed.screen == "/organisation/masters/states"
    assert failed.expected == 'Shows "Districts"'
    assert failed.actual == "not found on screen"
    assert failed.evidence == "exec-1"


def test_explorer_failures_become_suggested_rows_with_screenshot(tmp_path):
    shot = tmp_path / "shot-3.png"
    shot.write_bytes(b"\x89PNG fake")
    result = {"screens": [{
        "index": 3, "path": "/system/audits", "heading": "Audit trail", "screenshot": str(tmp_path / "missing.png"),
        "rows": [
            {"action": "Opened /system/audits", "expected": "The screen loads", "actual": "HTTP 200", "result": "Pass"},
            {"action": "Searched for zzqx9", "expected": "A no results message appears", "actual": "No message", "result": "Fail", "title": "x", "screenshot": None},
        ],
    }]}
    rows, checks = explore_rows(result, "abcdef12-0000", tmp_path)
    assert checks == 2
    assert len(rows) == 1
    assert rows[0].source == SUGGESTED and rows[0].result == "Fail"
    assert rows[0].screen.startswith("/system/audits")


def test_merged_docx_tags_both_sources(tmp_path):
    report = ModuleReport(
        rows=[
            ReportRow(CONFIRMED, "/organisation/masters/states", "Create state", "Saved", "Saved", "Pass", "exec-1"),
            ReportRow(SUGGESTED, "/tickets (Tickets)", "Opened New ticket", "Form explains missing fields", "Nothing happened", "Fail", "explorer run 9c27c754"),
        ],
        cases=1, live_runs=1, explore_runs=1, explore_checks=12,
    )
    data = build_docx(report, "Agri One")
    document = Document(io.BytesIO(data))
    table = document.tables[1]
    sources = [row.cells[0].text for row in table.rows[1:]]
    assert sources == [CONFIRMED, SUGGESTED]
    text = "\n".join(cell.text for row in document.tables[0].rows for cell in row.cells)
    assert "1 approved test cases" in text and "1 problems to verify" in text


def test_module_report_endpoint_returns_word_file(client):
    project_id = _make_project(client, "Module Report Endpoint")
    response = client.get(f"/projects/{project_id}/module-report.docx")
    assert response.status_code == 200
    assert response.content[:2] == b"PK"
    assert "wordprocessingml" in response.headers["content-type"]
    assert "attachment" in response.headers["content-disposition"]
    document = Document(io.BytesIO(response.content))
    assert any("No Live QA results" in p.text for p in document.paragraphs)
