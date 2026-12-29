from __future__ import annotations

from app.traceability import build_scenario_steps


RELATED = {
    "understanding": [{"title": "Billing", "description": "Customers pay for a plan.", "source_refs": ["Paragraph 10"], "basis": "explicit", "severity": None}],
    "business_rules": [{"title": "Payment first", "description": "Access starts after payment.", "source_refs": ["Paragraph 10"], "basis": "explicit", "severity": None}],
    "dependencies": [],
    "risks": [{"title": "Unpaid access", "description": "A user could enter without paying.", "source_refs": ["Paragraph 10"], "basis": "inferred", "severity": "high"}],
    "questions": [],
    "assumptions": [],
}


def test_step_count_follows_the_scenario_and_stays_short():
    rule = "A paid plan starts only after successful payment."
    positive = build_scenario_steps("positive", rule, "Paragraph 10 · Billing", RELATED)
    negative = build_scenario_steps("negative", rule, "Paragraph 10 · Billing", RELATED)
    performance = build_scenario_steps("performance", rule, "Paragraph 10 · Billing", RELATED)
    responsive = build_scenario_steps("responsive", rule, "Paragraph 10 · Billing", RELATED)

    assert 3 <= len(positive) <= 5
    assert 3 <= len(negative) <= 5
    assert 3 <= len(performance) <= 5
    assert len({len(positive), len(negative), len(performance), len(responsive)}) > 1
    assert all(len(step["action"]) <= 160 for step in positive + negative + performance)
    assert all(step["number"] == index for index, step in enumerate(positive, 1))
    assert "Record the final result" not in " ".join(step["action"] for step in positive)
    assert positive[0]["action"] == "Open Billing."
    assert "Paragraph 10 · Billing (Billing)" not in positive[0]["action"]


def test_generated_case_has_short_preconditions_and_test_data(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("billing.md", b"# Billing\n\nA paid plan starts only after successful payment.\n", "text/markdown")},
    )
    assert imported.status_code == 201, imported.text
    requirement = client.get(f"/projects/{project_id}/requirements").json()[0]
    assert requirement["applicable_types"]
    client.patch(f"/projects/{project_id}/requirements/{requirement['id']}", json={"approval_status": "approved"})
    generated = client.post(f"/projects/{project_id}/requirements/{requirement['id']}/test-cases")
    assert generated.status_code == 200, generated.text
    case = generated.json()["test_cases"][0]
    details = case["details"]
    assert 3 <= len(details["steps"]) <= 5
    assert details["preconditions"]
    assert details["test_data"]
    assert all(len(item) < 180 for item in details["preconditions"] + details["test_data"])
    assert not any(item.startswith("Requirement text:") for item in details["test_data"])
    assert "Billing" in details["preconditions"][0]
    by_type = {item["scenario_type"]: item["details"] for item in generated.json()["test_cases"]}
    if "positive" in by_type and "negative" in by_type:
        assert by_type["positive"]["preconditions"] != by_type["negative"]["preconditions"]
        assert by_type["positive"]["test_data"] != by_type["negative"]["test_data"]
    assert "Trial choices" not in details["preconditions"][0]
