from __future__ import annotations

from io import BytesIO

from openpyxl import load_workbook


def test_upload_creates_analysis_validation_and_traceable_export(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("billing.md", b"# Billing\n\nA paid plan starts only after successful payment.\nStripe sends a receipt after payment.\n", "text/markdown")},
    )
    assert imported.status_code == 201, imported.text
    source = imported.json()
    analysis = client.get(f"/projects/{project_id}/sources/{source['id']}/analysis").json()
    assert analysis["status"] == "draft"
    assert analysis["business_rules"]

    requirement = client.get(f"/projects/{project_id}/requirements").json()[0]
    assert requirement["page_ref"]
    assert "[Paragraph" not in requirement["rule_text"]
    client.patch(f"/projects/{project_id}/requirements/{requirement['id']}", json={"approval_status": "approved"})
    generated = client.post(f"/projects/{project_id}/requirements/{requirement['id']}/test-cases")
    assert generated.status_code == 200, generated.text
    case = generated.json()["test_cases"][0]
    assert case["requirement_id"] == requirement["id"]
    assert case["details"]["trace"]["page_ref"] == requirement["page_ref"]
    assert case["details"]["steps"]
    assert "Open the application" not in case["steps"]
    assert "Perform the documented action." not in case["steps"]
    assert any(requirement["rule_text"].rstrip(".") in step["action"] or requirement["rule_text"].rstrip(".") in step["expected"] for step in case["details"]["steps"])
    assert all("stays ready for the next action" not in step["expected"] for step in case["details"]["steps"])
    assert case["details"]["related"]["understanding"]

    approved = client.patch(f"/projects/{project_id}/test-cases/{case['id']}", json={"approval_status": "approved"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["details"]["related"]["business_rules"]

    report = client.get(f"/projects/{project_id}/validation")
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["source"]["file_name"] == "billing.md"
    assert body["requirements"]["approved"] >= 1
    assert any(item["requirement_id"] == requirement["id"] and item["scenario_count"] >= 1 for item in body["traceability"])

    exported = client.get(f"/projects/{project_id}/export.xlsx")
    assert exported.status_code == 200, exported.text
    assert "spreadsheetml" in exported.headers["content-type"]
    workbook = load_workbook(BytesIO(exported.content))
    assert workbook.sheetnames == ["Test cases"]
    headers = [cell.value for cell in workbook["Test cases"][1]]
    assert headers == ["Test case ID", "Scenario", "Type", "Approval", "Requirement", "Source reference", "Preconditions", "Test data", "Steps", "Expected result"]
    assert "Business rules" not in headers
    assert workbook["Test cases"].max_row >= 2
    first_case = [cell.value for cell in workbook["Test cases"][2]]
    assert str(first_case[0]).startswith("TC-")
    assert "Expected:" in str(first_case[headers.index("Steps")])
    assert case["display_id"].startswith("TC-")


def test_revalidate_adds_missing_requirements_without_removing_approved_ones(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("access.md", b"# Access\n\nA registered user can reset an account password by email.\n", "text/markdown")},
    )
    source = imported.json()
    requirement = client.get(f"/projects/{project_id}/requirements").json()[0]
    client.patch(f"/projects/{project_id}/requirements/{requirement['id']}", json={"approval_status": "approved"})
    report = client.post(f"/projects/{project_id}/sources/{source['id']}/revalidate")
    assert report.status_code == 200, report.text
    remaining = client.get(f"/projects/{project_id}/requirements").json()
    assert any(item["id"] == requirement["id"] and item["approval_status"] == "approved" for item in remaining)


def test_locate_and_related_findings_follow_document_paragraphs():
    from types import SimpleNamespace

    from app.schemas import AnalysisItem, SourceAnalysis
    from app.traceability import locate_requirement_ref, related_findings

    extracted = "# Upgrade\nUser pays only the prorated difference.  [Paragraph 269 · Overlay Strategists → Portfolio Hedger]\n• Trial duration: 30 days.  [Paragraph 6 · Global Business Rules]\n"
    assert locate_requirement_ref(extracted, "User pays only the prorated difference.", "Line 245 · Overlay Strategists → Portfolio Hedger") == "Paragraph 269 · Overlay Strategists → Portfolio Hedger"
    assert locate_requirement_ref(extracted, "Trial duration: 30 days.", "Line 9 · Global Business Rules") == "Paragraph 6 · Global Business Rules"

    analysis = SourceAnalysis(
        source_id="source",
        source_hash="a" * 64,
        source_file_name="frd.docx",
        analyzed_at="2026-12-19T00:00:00Z",
        status="draft",
        summary="Upgrade journeys",
        flows=[
            AnalysisItem(title="Trial choices", description="Trial paths", source_refs=["Use Case 1 — Trial Options and Expiry · ¶14–50"], basis="explicit"),
            AnalysisItem(title="Plan changes", description="Upgrades take effect after payment.", source_refs=["Use Case 3 — Upgrade · ¶197–323"], basis="explicit"),
        ],
        business_rules=[
            AnalysisItem(title="Trial eligibility", description="Trial lasts 30 days.", source_refs=["Use Case 1 — Trial Duration · ¶27–31"], basis="explicit"),
            AnalysisItem(title="Upgrade billing", description="Stripe proration is used for upgrades.", source_refs=["Use Case 3 — Billing Logic and Activation · ¶222–234"], basis="explicit"),
        ],
        dependencies=[AnalysisItem(title="Stripe Billing", description="Stripe calculates proration.", source_refs=["Use Case 3 — Upgrade · ¶197–323"], basis="explicit")],
        risks=[],
        questions=[],
        assumptions=[],
        analysis_note="",
    )
    requirement = SimpleNamespace(rule_text="User pays only the prorated difference.", page_ref="Paragraph 269 · Overlay Strategists → Portfolio Hedger")
    related = related_findings(analysis, requirement, None)
    assert related["understanding"][0]["title"] == "Plan changes"
    assert related["business_rules"][0]["title"] == "Upgrade billing"
    assert related["dependencies"][0]["title"] == "Stripe Billing"

    from app.traceability import build_scenario_steps
    steps = build_scenario_steps("positive", "User pays only the prorated difference.", "Paragraph 269 · Overlay Strategists → Portfolio Hedger", related)
    joined = " ".join(step["action"] for step in steps)
    assert "Overlay Strategists" in joined
    assert "Portfolio Hedger" in joined
    assert "prorated difference" in joined
    assert "Perform the documented action" not in joined
