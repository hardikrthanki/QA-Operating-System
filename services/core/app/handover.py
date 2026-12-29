"""Project hand-over: one page and one Word file so a new tester can pick up a project without reading old chats.

Pulls only from recorded project data, screen maps, approved flows, findings decisions and audit history.
Never includes passwords, cookies, tokens or raw session files.
"""
from __future__ import annotations

import io
from datetime import datetime, timezone


def build_handover(ctx: dict) -> dict:
    project = ctx["project"]
    summary = ctx["summary"]
    flow = ctx["flow"]
    inbox = ctx["inbox"]
    catalog = ctx["catalog"]
    modules = sorted({str(screen.get("module") or "Other screens") for screen in catalog})
    explored_at = max((screen.get("seen_at") or "" for screen in catalog), default="") or None
    defects = [
        {
            "title": item["title"],
            "severity": (item.get("decision") or {}).get("severity") or item.get("severity") or "not rated",
            "source": item.get("source"),
            "decided_at": (item.get("decision") or {}).get("decided_at"),
        }
        for item in inbox["items"]
        if (item.get("decision") or {}).get("decision") == "defect"
    ]
    return {
        "project": {
            "id": project.id,
            "name": project.name,
            "description": project.description or "",
            "testing_path": ctx["testing_path"],
            "source_file": summary.get("source_file"),
            "created_at": project.created_at.isoformat() if project.created_at else None,
        },
        "how_to_run": {
            "environments": ctx["environments"],
            "flows": ctx["approved_flows"],
            "schedule": ctx["schedule"],
        },
        "coverage": {
            "screens_known": len(catalog),
            "explored_at": explored_at,
            "modules": modules,
            "requirements": summary.get("requirements") or {},
            "test_cases": summary.get("scenarios") or {},
            "flows_approved": flow["approved"],
        },
        "last_results": {
            "flows": flow,
            "test_cases": summary.get("execution") or {},
        },
        "findings": {
            "counts": inbox["counts"],
            "explore_to_confirm": ctx["explore_to_confirm"],
            "defects": defects[:25],
            "doc_questions": ctx["doc_questions_count"],
            "doc_gaps": ctx["doc_gaps_count"],
        },
        "evidence": {
            "folder": f"runtime_data/projects/{project.id}/",
            "flow_runs": ctx["flow_runs_count"],
            "executions": ctx["executions_count"],
            "recent_activity": ctx["recent_activity"],
        },
    }


def build_word(data: dict) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10)
    proj = data["project"]
    path_label = "Document project (document → requirements → tests)" if proj["testing_path"] == "document" else "Existing app (explore → end-to-end flows)"
    doc.add_heading(f"Project hand-over — {proj['name']}", level=0)
    _pairs(doc, [
        ("Project", proj["name"]),
        ("Description", proj["description"] or "Not set"),
        ("Testing path", path_label),
        ("Product document", proj["source_file"] or "None uploaded"),
        ("Prepared", datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")),
    ])

    doc.add_heading("How to run it", level=1)
    envs = data["how_to_run"]["environments"]
    if envs:
        table = doc.add_table(rows=1, cols=5)
        table.style = "Light Grid Accent 1"
        for cell, title in zip(table.rows[0].cells, ["Environment", "URL", "Allowlisted", "May save QA-TEST", "Saved sign-in"]):
            cell.text = title
            cell.paragraphs[0].runs[0].bold = True
        for env in envs:
            cells = table.add_row().cells
            cells[0].text = env["name"]
            cells[1].text = env["base_url"] or "Not set"
            cells[2].text = "Yes" if env["allowlisted"] else "No"
            cells[3].text = "Yes" if env["sandbox"] else "No"
            cells[4].text = "Saved" if env["saved_session"] else "None"
    else:
        doc.add_paragraph("No environments configured yet.")

    flows = data["how_to_run"]["flows"]
    doc.add_heading("Approved end-to-end flows", level=2)
    if flows:
        for item in flows:
            sign_in = item.get("login_role") or item.get("demo_account") or "saved browser sign-in or none"
            last = item.get("last_result") or "not run"
            doc.add_paragraph(
                f"{item['title']} — {item['steps']} step(s), {'saves QA-TEST data' if item['writes_data'] else 'read-only'}, "
                f"sign-in: {sign_in}, latest: {last}",
                style="List Bullet",
            )
    else:
        doc.add_paragraph("No approved flows yet.")

    sched = data["how_to_run"]["schedule"]
    if sched and sched.get("enabled"):
        doc.add_paragraph(f"Scheduled re-run: every {sched.get('every_hours')} hour(s), last result: {sched.get('last_result') or 'none'}.")

    cov = data["coverage"]
    doc.add_heading("What is covered", level=1)
    req, cases = cov["requirements"], cov["test_cases"]
    _pairs(doc, [
        ("Screens mapped by Explorer", f"{cov['screens_known']} ({', '.join(cov['modules']) or 'none'})"),
        ("Last explored", cov["explored_at"] or "Never"),
        ("Requirements approved", f"{req.get('approved', 0)} of {req.get('total', 0)}"),
        ("Test cases approved", f"{cases.get('approved', 0)} of {cases.get('total', 0)}"),
        ("Approved flows", str(cov["flows_approved"])),
    ])

    res = data["last_results"]
    fl, ex = res["flows"], res["test_cases"]
    ran = (ex.get("total") or 0) - (ex.get("not_run") or 0)
    doc.add_heading("Last results", level=1)
    _pairs(doc, [
        ("Flows passed", f"{fl['passed']} of {fl['approved']} ({fl['failed']} failed, {fl['not_verified']} not verified, {fl['not_run']} not run)"),
        ("Latest flow run", fl.get("last_run_at") or "Never"),
        ("Test cases run", f"{ran} of {ex.get('total', 0)} ({ex.get('passed', 0)} passed, {(ex.get('failed', 0) + ex.get('blocked', 0))} failed/blocked)"),
    ])

    fnd = data["findings"]
    counts = fnd["counts"]
    doc.add_heading("Open findings", level=1)
    _pairs(doc, [
        ("Findings waiting to be decided", str(counts.get("open", 0))),
        ("Explorer findings to confirm", str(fnd["explore_to_confirm"])),
        ("Decided defects", str(counts.get("defect", 0))),
        ("Decided improvements", str(counts.get("improvement", 0))),
        ("Decided questions", str(counts.get("question", 0))),
        ("Open document questions / gaps", f"{fnd['doc_questions']} question(s), {fnd['doc_gaps']} gap(s)"),
    ])
    if fnd["defects"]:
        doc.add_heading("Decided defects", level=2)
        for defect in fnd["defects"]:
            doc.add_paragraph(f"[{defect['severity']}] {defect['title']}", style="List Bullet")

    ev = data["evidence"]
    doc.add_heading("Where evidence is", level=1)
    _pairs(doc, [
        ("Project folder on this computer", ev["folder"]),
        ("Recorded flow runs", str(ev["flow_runs"])),
        ("Recorded test case executions", str(ev["executions"])),
    ])

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _pairs(doc, pairs: list[tuple[str, str]]) -> None:
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Grid Accent 1"
    for key, value in pairs:
        cells = table.add_row().cells
        cells[0].text, cells[1].text = str(key), str(value)
        cells[0].paragraphs[0].runs[0].bold = True
