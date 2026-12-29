from app.analysis_insights import document_insights, document_summary

ROWS = [
    ("WHAT IT DOES — Handles goods returned by dealers after dispatch.", "Row 5 · Sales Returns"),
    ("BEFORE YOU START — A Dispatched Order (Module 12) must exist.", "Row 6 · Sales Returns"),
    ("AFTER YOU FINISH — Credit Note automatically reduces dealer outstanding.", "Row 7 · Sales Returns"),
    ("Create Return Request — Who: Office / Sales; Done when: Submitted", "Row 11 · Sales Returns - Step-by-Step Workflow"),
    ("Approve Return — Who: Approver; Done when: Approved; What to Enter / Click: Approve (or Reject / Return).", "Row 12 · Sales Returns - Step-by-Step Workflow"),
    ("Verify Payment — Who: Accountant / Finance / Admin; Done when: Verified; What to Enter / Click: Review high-value claims.", "Row 13 · Sales Returns - Step-by-Step Workflow"),
]
HEADINGS = ["Sales Returns", "Orders - Module 12: Orders & Dispatch", "Sales Returns - Step-by-Step Workflow"]


def test_insights_are_document_specific_and_evidence_based():
    insights = document_insights(ROWS, HEADINGS)
    assert insights["flows"][0]["title"] == "Sales Returns: how it works (3 steps)"
    dependency = next(item for item in insights["dependencies"] if item["title"].startswith("Sales Returns: needs Orders first"))
    assert "Module 12" in dependency["evidence"] and "'Before you start'" in dependency["reason"]
    risk = next(item for item in insights["risks"] if item["title"].startswith("Sales Returns:") and "by itself" in item["title"])
    assert "Credit Note automatically reduces" in risk["evidence"] and "does not change again" in risk["impact"]
    assert risk["description"].startswith("Credit Note reduces dealer outstanding") and "No one does this by hand" not in risk["description"]
    gap = next(item for item in insights["gaps"] if item["title"].endswith("what does 'high-value' mean exactly?"))
    assert "sheet, row 13" in gap["evidence"] and "just below" in gap["impact"] and "'Verify Payment'" in gap["impact"]
    question = next(item for item in insights["questions"] if "Reject" in item["title"])
    assert "'Approved'" in question["description"] and "Ask the team" in question["impact"]
    role = next(item for item in insights["questions"] if "'Verify Payment'" in item["title"])
    assert "Log in as Accountant" in role["impact"]
    assert "Approve Return — by Approver —" in insights["flows"][0]["description"]
    for bucket in insights.values():
        assert all("⇒" not in item["impact"] and "→ expect" not in item["impact"] for item in bucket)
    for bucket in insights.values():
        assert all(item["evidence"] and item["reason"] and item["impact"] for item in bucket)


def test_plain_document_findings_also_explain_why_and_testing():
    from types import SimpleNamespace

    from app.traceability import build_source_analysis

    text = "\n".join([
        "# Refunds",
        "A refund can be issued only after the payment is settled.  [Paragraph 3 · Refunds]",
        "The refund amount must not exceed the original payment.  [Paragraph 4 · Refunds]",
        "Refund approval limits are to be confirmed.  [Paragraph 5 · Refunds]",
    ])
    source = SimpleNamespace(file_name="refunds.docx", id="s1", file_hash="b" * 64)
    analysis = build_source_analysis(source, text)
    rule = next(item for item in analysis.business_rules if "only after" in item.description)
    assert "before the payment is settled" in rule.impact and "“only after”" in rule.reason
    assert analysis.gaps and all(item.evidence and item.reason and item.impact for item in analysis.gaps)
    assert "Refunds section, paragraph 5" in analysis.gaps[0].evidence
    assert analysis.generator_version == 4
    gap = analysis.gaps[0]
    assert gap.title.startswith("Refunds: missing detail") and gap.description != gap.evidence


def test_same_rule_on_two_sheets_is_listed_once():
    rows = ROWS + [("Credit Note automatically reduces dealer outstanding.", "Row 30 · Sales Returns - Notes")]
    insights = document_insights(rows, HEADINGS)
    titles = [item["title"] for item in insights["risks"]]
    assert len(titles) == len(set(titles))


def test_summary_names_modules_and_roles():
    summary = document_summary("guide.xlsx", ROWS, HEADINGS)
    assert summary and "1 part of the system" in summary and "Approver" in summary
    assert summary.startswith("Handles goods returned")
