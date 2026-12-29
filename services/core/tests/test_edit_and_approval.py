from __future__ import annotations


def test_requirement_and_scenario_edits_reset_approval_and_generation_requires_approval(client, created_project):
    project = created_project
    imported = client.post(
        f"/projects/{project['id']}/sources",
        files={"file": ("billing.md", b"# Billing\n\nA paid plan starts after successful payment.\n", "text/markdown")},
    )
    assert imported.status_code == 201, imported.text
    requirement = client.get(f"/projects/{project['id']}/requirements").json()[0]

    edited = client.patch(
        f"/projects/{project['id']}/requirements/{requirement['id']}",
        json={"rule_text": "A paid plan starts only after successful payment.", "actors": ["Customer"], "category": "billing"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["rule_text"] == "A paid plan starts only after successful payment."
    assert edited.json()["approval_status"] == "pending"
    assert edited.json()["actors"] == ["Customer"]

    blocked = client.post(f"/projects/{project['id']}/requirements/{requirement['id']}/test-cases")
    assert blocked.status_code == 409

    approved = client.patch(f"/projects/{project['id']}/requirements/{requirement['id']}", json={"approval_status": "approved"})
    assert approved.json()["approval_status"] == "approved"
    generated = client.post(f"/projects/{project['id']}/requirements/generate-test-cases")
    assert generated.status_code == 200, generated.text
    created_types = {item["scenario_type"] for item in generated.json()["test_cases"]}
    assert generated.json()["created"] >= 2
    assert {"positive", "negative"} <= created_types
    assert "responsive" not in created_types

    case = generated.json()["test_cases"][0]
    updated = client.patch(
        f"/projects/{project['id']}/test-cases/{case['id']}",
        json={"title": "Paid plan starts after payment", "steps": ["Open checkout", "Pay successfully"], "expected_result": "The paid plan is active."},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["approval_status"] == "pending"
    assert updated.json()["title"] == "Paid plan starts after payment"

    client.patch(f"/projects/{project['id']}/requirements/{requirement['id']}", json={"rule_text": "Edited again after approval."})
    blocked_case = client.patch(f"/projects/{project['id']}/test-cases/{case['id']}", json={"approval_status": "approved"})
    assert blocked_case.status_code == 409


def test_analysis_can_be_edited_and_marked_reviewed(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("subscription.md", b"# Subscription\n\nBilling starts after successful payment.\n", "text/markdown")},
    )
    source = imported.json()
    url = f"/projects/{project_id}/sources/{source['id']}/analysis"
    payload = {
        "source_id": source["id"],
        "source_hash": source["file_hash"],
        "source_file_name": source["file_name"],
        "analyzed_at": "2026-12-18T10:00:00Z",
        "status": "draft",
        "summary": "The subscription becomes active only after successful payment.",
        "flows": [{"title": "Purchase", "description": "Customer confirms and pays.", "source_refs": ["Subscription · Line 3"], "basis": "explicit"}],
        "business_rules": [],
        "dependencies": [],
        "risks": [],
        "questions": [],
        "assumptions": [],
        "analysis_note": "Draft analysis for review.",
    }
    assert client.put(url, json=payload).status_code == 200
    payload["summary"] = "Edited summary: payment must succeed before activation."
    payload["business_rules"] = [{"title": "Pay first", "description": "Activation follows successful payment.", "source_refs": ["Subscription · Line 3"], "basis": "explicit"}]
    saved = client.put(url, json=payload)
    assert saved.status_code == 200, saved.text
    assert saved.json()["summary"].startswith("Edited summary")
    reviewed = client.patch(url, json={"status": "reviewed"})
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["status"] == "reviewed"
    assert client.get(url).json()["status"] == "reviewed"
