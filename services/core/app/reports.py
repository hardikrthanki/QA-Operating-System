"""Phase 4 reports: four audience reports built only from decided findings and recorded results.

Layout is plain PIOS (no company logo). Only decided findings appear as defects, improvements or questions. Open
findings are counted in the test summary, never presented as confirmed. The summary states counts; it does not
decide Go / No-Go (that stays on the Release screen, decided by a person).
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Callable

KINDS = {
    "defect": {"title": "Defect report", "audience": "Developers",
               "detail": "Defects decided on the Findings screen, with steps to reproduce, expected vs actual and evidence. Copy for Jira, or import the CSV."},
    "improvement": {"title": "Improvement report", "audience": "Product owner",
                    "detail": "Improvements decided on Findings, with what the run showed and the suggested change."},
    "questions": {"title": "Questions for the client", "audience": "Client and product owner",
                  "detail": "Questions decided on Findings, plus open questions and gaps found in the requirement document."},
    "summary": {"title": "Test summary", "audience": "Client and management",
                "detail": "One page: what was tested, pass and fail counts, findings by type, and what was not tested."},
}
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
JIRA_PRIORITY = {"critical": "Highest", "high": "High", "medium": "Medium", "low": "Low"}
SOURCE_LABELS = {"flow": "Flow run", "usability": "Usability", "explore": "Explorer", "test_run": "Test run", "uat": "UAT results", "document": "Document"}
DECISION_KIND = {"defect": "defect", "improvement": "improvement", "questions": "question"}
MAX_PREVIEW_ROWS = 200


def check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise KeyError(kind)


def _decided(items: list[dict], decision: str) -> list[dict]:
    rows = [item for item in items if (item.get("decision") or {}).get("decision") == decision]
    return sorted(rows, key=lambda item: (SEVERITY_RANK.get((item["decision"].get("severity") or item.get("severity") or ""), 9), item["title"]))


def jira_body(row: dict) -> str:
    lines = [f"Environment: {row['environment'] or 'not recorded'}",
             f"Source: {row['source']}" + (f" · {row['flow']}" if row.get("flow") else "")]
    if row["steps"]:
        lines += ["", "Steps to reproduce:"]
        lines += [f"{number}. {re.sub(r'^\d+\.\s*', '', step)}" for number, step in enumerate(row["steps"], 1)]
    lines += ["", "Details:", row["detail"] or "-", "", f"Evidence: PIOS run {row['run_id'] or '-'}"]
    return "\n".join(lines)


def _row(item: dict, document: bool = False) -> dict:
    evidence = item.get("evidence") or {}
    decision = item.get("decision") or {}
    row = {
        "id": item["key"], "title": item["title"], "detail": item.get("detail", ""),
        "severity": decision.get("severity") or item.get("severity"),
        "source": SOURCE_LABELS.get(item.get("source"), item.get("source") or ""),
        "status": item.get("status"), "steps": list(evidence.get("steps_to_reproduce") or []),
        "environment": evidence.get("environment"), "flow": evidence.get("flow"), "run_id": evidence.get("run_id"),
        "screenshot": evidence.get("screenshot"), "image_source": item.get("source"),
        "reason": decision.get("reason", ""), "decided_at": decision.get("decided_at"),
        "still_seen": item.get("still_seen", True), "decision": decision.get("decision"),
    }
    row["jira"] = f"Summary: {row['title']}\nPriority: {JIRA_PRIORITY.get(row['severity'] or '', 'Medium')}\n\n{jira_body(row)}"
    return row


def _document_row(question: dict, number: int) -> dict:
    refs = ", ".join(str(ref) for ref in (question.get("source_refs") or [])[:3])
    return {"id": f"document:{number}", "title": question.get("title", "Open question"), "detail": question.get("description") or "",
            "severity": None, "source": SOURCE_LABELS["document"], "status": "open", "steps": [], "environment": None, "flow": None,
            "run_id": None, "screenshot": None, "image_source": "document", "reason": "", "decided_at": None,
            "still_seen": True, "decision": "question", "jira": "", "refs": refs}


def _rows(kind: str, ctx: dict) -> list[dict]:
    if kind == "questions":
        decided = [_row(item) for item in _decided(ctx["items"], "question")]
        gaps = [_document_row({**gap, "title": f"Gap: {gap.get('title', '')}"}, index) for index, gap in enumerate(ctx["doc_gaps"], 1)]
        questions = [_document_row(question, index) for index, question in enumerate(ctx["doc_questions"], 1)]
        return decided + questions + gaps
    if kind in DECISION_KIND:
        return [_row(item) for item in _decided(ctx["items"], DECISION_KIND[kind])]
    return []


def _summary_facts(ctx: dict) -> dict:
    flow = ctx["flow"]
    execution = ctx["summary"].get("execution") or {}
    requirements = ctx["summary"].get("requirements") or {}
    items = ctx["items"]
    decided = {name: _decided(items, name) for name in ("defect", "improvement", "question", "not_issue")}
    open_count = sum(1 for item in items if not item.get("decision"))
    by_severity = Counter((item["decision"].get("severity") or item.get("severity") or "not rated") for item in decided["defect"])
    severity_text = ", ".join(f"{count} {name}" for name, count in sorted(by_severity.items(), key=lambda pair: SEVERITY_RANK.get(pair[0], 9))) or "none"
    ran = (execution.get("total") or 0) - (execution.get("not_run") or 0)
    facts = [
        {"label": "Approved end-to-end flows", "value": str(flow["approved"])},
        {"label": "Flows passed in their latest run", "value": f"{flow['passed']} of {flow['approved']}"},
        {"label": "Flows failed or blocked", "value": str(flow["failed"])},
        {"label": "Flows not verified", "value": str(flow["not_verified"])},
        {"label": "Flows not run yet", "value": str(flow["not_run"])},
        {"label": "Latest flow run", "value": flow.get("last_run_at") or "never"},
        {"label": "Test cases run", "value": f"{ran} of {execution.get('total') or 0}"},
        {"label": "Test cases passed", "value": str(execution.get("passed") or 0)},
        {"label": "Test cases failed or blocked", "value": str((execution.get("failed") or 0) + (execution.get("blocked") or 0))},
        {"label": "Requirements approved", "value": f"{requirements.get('approved') or 0} of {requirements.get('total') or 0}"},
        {"label": "Defects", "value": f"{len(decided['defect'])} ({severity_text})"},
        {"label": "Improvements", "value": str(len(decided["improvement"]))},
        {"label": "Questions", "value": str(len(decided["question"]))},
        {"label": "Not an issue (with reason)", "value": str(len(decided["not_issue"]))},
        {"label": "Findings still to decide", "value": str(open_count)},
    ]
    not_tested = []
    if flow["not_run"]:
        not_tested.append(f"{flow['not_run']} approved end-to-end flow(s) have not been run.")
    if flow["not_verified"]:
        not_tested.append(f"{flow['not_verified']} flow(s) have checks without a defined expected result.")
    if open_count:
        not_tested.append(f"{open_count} finding(s) are not decided yet, so they are not in any report.")
    if (requirements.get("total") or 0) > (requirements.get("approved") or 0):
        not_tested.append(f"{(requirements.get('total') or 0) - (requirements.get('approved') or 0)} requirement(s) are not approved.")
    return {"facts": facts, "flows": list(ctx["flow_titles"]), "not_tested": not_tested,
            "counts": {name: len(rows) for name, rows in decided.items()}}


def availability(kind: str, ctx: dict) -> tuple[bool, str | None, int]:
    if kind == "summary":
        flow, execution = ctx["flow"], ctx["summary"].get("execution") or {}
        has = flow["approved"] > 0 or (execution.get("total") or 0) > 0 or any(item.get("decision") for item in ctx["items"])
        return has, None if has else "Approve and run an end-to-end flow or a test case first.", 1 if has else 0
    count = len(_rows(kind, ctx))
    label = {"defect": "defects", "improvement": "improvements", "questions": "questions"}[kind]
    return count > 0, None if count else f"No {label} decided yet. Decide findings on the Findings screen.", count


def card(kind: str, ctx: dict) -> dict:
    meta = KINDS[kind]
    available, reason, count = availability(kind, ctx)
    return {"kind": kind, "title": meta["title"], "audience": meta["audience"], "detail": meta["detail"],
            "available": available, "reason": reason, "count": count,
            "formats": ["word"] if kind == "summary" else ["word", "csv"]}


def preview(kind: str, ctx: dict) -> dict:
    base = card(kind, ctx)
    if kind == "summary":
        return {**base, **_summary_facts(ctx)}
    rows = _rows(kind, ctx)
    return {**base, "rows": rows[:MAX_PREVIEW_ROWS], "truncated": len(rows) > MAX_PREVIEW_ROWS}


def content(kind: str, ctx: dict) -> tuple[list[dict], dict | None]:
    if kind == "summary":
        return [], _summary_facts(ctx)
    return _rows(kind, ctx), None


def build_csv(kind: str, rows: list[dict]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    if kind == "defect":
        # Columns match Jira's CSV import for bugs.
        writer.writerow(["Summary", "Issue Type", "Priority", "Description", "Environment", "Labels"])
        for row in rows:
            writer.writerow([row["title"], "Bug", JIRA_PRIORITY.get(row["severity"] or "", "Medium"), jira_body(row),
                             row["environment"] or "", f"pios pios-{row['image_source'] or 'finding'}"])
    else:
        writer.writerow(["Title", "Severity", "Source", "Detail", "Decided", "Reason", "Steps"])
        for row in rows:
            writer.writerow([row["title"], row["severity"] or "", row["source"], row["detail"], row["decided_at"] or "",
                             row["reason"], " | ".join(row["steps"])])
    return buffer.getvalue().encode("utf-8-sig")


def build_word(kind: str, ctx: dict, rows: list[dict], facts: dict | None, image_for: Callable[[dict], object]) -> bytes:
    from docx import Document
    from docx.shared import Inches, Pt

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10)
    project = ctx["project"].name
    meta = KINDS[kind]
    doc.add_heading(f"{meta['title']} — {project}", level=0)
    _pairs(doc, [("Project", project), ("For", meta["audience"]),
                 ("Prepared", datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")),
                 ("Source", "PIOS, from decisions and results recorded on this computer")])

    if kind == "summary":
        doc.add_heading("Results", level=1)
        _pairs(doc, [(fact["label"], fact["value"]) for fact in facts["facts"]])
        doc.add_heading("Flows covered", level=1)
        for title in facts["flows"] or ["No approved flows yet."]:
            doc.add_paragraph(title, style="List Bullet")
        doc.add_heading("What was not tested", level=1)
        for note in facts["not_tested"] or ["Nothing outstanding in the recorded results."]:
            doc.add_paragraph(note, style="List Bullet")
        doc.add_paragraph("This summary states counts only. Go / No-Go is decided on the Release screen by a person.")
        return _save(doc)

    if not rows:
        doc.add_paragraph(f"Nothing has been decided for this report yet. Decide findings on the Findings screen first.")
        return _save(doc)
    table = doc.add_table(rows=1, cols=5)
    table.style = "Light Grid Accent 1"
    for cell, title in zip(table.rows[0].cells, ["#", "Title", "Severity", "Source", "Decided"]):
        cell.text = title
        cell.paragraphs[0].runs[0].bold = True
    for number, row in enumerate(rows, 1):
        cells = table.add_row().cells
        cells[0].text, cells[1].text = str(number), row["title"]
        cells[2].text, cells[3].text = row["severity"] or "Not rated", row["source"]
        cells[4].text = (row["decided_at"] or "")[:10] or "from document"

    for number, row in enumerate(rows, 1):
        doc.add_heading(f"{number}. {row['title']}", level=2)
        pairs = [("Severity", row["severity"] or "Not rated"), ("Source", row["source"])]
        if row.get("flow"):
            pairs.append(("Flow", row["flow"]))
        if row.get("environment"):
            pairs.append(("Environment", row["environment"]))
        if row.get("refs"):
            pairs.append(("Document reference", row["refs"]))
        if row.get("reason"):
            pairs.append(("Reason", row["reason"]))
        if row.get("decided_at"):
            pairs.append(("Decided", row["decided_at"][:16].replace("T", " ")))
        if not row.get("still_seen", True):
            pairs.append(("Note", "Not seen in the latest run; kept from the decision."))
        _pairs(doc, pairs)
        if row["steps"]:
            doc.add_paragraph("Steps to reproduce").runs[0].bold = True
            for step_number, step in enumerate(row["steps"], 1):
                doc.add_paragraph(f"{step_number}. {re.sub(r'^\d+\.\s*', '', step)}")
        if row["detail"]:
            doc.add_paragraph("Details").runs[0].bold = True
            doc.add_paragraph(row["detail"])
        image = image_for(row) if row.get("screenshot") else None
        if image is not None:
            doc.add_paragraph("Screenshot").runs[0].bold = True
            doc.add_picture(str(image), width=Inches(5.8))
    return _save(doc)


def _pairs(doc, pairs: list[tuple[str, str]]) -> None:
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Grid Accent 1"
    for key, value in pairs:
        cells = table.add_row().cells
        cells[0].text, cells[1].text = str(key), str(value)
        cells[0].paragraphs[0].runs[0].bold = True


def _save(doc) -> bytes:
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
