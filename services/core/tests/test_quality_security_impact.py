from __future__ import annotations

from app.services import applicable_scenario_types


def _upload(client, project_id, name, body):
    response = client.post(f"/projects/{project_id}/sources", files={"file": (name, body, "text/markdown")})
    assert response.status_code == 201, response.text
    return response.json()


def _approve_all(client, project_id):
    ids = [item["id"] for item in client.get(f"/projects/{project_id}/requirements").json() if item["approval_status"] == "pending"]
    response = client.post(f"/projects/{project_id}/requirements/bulk", json={"ids": ids, "approval_status": "approved"})
    assert response.status_code == 200, response.text


def test_owasp_categories_are_added_without_changing_access_control():
    refund = applicable_scenario_types("A customer can request a refund only once within 14 days of payment.", "Paragraph 12 · Refunds")
    assert "security" in refund
    assert "security_abuse" in refund
    login = applicable_scenario_types("The user must sign in with a password before the session starts.", "Paragraph 3 · Login")
    assert "security_auth" in login
    extras = [item for item in refund if item.startswith("security_")]
    assert len(extras) <= 2
    plain = applicable_scenario_types("The plan name is shown in the header.", "Paragraph 9 · Header")
    assert not [item for item in plain if item.startswith("security")]


def test_security_cases_have_owasp_steps_and_safe_preconditions(client, created_project):
    project_id = created_project["id"]
    _upload(client, project_id, "refunds.md", b"# Refunds\n\nA customer can request a refund only once within 14 days of payment.\n")
    _approve_all(client, project_id)
    generated = client.post(f"/projects/{project_id}/requirements/generate-test-cases")
    assert generated.status_code == 200, generated.text
    abuse = next(item for item in generated.json()["test_cases"] if item["scenario_type"] == "security_abuse")
    assert abuse["display_id"].split("-")[2] == "SAB"
    details = abuse["details"]
    assert details["security"]["owasp"].startswith("A04")
    assert len(details["steps"]) >= 4
    assert any("tamper" in step["expected"].casefold() or "recalculates" in step["expected"].casefold() for step in details["steps"])
    assert any("non-production" in item for item in details["preconditions"])


def test_qa_run_builds_cases_when_findings_have_resolved_dates(client, created_project):
    project_id = created_project["id"]
    source = _upload(client, project_id, "trial.md", b"# Trial\n\nThe trial lasts 30 days and the customer is charged after the trial ends.\nA customer can request a refund only once within 14 days of payment.\n")
    analysis = client.get(f"/projects/{project_id}/sources/{source['id']}/analysis").json()
    for section in ("flows", "business_rules", "questions", "gaps"):
        for item in analysis[section]:
            item["status"] = "resolved"
            item["resolved_at"] = "2026-12-19T10:00:00Z"
            item["resolution_note"] = "Confirmed with the product owner."
    saved = client.put(f"/projects/{project_id}/sources/{source['id']}/analysis", json=analysis)
    assert saved.status_code == 200, saved.text
    _approve_all(client, project_id)
    ran = client.post(f"/projects/{project_id}/qa/run")
    assert ran.status_code == 200, ran.text
    types = {item["scenario_type"] for item in client.get(f"/projects/{project_id}/test-cases").json()}
    assert "security_abuse" in types


def test_quality_report_flags_vague_cases_and_reports_coverage(client, created_project):
    project_id = created_project["id"]
    _upload(client, project_id, "checkout.md", b"# Checkout\n\nThe checkout page must complete payment immediately for the selected plan.\nThe refund window is TBD.\n")
    _approve_all(client, project_id)
    client.post(f"/projects/{project_id}/requirements/generate-test-cases")
    report = client.get(f"/projects/{project_id}/quality")
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["summary"]["cases"] > 0
    assert body["summary"]["good"] + body["summary"]["fair"] + body["summary"]["poor"] == body["summary"]["cases"]
    assert all(0 <= item["score"] <= 100 for item in body["cases"])
    codes = {item["code"] for item in body["issues"]}
    assert "no_threshold" in codes
    coverage = body["coverage"]
    assert coverage["approved_requirements"] >= 1
    assert any(row["type"] == "positive" and row["missing"] == 0 for row in coverage["types"])
    security_rows = [row for row in coverage["types"] if row["owasp"]]
    assert security_rows and all(row["owasp"].startswith("A") for row in security_rows)


def test_quality_sample_review_records_verdicts(client, created_project):
    project_id = created_project["id"]
    _upload(client, project_id, "orders.md", b"# Orders\n\nA customer must confirm the order before payment is taken.\nA customer can cancel the order before it ships.\n")
    _approve_all(client, project_id)
    client.post(f"/projects/{project_id}/requirements/generate-test-cases")
    sample = client.post(f"/projects/{project_id}/quality/sample", json={})
    assert sample.status_code == 200, sample.text
    case_ids = sample.json()["case_ids"]
    assert 1 <= len(case_ids) <= 25
    first = client.patch(f"/projects/{project_id}/quality/sample/{case_ids[0]}", json={"verdict": "good"})
    assert first.status_code == 200, first.text
    assert first.json()["reviewed"] == 1
    assert first.json()["pass_rate"] == 100
    missing = client.patch(f"/projects/{project_id}/quality/sample/not-a-case", json={"verdict": "good"})
    assert missing.status_code == 404
    assert client.get(f"/projects/{project_id}/quality").json()["sample"]["reviewed"] == 1


def test_new_document_version_reports_change_impact(client, created_project):
    project_id = created_project["id"]
    _upload(
        client, project_id, "policy.md",
        b"# Policy\n\nA customer can request a refund within 14 days of payment.\n"
        b"The invoice is emailed to the customer after every payment.\n"
        b"Admins can export the monthly revenue report as CSV.\n",
    )
    _approve_all(client, project_id)
    assert client.post(f"/projects/{project_id}/requirements/generate-test-cases").status_code == 200
    before = client.get(f"/projects/{project_id}/requirements").json()
    invoice = next(item for item in before if "invoice" in item["rule_text"])
    refund = next(item for item in before if "refund" in item["rule_text"])
    export = next(item for item in before if "export" in item["rule_text"])

    v2 = _upload(
        client, project_id, "policy-v2.md",
        b"# Policy\n\nA customer can request a refund within 30 days of payment.\n"
        b"The invoice is emailed to the customer after every payment.\n"
        b"Customers can pause their subscription for up to 60 days.\n",
    )
    impact = client.get(f"/projects/{project_id}/sources/{v2['id']}/impact").json()
    assert impact["counts"] == {"unchanged": 1, "changed": 1, "added": 1, "removed": 1, "carried": 0}
    after = {item["id"]: item for item in client.get(f"/projects/{project_id}/requirements").json()}
    assert after[invoice["id"]]["approval_status"] == "approved"
    assert len([item for item in after.values() if "invoice" in item["rule_text"]]) == 1

    changed = next(item for item in impact["items"] if item["kind"] == "changed")
    assert changed["old"]["requirement_id"] == refund["id"]
    assert "30 days" in changed["new"]["rule_text"]
    assert changed["affected_cases"]
    removed = next(item for item in impact["items"] if item["kind"] == "removed")
    assert removed["old"]["requirement_id"] == export["id"]

    bad = client.post(f"/projects/{project_id}/sources/{v2['id']}/impact/{changed['id']}", json={"action": "retire"})
    assert bad.status_code == 409
    applied = client.post(f"/projects/{project_id}/sources/{v2['id']}/impact/{changed['id']}", json={"action": "use_new"})
    assert applied.status_code == 200, applied.text
    resolved = next(item for item in applied.json()["items"] if item["id"] == changed["id"])
    assert resolved["status"] == "resolved"
    assert resolved["cases_created"] >= 1
    cases = client.get(f"/projects/{project_id}/test-cases").json()
    assert all(case["approval_status"] == "rejected" for case in cases if case["requirement_id"] == refund["id"])
    assert any(case["requirement_id"] == changed["new"]["requirement_id"] for case in cases)

    retired = client.post(f"/projects/{project_id}/sources/{v2['id']}/impact/{removed['id']}", json={"action": "retire"})
    assert retired.status_code == 200
    assert retired.json()["open"] == 0
    requirements = {item["id"]: item for item in client.get(f"/projects/{project_id}/requirements").json()}
    assert requirements[export["id"]]["approval_status"] == "rejected"
    assert requirements[refund["id"]]["approval_status"] == "rejected"
    assert requirements[changed["new"]["requirement_id"]]["approval_status"] == "approved"


def test_reset_project_clears_data_and_keeps_setup(client, created_project):
    project_id = created_project["id"]
    project_name = created_project["name"]
    _upload(client, project_id, "billing.md", b"# Billing\n\nA customer must confirm the order before payment is taken.\n")
    _approve_all(client, project_id)
    assert client.post(f"/projects/{project_id}/requirements/generate-test-cases").status_code == 200
    cases = client.get(f"/projects/{project_id}/test-cases").json()
    case = next(item for item in cases if item["requirement_id"])
    assert client.post(f"/projects/{project_id}/test-cases/bulk", json={"ids": [case["id"]], "approval_status": "approved"}).status_code == 200
    env_id = next(env["id"] for env in created_project["environments"] if not env["is_read_only"])
    run = client.post(f"/projects/{project_id}/test-cases/{case['id']}/manual-run", json={"environment_id": env_id, "status": "PASS", "notes": "Checked in QA."})
    assert run.status_code == 201, run.text

    wrong = client.post(f"/projects/{project_id}/reset", json={"confirm_name": "Wrong Name"})
    assert wrong.status_code == 422

    reset = client.post(f"/projects/{project_id}/reset", json={"confirm_name": project_name})
    assert reset.status_code == 200, reset.text
    cleared = reset.json()["cleared"]
    assert cleared["sources"] == 1
    assert cleared["requirements"] >= 1
    assert cleared["test_cases"] >= 1
    assert cleared["executions"] == 1
    assert cleared["evidence_items"] >= 1

    assert client.get(f"/projects/{project_id}/sources").json() == []
    assert client.get(f"/projects/{project_id}/requirements").json() == []
    assert client.get(f"/projects/{project_id}/test-cases").json() == []
    assert client.get(f"/projects/{project_id}/executions").json() == []
    project_after = client.get(f"/projects/{project_id}").json()
    assert len(project_after["environments"]) == len(created_project["environments"])
    assert any(event["action"] == "project.reset" for event in client.get(f"/projects/{project_id}/audit").json())

    # Fresh upload works cleanly after reset
    fresh = _upload(client, project_id, "fresh.md", b"# Fresh\n\nA customer can download an invoice after payment.\n")
    assert fresh["version"] == 1

