from __future__ import annotations


def test_rewrite_moves_old_cases_to_the_new_style_and_back_to_review(client, created_project):
    project_id = created_project["id"]
    rule = b"If no valid payment method exists on the trial expiry date, the user is downgraded to the Free plan.\n"
    client.post(f"/projects/{project_id}/sources", files={"file": ("trial.md", b"# Trial\n\n" + rule, "text/markdown")})
    for item in client.get(f"/projects/{project_id}/requirements").json():
        client.patch(f"/projects/{project_id}/requirements/{item['id']}", json={"approval_status": "approved"})
    client.post(f"/projects/{project_id}/requirements/generate-test-cases")
    cases = client.get(f"/projects/{project_id}/test-cases").json()
    positive = next(item for item in cases if item["scenario_type"] == "positive")
    client.patch(f"/projects/{project_id}/test-cases/{positive['id']}", json={"title": "Old generic title", "steps": ["Open the relevant screen"], "expected_result": "Works."})
    client.post(f"/projects/{project_id}/test-cases/bulk", json={"ids": [item["id"] for item in cases], "approval_status": "approved"})

    result = client.post(f"/projects/{project_id}/test-cases/rewrite")
    assert result.status_code == 200, result.text
    assert result.json()["rewritten"] >= 1
    assert result.json()["kept_with_results"] == 0

    after = next(item for item in client.get(f"/projects/{project_id}/test-cases").json() if item["id"] == positive["id"])
    assert after["title"] == "Verify the user is downgraded to the Free plan when no valid payment method exists on the trial expiry date"
    assert after["approval_status"] == "pending"
