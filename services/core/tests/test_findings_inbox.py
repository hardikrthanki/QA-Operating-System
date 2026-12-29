from app import findings_inbox
from app.findings_inbox import explore_findings, flow_findings, merge, usability_findings

STEPS = [
    {"index": 1, "name": "Orders", "path": "/orders", "status": "PASS", "checks": []},
    {"index": 2, "name": "New order", "path": "/orders/new", "status": "FAIL", "checks": [
        {"label": "Click Place order", "result": "FAIL", "detail": "No button named \"Place order\""},
        {"label": "Expect Order placed", "result": "FAIL", "expected": "Order placed", "actual": "nothing"},
    ]},
    {"index": 3, "name": "Check", "path": "/orders", "status": "BLOCKED", "checks": [], "error": "Not run after a failure"},
]
USABILITY = {"findings": [{"kind": "observed", "impact": "high", "title": "Slow screen: Orders took 9.0 s to be ready",
                           "evidence": "Step 1 waited 9.0 s", "steps": [1], "improvement": "Show progress",
                           "benefit": "Less waiting", "confidence": "medium", "caution": None}]}


def _run(run_id, result_steps, finished, hidden=False, usability=None):
    return {"run_id": run_id, "plan_id": "p1", "plan_title": "Place an order", "finished_at": finished, "environment": "QA",
            "hidden": hidden, "steps": result_steps, "usability": usability or {},
            "screenshots": [{"label": "Screen 2: New order", "file": "shots/2.png", "failed_screen": True}]}


def test_only_the_newest_visible_run_of_each_approved_flow_counts():
    runs = [_run("r3", STEPS, "3", hidden=True), _run("r2", STEPS, "2", usability=USABILITY),
            _run("r1", [{**STEPS[0]}], "1")]
    approved = {"p1": "Place an order"}
    items = flow_findings(runs, approved)
    assert [item["evidence"]["run_id"] for item in items] == ["r2", "r2"]
    fail, blocked = items
    assert fail["suggested"] == "defect" and fail["severity"] == "high" and fail["evidence"]["screenshot"] == "shots/2.png"
    assert "Expect Order placed: expected Order placed, got nothing" in fail["detail"]
    assert fail["evidence"]["steps_to_reproduce"] == ["1. Orders (/orders)", "2. New order (/orders/new)"]
    assert blocked["suggested"] == "question" and blocked["severity"] is None
    assert flow_findings(runs, {}) == []
    usability = usability_findings(runs, approved)
    assert len(usability) == 1 and usability[0]["suggested"] == "improvement" and usability[0]["evidence"]["observed"]


def test_explorer_and_test_run_sources():
    explored = explore_findings([{"id": "f1", "title": "[EXPLORE] Orders: Heading missing", "detail": "",
                                  "payload": {"test_type": "Accessibility", "severity": "major", "what_i_did": "Opened",
                                              "expected": "A heading", "actual": "None", "run_id": "e1", "path": "/orders"}}])
    assert explored[0]["title"] == "Orders: Heading missing" and explored[0]["suggested"] == "improvement"
    assert explored[0]["severity"] == "high" and "Expected: A heading" in explored[0]["detail"]
    runs = findings_inbox.test_run_findings([
        {"test_case_id": "t1", "title": "Login", "status": "FAIL", "kind": "manual_execution", "logs": "a\nb", "expected": "Home"},
        {"test_case_id": "t2", "title": "Order", "status": "FAIL", "kind": "flow_run:r2", "logs": ""},
        {"test_case_id": "t3", "title": "Report", "status": "PASS", "kind": "manual_execution", "logs": ""},
    ])
    assert [item["key"] for item in runs] == ["test_run:t1"] and runs[0]["detail"].startswith("Expected: Home")


def test_merge_keeps_decided_findings_that_are_no_longer_seen():
    found = flow_findings([_run("r2", STEPS, "2")], {"p1": "Place an order"})
    gone = {"key": "flow:p1:9:Old", "source": "flow", "decision": "defect", "reason": "", "severity": "low",
            "title": "Old failure", "detail": "", "evidence": {"run_id": "r0"}, "decided_at": "x", "actor": "local-user"}
    kept = {**gone, "key": found[0]["key"], "decision": "question", "title": "ignored copy"}
    merged = merge(found, [gone, kept])
    assert merged["counts"] == {"open": 1, "defect": 1, "improvement": 0, "question": 1, "not_issue": 0}
    by_key = {item["key"]: item for item in merged["items"]}
    assert by_key[gone["key"]]["still_seen"] is False and by_key[gone["key"]]["title"] == "Old failure"
    assert by_key[found[0]["key"]]["still_seen"] and by_key[found[0]["key"]]["title"] == found[0]["title"]
    assert merged["items"][0]["decision"] is None

from app import reports


def test_defect_csv_uses_jira_columns_and_summary_counts_findings_without_a_verdict():
    row = {"id": "k", "title": "Place an order: Click Place order", "detail": "Expected Order placed", "severity": "high",
           "source": "Flow run", "status": "FAIL", "steps": ["1. Orders (/orders)", "2. New order (/orders/new)"],
           "environment": "QA", "flow": "Place an order", "run_id": "r2", "screenshot": None, "image_source": "flow",
           "reason": "", "decided_at": None, "still_seen": True, "decision": "defect", "jira": ""}
    row["jira"] = reports.jira_body(row)
    assert "1. Orders (/orders)" in row["jira"] and "2. New order" in row["jira"] and "1. 1." not in row["jira"]
    text = reports.build_csv("defect", [row]).decode("utf-8-sig")
    assert text.splitlines()[0] == "Summary,Issue Type,Priority,Description,Environment,Labels"
    assert ",Bug,High," in text.splitlines()[1]
    items = [{"key": "a", "title": "A", "severity": "low", "source": "flow", "decision": {"decision": "defect", "severity": "critical"}},
             {"key": "b", "title": "B", "severity": None, "source": "usability", "decision": {"decision": "improvement"}},
             {"key": "c", "title": "C", "severity": None, "source": "flow", "decision": None}]
    ctx = {"items": items, "flow": {"approved": 1, "passed": 0, "failed": 1, "not_verified": 0, "not_run": 0, "last_run_at": None},
           "summary": {"execution": {"total": 0, "passed": 0, "failed": 0, "blocked": 0, "not_run": 0}, "requirements": {"total": 0, "approved": 0}},
           "flow_titles": ["Place an order"], "doc_questions": [], "doc_gaps": []}
    facts = reports.content("summary", ctx)[1]
    values = {fact["label"]: fact["value"] for fact in facts["facts"]}
    assert values["Defects"] == "1 (1 critical)" and values["Findings still to decide"] == "1"
    assert any("not decided yet" in note for note in facts["not_tested"])
    assert not any("Go" in note and "No-Go" not in note for note in facts["not_tested"])
    assert reports.availability("improvement", ctx)[0] is True
