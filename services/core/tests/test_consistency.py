from __future__ import annotations


def test_rejecting_a_requirement_rejects_its_scenarios_and_summary_stays_consistent(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("billing.md", b"# Billing\n\nA paid plan starts only after successful payment.\n", "text/markdown")},
    )
    assert imported.status_code == 201, imported.text
    requirement = client.get(f"/projects/{project_id}/requirements").json()[0]
    client.patch(f"/projects/{project_id}/requirements/{requirement['id']}", json={"approval_status": "approved"})
    generated = client.post(f"/projects/{project_id}/requirements/{requirement['id']}/test-cases")
    assert generated.status_code == 200, generated.text
    case = generated.json()["test_cases"][0]
    client.patch(f"/projects/{project_id}/test-cases/{case['id']}", json={"approval_status": "approved"})

    rejected = client.patch(f"/projects/{project_id}/requirements/{requirement['id']}", json={"approval_status": "rejected"})
    assert rejected.status_code == 200, rejected.text
    leftover = [item for item in client.get(f"/projects/{project_id}/test-cases").json() if item["requirement_id"] == requirement["id"]]
    assert leftover
    assert all(item["approval_status"] == "rejected" for item in leftover)

    compact = client.get(f"/projects/{project_id}/test-cases?compact=true").json()
    assert all(item["approval_status"] != "rejected" for item in compact)
    assert all(item["steps"] == [] for item in compact)
    assert all(isinstance(item.get("step_count"), int) for item in compact)

    brief = client.get(f"/projects/{project_id}/validation?brief=true").json()
    assert "traceability" not in brief
    assert brief["scenarios"]["approved"] == 0

    summary = client.get(f"/projects/{project_id}/summary")
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["requirements"]["rejected"] >= 1
    assert body["scenarios"]["approved"] == 0

    report = client.get(f"/projects/{project_id}/validation").json()
    assert report["scenarios"]["approved"] == 0
    assert report["scenarios"]["detailed"] == 0
    assert report["scenarios"]["rejected"] >= 1

    exported = client.get(f"/projects/{project_id}/export.xlsx")
    assert exported.status_code == 200, exported.text
