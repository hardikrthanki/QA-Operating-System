from __future__ import annotations

from app.classify import classify_requirement


def test_classify_requirement_separates_labels_questions_and_clear_rules():
    assert classify_requirement("Billing", "Paragraph 12")[0] == "label"
    assert classify_requirement("Upon successful payment:", "Paragraph 20")[0] == "label"
    assert classify_requirement("New Plan: Portfolio Hedger ($149/month)", "Paragraph 21")[0] == "label"
    assert classify_requirement("Final Notice – Portfolio Data Will Be Deleted Tomorrow", "Paragraph 22")[0] == "label"
    assert classify_requirement("Process Refunds (if required)", "Paragraph 23")[0] == "unclear"
    assert classify_requirement("Users may reactivate their subscription during the retention period.", "Paragraph 24")[0] == "clear"
    assert classify_requirement("Portfolio data is retained for 30 days after subscription expiry.", "Paragraph 25")[0] == "clear"
    assert classify_requirement("Annual Savings (if applicable)", "Paragraph 541")[0] == "label"
    assert classify_requirement("Current Billing Frequency (Monthly or Yearly)", "Paragraph 691")[0] == "label"
    assert classify_requirement("Refund information (for yearly refund requests)", "Paragraph 795")[0] == "label"
    assert classify_requirement("Confirmation that access will continue until expiry (where applicable)", "Paragraph 793")[0] == "unclear"
    assert classify_requirement("Income Builder Annual → Income Builder Monthly", "Paragraph 583")[0] == "unclear"
    assert classify_requirement("(Duration to be finalized with business team.)", "Paragraph 73")[0] == "unclear"
    assert classify_requirement("against the limits of the target plan.", "Paragraph 416")[0] == "unclear"


def test_qa_run_only_suggests_and_waits_for_a_person(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("billing.md", b"# Billing\n\nA paid plan starts only after successful payment.\nUpon successful payment:\nProcess Refunds (if required)\n", "text/markdown")},
    )
    assert imported.status_code == 201, imported.text
    before = client.get(f"/projects/{project_id}/requirements").json()
    assert before
    assert all(item["approval_status"] == "pending" for item in before)

    status = client.get(f"/projects/{project_id}/qa/status")
    assert status.status_code == 200, status.text
    assert status.json()["can_run"] is True
    assert status.json()["ready_to_run"] is False
    assert status.json()["approved_without_cases"] == 0

    ran = client.post(f"/projects/{project_id}/qa/run")
    assert ran.status_code == 200, ran.text
    body = ran.json()
    assert body["ran"] is True
    assert body["requirements"]["clear_suggested"] >= 1
    assert body["scenarios"]["created"] == 0

    requirements = client.get(f"/projects/{project_id}/requirements").json()
    assert all(item["approval_status"] == "pending" for item in requirements)
    clear = next(item for item in requirements if "paid plan starts" in item["rule_text"].casefold())
    assert clear["review_kind"] == "clear"
    assert clear["category"] == "functional"

    approved = client.patch(f"/projects/{project_id}/requirements/{clear['id']}", json={"approval_status": "approved"})
    assert approved.status_code == 200, approved.text
    assert client.get(f"/projects/{project_id}/qa/status").json()["approved_without_cases"] == 1
    again = client.post(f"/projects/{project_id}/qa/run").json()
    assert again["scenarios"]["created"] >= 2
    assert again["scenarios"]["ready"] >= 2

    cases = [item for item in client.get(f"/projects/{project_id}/test-cases").json() if item["requirement_id"] == clear["id"]]
    assert len(cases) >= 2
    assert all(item["approval_status"] == "pending" for item in cases)
    assert all(item["details"]["steps"] for item in cases)
    assert all("Open the application" not in item["steps"] for item in cases)
