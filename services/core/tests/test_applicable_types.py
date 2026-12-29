from __future__ import annotations

from app.classify import requirement_priority
from app.services import applicable_scenario_types


def test_logging_rule_skips_ui_types_and_keeps_functional_coverage():
    types = applicable_scenario_types("All payment and recovery events must be logged.", "Paragraph 40 · Billing")
    assert types == ["positive"]
    assert "responsive" not in types
    assert "accessibility" not in types
    assert "navigation" not in types
    assert "usability" not in types


def test_checkout_screen_rule_includes_ui_types_only_when_the_rule_is_user_facing():
    types = applicable_scenario_types("The checkout page must display the selected plan price.", "Paragraph 18 · Checkout")
    assert {"positive", "usability"} <= set(types)
    assert not {"responsive", "accessibility", "navigation", "boundary"} & set(types)


def test_workbook_style_titles_are_specific_to_the_rule():
    from app.case_writer import write

    rule = "If no valid payment method exists on the trial expiry date, the user is downgraded to the Curious Explorer (Free) plan."
    types = applicable_scenario_types(rule, "Paragraph 78 · Cancellation During Trial")
    assert types == ["positive", "negative", "edge_case"]
    assert write("positive", rule)["title"] == "Verify the user is downgraded to the Curious Explorer (Free) plan when no valid payment method exists on the trial expiry date"
    assert write("negative", rule)["title"] == "Verify the user is not downgraded to the Curious Explorer (Free) plan when a valid payment method exists on the trial expiry date"
    assert "logged" in write("positive", "All payment and recovery events must be logged.")["title"]
    admin = "Administrator can manually reactivate a subscription."
    assert "security" in applicable_scenario_types(admin, "Paragraph 50 · Admin")
    assert write("security", admin)["title"] == "Verify a user without administrator rights cannot manually reactivate a subscription"


def test_paragraph_reference_does_not_count_as_a_page_surface():
    types = applicable_scenario_types("Portfolio data is retained for 30 days after subscription expiry.", "Paragraph 25 · Retention")
    assert "boundary" in types
    assert "responsive" not in types
    assert "navigation" not in types


def test_priority_puts_billing_ahead_of_display_text():
    assert requirement_priority("A paid plan starts only after successful payment.") == "P1"
    assert requirement_priority("The customer must confirm the selected plan.") == "P2"
    assert requirement_priority("The plan name is shown in the header.") == "P3"


def test_qa_run_flags_same_section_duplicates_and_exposes_priority(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("billing.md", b"# Billing\n\nA paid plan starts only after successful payment.\nA paid plan starts only after successful payment.\nAll payment and recovery events must be logged.\n", "text/markdown")},
    )
    assert imported.status_code == 201, imported.text
    for item in client.get(f"/projects/{project_id}/requirements").json():
        client.patch(f"/projects/{project_id}/requirements/{item['id']}", json={"approval_status": "approved"})
    ran = client.post(f"/projects/{project_id}/qa/run")
    assert ran.status_code == 200, ran.text
    assert ran.json()["requirements"]["duplicates_flagged"] == 1
    requirements = client.get(f"/projects/{project_id}/requirements").json()
    paid = [item for item in requirements if "paid plan starts" in item["rule_text"].casefold()]
    assert len(paid) == 2
    assert {item["approval_status"] for item in paid} == {"approved"}
    assert sorted(item["category"] for item in paid)[0] == "duplicate"
    assert all(item["priority"] == "P1" for item in paid)
    logged = next(item for item in requirements if "must be logged" in item["rule_text"].casefold())
    assert logged["approval_status"] == "approved"
    cases = [item for item in client.get(f"/projects/{project_id}/test-cases").json() if item["requirement_id"] == logged["id"] and item["approval_status"] != "rejected"]
    types = {item["scenario_type"] for item in cases}
    assert "positive" in types
    assert "responsive" not in types
    assert all(item["priority"] in {"P1", "P2", "P3"} for item in cases)
