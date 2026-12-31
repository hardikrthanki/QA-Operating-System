from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from app import main as main_module
from app.main import RUNS
from app.scenario_plan import (
    ScenarioPlan, ScenarioPlanError, draft_prompt, parse_model_json, parse_text_flow, plan_from_model_output, plan_to_text,
)
from test_agents import _make_project
from test_live_runner import _serve, _url

DESCRIPTION = "Open the zones page. The page should show Zones. Then check that the total is 42."


def _expectation(step: str = "Zones", text: str = "Zones", item_id: str = "zones_text") -> dict:
    return {
        "id": item_id, "step": step, "kind": "screen_text", "text": text, "statement": f"Shows {text}",
        "source": "user", "source_ref": "Tester wrote: the zones page shows Zones",
    }


def _base(**overrides) -> dict:
    data = {
        "title": "Zones page", "business_flow": "Open the zones page", "mode": "read_only",
        "steps": [{"name": "Zones", "path": "/", "purpose": "Zones page opens"}],
        "expectations": [_expectation()],
    }
    data.update(overrides)
    return data


MANUAL_PLAN = {
    "title": "Zones page loads",
    "business_flow": "Open the zones page and check the heading.",
    "steps": [{"name": "Zones", "path": "/", "purpose": "Zones page opens"}],
    "expectations": [_expectation()],
}

MODEL_DRAFT = {
    "title": "Zones page",
    "mode": "read_only",
    "steps": [{
        "name": "Zones", "path": "/", "purpose": "Open zones", "modules": ["Masters"], "writes_data": False,
        "actions": [{"type": "click", "target": "Delete branch"}],
        "expect_text": ["Invented value 77"], "forbid_text": [],
    }],
    "expectations": [
        {"id": "zones_text", "step": "Zones", "kind": "screen_text", "text": "Zones", "statement": "Page shows Zones",
         "source": "user", "source_ref": "The page should show Zones"},
        {"id": "total_value", "step": "Zones", "kind": "screen_text", "text": "99", "statement": "Total is 99",
         "source": "user", "source_ref": "total should be 99"},
    ],
    "clarifications": [],
    "data_changes": [],
    "inputs": {"quantity": 999},
    "record_prefix": "PROD",
    "login_role": "ADMIN",
}


# Plan layer: no server, no database.

def test_model_draft_keeps_only_expectations_the_tester_wrote_and_strips_actions_and_inputs():
    plan = plan_from_model_output(MODEL_DRAFT, DESCRIPTION)

    assert [item.id for item in plan.expectations] == ["zones_text"]
    assert plan.expectations[0].source == "agent_suggested"
    assert plan.expectations[0].status == "pending_review"
    assert plan.steps[0].actions == []
    assert plan.steps[0].expect_text == []
    assert plan.inputs == {} and plan.login_role is None and plan.demo_account is None
    assert plan.record_prefix == "QA-TEST"
    assert plan.status == "draft" and plan.approved_fingerprint is None
    assert any(line == "Needs a value from you: Total is 99" for line in plan.clarifications)
    assert any("Invented value 77" in line for line in plan.clarifications)
    assert plan.business_flow == DESCRIPTION


def test_model_draft_that_writes_data_is_marked_full_and_still_needs_approval():
    raw = {"steps": [{"name": "Create", "path": "/", "writes_data": True}], "data_changes": ["Creates one QA-TEST zone"],
           "expectations": [{"id": "zone_made", "step": "Create", "kind": "screen_text", "text": "zone",
                             "statement": "Zone is created", "source": "user", "source_ref": "create a zone"}]}
    plan = plan_from_model_output(raw, "Create a zone named QA-TEST Zone and check it appears.")
    assert plan.mode == "full"
    assert plan.status == "draft"
    with pytest.raises(ScenarioPlanError):
        plan.to_live_plan()


def test_model_output_must_be_a_json_plan_object():
    with pytest.raises(ScenarioPlanError):
        plan_from_model_output(["not", "a", "plan"], DESCRIPTION)
    with pytest.raises(ScenarioPlanError):
        plan_from_model_output({"steps": []}, DESCRIPTION)
    with pytest.raises(ScenarioPlanError):
        parse_model_json("Sure! Here is your plan")
    assert parse_model_json('{"steps": []}') == {"steps": []}


def test_draft_prompt_carries_the_tester_words_and_forbids_invented_values():
    prompt = draft_prompt("Open zones and check Zones.")
    assert "Open zones and check Zones." in prompt
    assert "Never invent expected values" in prompt
    assert "only with button, field and value" in prompt


def test_manual_plan_needs_approval_and_any_edit_invalidates_it():
    plan = ScenarioPlan.model_validate(_base())
    fingerprint = plan.fingerprint()

    with pytest.raises(ScenarioPlanError, match="Approve this plan"):
        plan.to_live_plan()
    with pytest.raises(ScenarioPlanError, match="changed after you reviewed"):
        plan.approve("0" * 64, False)

    plan.approve(fingerprint, False)
    assert plan.status == "approved" and plan.pending_count() == 0
    assert plan.to_live_plan().steps[0].expect_text == ["Zones"]

    edited = plan.model_copy(deep=True)
    edited.expectations[0].text = "Zone"
    assert edited.fingerprint() != fingerprint
    assert edited.approved_fingerprint == fingerprint
    with pytest.raises(ScenarioPlanError, match="Approve this plan"):
        edited.to_live_plan()


def test_open_questions_and_steps_without_expected_results_block_approval():
    with_question = ScenarioPlan.model_validate(_base(clarifications=["What is the expected total?"]))
    with pytest.raises(ScenarioPlanError, match="Resolve these"):
        with_question.approve(with_question.fingerprint(), False)

    uncovered = ScenarioPlan.model_validate(_base(steps=[
        {"name": "Zones", "path": "/", "purpose": "a"}, {"name": "Other", "path": "/other", "purpose": "b"},
    ]))
    assert "Step 'Other' has no expected result yet" in uncovered.open_items()
    with pytest.raises(ScenarioPlanError, match="Other"):
        uncovered.approve(uncovered.fingerprint(), False)


def test_write_steps_need_full_mode_listed_changes_and_explicit_confirmation():
    write_step = {"name": "Create", "path": "/", "purpose": "Create a QA-TEST zone", "writes_data": True}
    create_expectation = _expectation(step="Create", text="Zones", item_id="zone_listed")

    with pytest.raises(ValidationError, match="must list what those writes change"):
        ScenarioPlan.model_validate(_base(mode="full", steps=[write_step], expectations=[create_expectation]))
    with pytest.raises(ValidationError, match="needs mode 'full'"):
        ScenarioPlan.model_validate(_base(mode="read_only", steps=[write_step], expectations=[create_expectation],
                                          data_changes=["Creates one QA-TEST zone"]))

    plan = ScenarioPlan.model_validate(_base(mode="full", steps=[write_step], expectations=[create_expectation],
                                             data_changes=["Creates one QA-TEST zone"]))
    with pytest.raises(ScenarioPlanError, match="Confirm the data changes"):
        plan.approve(plan.fingerprint(), False)
    plan.approve(plan.fingerprint(), True)
    assert plan.to_live_plan().mode == "full"


def test_unsafe_plans_are_rejected_when_saved_not_when_run():
    with pytest.raises(ValidationError, match="QA-TEST"):
        ScenarioPlan.model_validate(_base(record_prefix="PROD"))
    with pytest.raises(ValidationError, match="Refused destructive click"):
        ScenarioPlan.model_validate(_base(mode="full", data_changes=["Deletes a branch"], steps=[{
            "name": "Zones", "path": "/", "purpose": "Delete", "writes_data": True,
            "actions": [{"type": "click", "target": "Delete branch"}],
        }]))
    with pytest.raises(ValidationError):
        ScenarioPlan.model_validate(_base(script="fetch('https://evil.example')"))
    with pytest.raises(ValidationError):
        ScenarioPlan.model_validate(_base(steps=[{"name": "Zones", "path": "https://evil.example/", "purpose": "x"}]))


def test_expectation_must_point_at_a_step_in_the_plan():
    with pytest.raises(ValidationError, match="not in this plan"):
        ScenarioPlan.model_validate(_base(expectations=[_expectation(step="Missing")]))


# Endpoints: the local model, the environment guard, approval and the run lock.

def test_draft_reports_an_unreachable_local_model_instead_of_inventing_a_plan(client, monkeypatch):
    def offline(provider, prompt):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(main_module, "complete_local", offline)
    project_id = _make_project(client, "Scenario Offline Model")
    response = client.post(f"/projects/{project_id}/scenario-plans/draft", json={"description": DESCRIPTION})
    assert response.status_code == 503
    assert "not reachable" in response.json()["detail"]
    assert client.get(f"/projects/{project_id}/scenario-plans").json() == []


def test_draft_from_plain_language_is_saved_as_a_draft_and_cannot_be_approved_with_open_questions(client, monkeypatch):
    prompts: list[str] = []

    def fake_model(provider, prompt):
        prompts.append(prompt)
        return json.dumps(MODEL_DRAFT), {"model": "fake"}

    monkeypatch.setattr(main_module, "complete_local", fake_model)
    project_id = _make_project(client, "Scenario Draft")
    response = client.post(f"/projects/{project_id}/scenario-plans/draft", json={"description": DESCRIPTION})
    assert response.status_code == 201, response.text
    draft = response.json()
    assert DESCRIPTION in prompts[0]
    assert draft["status"] == "draft" and draft["source"] == "model"
    assert draft["expectations"] == 1 and draft["pending_review"] == 1
    assert draft["open_items"], "questions from the draft must be shown before approval"
    assert draft["writes_data"] is False

    refused = client.post(f"/projects/{project_id}/scenario-plans/{draft['id']}/approve",
                          json={"fingerprint": draft["fingerprint"]})
    assert refused.status_code == 409 and "Resolve these" in refused.json()["detail"]

    monkeypatch.setattr(main_module, "complete_local", lambda provider, prompt: ("Here is a plan: not json", {}))
    bad = client.post(f"/projects/{project_id}/scenario-plans/draft", json={"description": DESCRIPTION})
    assert bad.status_code == 422 and "valid JSON" in bad.json()["detail"]


def test_manual_plan_runs_only_after_approval_on_an_allowlisted_non_production_environment(client):
    server = _serve()
    try:
        project_id = _make_project(client, "Scenario Lifecycle")
        environments = client.get(f"/projects/{project_id}").json()["environments"]
        qa = next(env for env in environments if env["name"] == "QA")
        prod = next(env for env in environments if env["name"] == "Prod")

        created = client.post(f"/projects/{project_id}/scenario-plans", json=MANUAL_PLAN)
        assert created.status_code == 201, created.text
        plan_id, fingerprint = created.json()["id"], created.json()["fingerprint"]
        assert created.json()["status"] == "draft" and created.json()["pending_review"] == 1
        run_url = f"/projects/{project_id}/scenario-plans/{plan_id}/run"

        assert client.post(run_url, json={"environment_id": qa["id"]}).status_code == 403, "QA is not allowlisted yet"
        assert client.post(run_url, json={"environment_id": prod["id"]}).status_code == 403, "production never runs"
        assert client.post(run_url, json={"environment_id": str(uuid4())}).status_code == 404

        assert client.patch(f"/projects/{project_id}/environments/{qa['id']}",
                            json={"base_url": _url(server) + "/", "is_allowlisted": True}).status_code == 200
        before = client.post(run_url, json={"environment_id": qa["id"]})
        assert before.status_code == 409 and "Approve this plan" in before.json()["detail"]

        assert client.post(f"/projects/{project_id}/scenario-plans/{plan_id}/approve",
                           json={"fingerprint": "0" * 64}).status_code == 409
        approved = client.post(f"/projects/{project_id}/scenario-plans/{plan_id}/approve", json={"fingerprint": fingerprint})
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved" and approved.json()["pending_review"] == 0

        edit = {**MANUAL_PLAN, "expectations": [_expectation(text="Not on this page")]}
        assert client.put(f"/projects/{project_id}/scenario-plans/{plan_id}", json=edit).status_code == 409

        # The test page sends POST /save on load. Blocked and unclassified, it leaves the screen unverified.
        unclassified = client.post(run_url, json={"environment_id": qa["id"]}).json()
        assert unclassified["result"] == "NOT_VERIFIED", unclassified["log"]
        assert "Blocked requests: this screen may not have shown its data" in unclassified["log"]
        assert client.post(f"/projects/{project_id}/test-profile/request-rules",
                           json={"request": "POST /save", "decision": "ignore"}).status_code == 200

        run = client.post(run_url, json={"environment_id": qa["id"]})
        assert run.status_code == 201, run.text
        report = run.json()
        assert report["result"] == "PASS", report["log"]
        assert report["plan_fingerprint"] == fingerprint and report["environment"] == qa["name"]
        assert report["ended"] == "finished" and "finished with result PASS" in report["detail"]
        assert report["screenshots"] and report["screenshots"][0]["file"].endswith(".png")
        assert "[PASS] Shows \"Zones\"" in report["log"]

        fetched = client.get(f"/projects/{project_id}/scenario-plans/runs/{report['run_id']}")
        assert fetched.status_code == 200 and fetched.json()["run_id"] == report["run_id"]
        assert client.get(f"/projects/{project_id}/scenario-plans/runs/not-a-run").status_code == 404

        listing = client.get(f"/projects/{project_id}/scenario-plans").json()
        assert [row["id"] for row in listing] == [plan_id] and listing[0]["status"] == "approved"
    finally:
        server.shutdown()
        server.server_close()


def test_scenario_run_refuses_to_overlap_another_live_run(client):
    server = _serve()
    try:
        project_id = _make_project(client, "Scenario Overlap")
        qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
        assert client.patch(f"/projects/{project_id}/environments/{qa['id']}",
                            json={"base_url": _url(server) + "/", "is_allowlisted": True}).status_code == 200
        created = client.post(f"/projects/{project_id}/scenario-plans", json=MANUAL_PLAN).json()
        assert client.post(f"/projects/{project_id}/scenario-plans/{created['id']}/approve",
                           json={"fingerprint": created["fingerprint"]}).status_code == 200

        RUNS.start(project_id, "live")
        try:
            blocked = client.post(f"/projects/{project_id}/scenario-plans/{created['id']}/run", json={"environment_id": qa["id"]})
            assert blocked.status_code == 409
        finally:
            RUNS.finish(project_id, "live", "finished", "test released the lock")

        ran = client.post(f"/projects/{project_id}/scenario-plans/{created['id']}/run", json={"environment_id": qa["id"]})
        assert ran.status_code == 201, ran.text
    finally:
        server.shutdown()
        server.server_close()


def test_shared_record_name_substitutes_placeholder_and_rejects_non_qa_prefix():
    plan = ScenarioPlan.model_validate(_base(
        mode="full",
        data_changes=["Creates {{record_name}}"],
        steps=[{
            "name": "Zones", "path": "/", "purpose": "Create record", "writes_data": True,
            "actions": [{"type": "fill", "label": "Name", "value": "{{record_name}}"}],
        }],
        expectations=[_expectation(text="{{record_name}}")],
    ))
    plan.approve(plan.fingerprint(), True)

    with pytest.raises(ScenarioPlanError, match="QA-TEST"):
        plan.to_live_plan("PROD-RECORD-1")

    compiled = plan.to_live_plan("QA-TEST-HANDOFF-1")
    assert compiled.steps[0].actions[0].value == "QA-TEST-HANDOFF-1"
    assert compiled.steps[0].expect_text == ["QA-TEST-HANDOFF-1"]


def test_record_code_gives_a_short_code_that_changes_with_each_run():
    plan = ScenarioPlan.model_validate(_base(
        mode="full",
        data_changes=["Creates zone {{record_name}}"],
        steps=[{
            "name": "Zones", "path": "/", "purpose": "Create zone", "writes_data": True,
            "actions": [{"type": "fill", "label": "Name", "value": "{{record_name}}"},
                        {"type": "fill", "label": "Code", "value": "{{record_code}}-z"}],
        }],
        expectations=[_expectation(text="{{record_name}}")],
    ))
    plan.approve(plan.fingerprint(), True)

    first = plan.to_live_plan("QA-TEST-20261225-101530").steps[0].actions[1].value
    second = plan.to_live_plan("QA-TEST-20261225-101531").steps[0].actions[1].value
    assert first == "qt-1225101530-z" and second == "qt-1225101531-z"
    assert len(plan.to_live_plan("QA-TEST Handoff").steps[0].actions[1].value) <= 20


def test_multi_user_suite_runs_approved_plans_in_order_and_serves_screenshots(client):
    server = _serve()
    try:
        project_id = _make_project(client, "Scenario Suite")
        qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
        assert client.patch(f"/projects/{project_id}/environments/{qa['id']}",
                            json={"base_url": _url(server) + "/", "is_allowlisted": True}).status_code == 200

        assert client.post(f"/projects/{project_id}/test-profile/request-rules",
                           json={"request": "/save", "decision": "ignore"}).status_code == 200
        p1 = client.post(f"/projects/{project_id}/scenario-plans", json={**MANUAL_PLAN, "title": "User A flow"}).json()
        p2 = client.post(f"/projects/{project_id}/scenario-plans", json={**MANUAL_PLAN, "title": "User B flow"}).json()

        # Refuses to start if any plan in the suite is not approved.
        assert client.post(f"/projects/{project_id}/scenario-plans/{p1['id']}/approve",
                           json={"fingerprint": p1["fingerprint"]}).status_code == 200
        refused = client.post(f"/projects/{project_id}/scenario-plans/run-suite",
                              json={"environment_id": qa["id"], "plan_ids": [p1["id"], p2["id"]]})
        assert refused.status_code == 409 and "User B flow" in refused.json()["detail"]

        assert client.post(f"/projects/{project_id}/scenario-plans/{p2['id']}/approve",
                           json={"fingerprint": p2["fingerprint"]}).status_code == 200

        suite = client.post(f"/projects/{project_id}/scenario-plans/run-suite", json={
            "environment_id": qa["id"], "plan_ids": [p1["id"], p2["id"]], "shared_record_name": "QA-TEST-SUITE-1",
        })
        assert suite.status_code == 201, suite.text
        report = suite.json()
        assert report["kind"] == "suite" and report["result"] == "PASS"
        assert report["shared_record_name"] == "QA-TEST-SUITE-1"
        assert report["plans_completed"] == 2 and [r["plan_title"] for r in report["runs"]] == ["User A flow", "User B flow"]

        shot_file = report["runs"][0]["screenshots"][0]["file"]
        img = client.get(f"/projects/{project_id}/scenario-plans/runs/{report['run_id']}/screenshots/{shot_file}")
        assert img.status_code == 200 and img.headers["content-type"].startswith("image/png")

        runs = client.get(f"/projects/{project_id}/scenario-plans/runs").json()
        assert any(r["run_id"] == report["run_id"] for r in runs)
    finally:
        server.shutdown()
        server.server_close()


def test_parse_text_flow_builds_steps_actions_and_expectations_without_llm(client):
    project_id = _make_project(client, "Scenario Parse Text")
    text = (
        "Role: ADMIN\n"
        "1. Open /zones as Zones list\n"
        "2. Click Add Zone\n"
        "3. Fill Name = {{record_name}}\n"
        "4. Click Save\n"
        "5. Expect {{record_name}}\n"
        "6. Forbid Something went wrong\n"
    )
    created = client.post(f"/projects/{project_id}/scenario-plans/parse-text", json={"text": text, "title": "Admin add zone"})
    assert created.status_code == 201, created.text
    summary = created.json()
    assert summary["title"] == "Admin add zone" and summary["login_role"] == "ADMIN"
    assert summary["writes_data"] is True and summary["status"] == "draft" and summary["expectations"] == 2
    assert summary["open_items"] == []

    detail = client.get(f"/projects/{project_id}/scenario-plans/{summary['id']}").json()
    actions = detail["plan"]["steps"][0]["actions"]
    assert [a["type"] for a in actions] == ["click", "fill", "click"]
    assert actions[1]["value"] == "{{record_name}}"


def test_parser_reads_business_data_checks_and_counts_them_as_expected_results():
    plan = parse_text_flow(
        "Input ltp = 105.5\n"
        "Open /positions as Positions\n"
        "API /api/positions save qty_before = totalQuantity, avg = items.0.avg_price\n"
        "API /api/orders?reference={{record_name}} check items.0.side equals BUY\n"
        "Capture pnl after Net P&L:\n"
        "Compare qty_after increased by 50 from qty_before\n"
        "Compare pnl matches rule net_pnl\n"
        "Compare side is not empty\n"
    )
    actions = plan.steps[0].actions
    assert plan.inputs == {"ltp": 105.5}
    assert [a.type for a in actions] == ["api_check", "api_check", "capture_text", "compare", "compare", "compare"]
    assert actions[0].save == {"qty_before": "totalQuantity", "avg": "items.0.avg_price"}
    assert (actions[1].checks[0].field, actions[1].checks[0].op, actions[1].checks[0].value) == ("items.0.side", "equals", "BUY")
    assert actions[2].save_as == "pnl"
    assert (actions[3].checks[0].op, actions[3].checks[0].value, actions[3].checks[0].base) == ("increased_by", 50, "qty_before")
    assert (actions[4].checks[0].op, actions[4].checks[0].value) == ("matches_rule", "net_pnl")
    assert actions[5].checks[0].op == "not_empty"
    # Data checks are expected results, so the step needs no extra screen text before approval.
    assert plan.open_items() == []
    assert plan.mode == "read_only", "filling or reading does not make a step write data"

    with pytest.raises(ScenarioPlanError, match="Could not read the check"):
        parse_text_flow("Open /x\nCompare pnl roughly 10")


def test_parser_reads_list_row_and_count_checks_and_keeps_old_approvals_valid():
    text = ("Open /installations as Installations\n"
            "Count before\n"
            "Select zone_id = West\n"
            "Expect every row Location contains West\n"
            "Check every row's Status is Completed\n"
            "Click Reset\n"
            "Count rows as after\n"
            "Compare after unchanged from before\n")
    plan = parse_text_flow(text)
    actions = plan.steps[0].actions
    assert [a.type for a in actions] == ["count_rows", "select", "rows_check", "rows_check", "click", "count_rows", "compare"]
    assert (actions[2].label, actions[2].value, actions[2].match) == ("Location", "West", "contains")
    assert (actions[3].label, actions[3].value, actions[3].match) == ("Status", "Completed", "equals")
    check = actions[6].checks[0]
    assert (check.field, check.op, check.base, check.value) == ("after", "unchanged", "before", None)
    assert plan.open_items() == [], "a row check is an expected result"
    assert _comparable(parse_text_flow(plan_to_text(plan))) == _comparable(plan)

    # Plans without row checks keep the fingerprint they were approved with before "match" existed.
    plain = parse_text_flow("Open /zones as Zones\nClick Refresh\nExpect Zones")
    before = plain.model_dump(mode="json", exclude={"status", "approved_fingerprint"})
    for item in before["expectations"]:
        item.pop("status", None)
    for key in ("stay", "as_role"):
        del before["steps"][0][key]
    for action in before["steps"][0]["actions"]:
        for key in ("match", "exact", "nth", "optional"):
            del action[key]
    legacy = hashlib.sha256(json.dumps(before, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    assert plain.fingerprint() == legacy


def test_shared_record_name_reaches_api_paths_and_rejects_unsafe_characters():
    plan = parse_text_flow("Open /orders\nAPI /api/orders?reference={{record_name}} check totalCount equals 1")
    plan.approve(plan.fingerprint(), False)
    live = plan.to_live_plan("QA-TEST-ORD-1")
    assert live.steps[0].actions[0].path == "/api/orders?reference=QA-TEST-ORD-1"
    for bad in ['QA-TEST"x', "QA-TEST\\x", "QA-TEST/../x"]:
        with pytest.raises(ScenarioPlanError):
            plan.to_live_plan(bad)


def test_model_draft_keeps_actions_only_when_the_tester_named_the_button_and_field():
    raw = {
        "steps": [{"name": "Zones", "path": "/zones", "actions": [
            {"type": "click", "target": "Add Zone"},
            {"type": "fill", "label": "Name", "value": "{{record_name}}"},
            {"type": "click", "target": "Delete all"},
        ]}],
        "expectations": [{"id": "zone_listed", "step": "Zones", "kind": "screen_text", "text": "Zones",
                          "statement": "Zones list shows", "source": "user", "source_ref": "check Zones"}],
    }
    plan = plan_from_model_output(raw, "Open /zones, click Add Zone, enter the Name and check Zones.")
    assert [(a.type, a.target or a.label) for a in plan.steps[0].actions] == [("click", "Add Zone"), ("fill", "Name")]
    assert any("Delete all" in line for line in plan.clarifications)


def test_draft_endpoint_converts_step_text_without_calling_the_model(client, monkeypatch):
    def must_not_run(provider, prompt):
        raise AssertionError("the model must not be called for text that is already written as steps")

    monkeypatch.setattr(main_module, "complete_local", must_not_run)
    project_id = _make_project(client, "Scenario Draft Parser First")
    response = client.post(f"/projects/{project_id}/scenario-plans/draft",
                           json={"description": "Open /zones\nExpect Zones"})
    assert response.status_code == 201, response.text
    assert response.json()["source"] == "text_parser" and response.json()["open_items"] == []


def test_write_flows_need_an_environment_marked_as_a_test_data_sandbox(client):
    server = _serve()
    try:
        project_id = _make_project(client, "Scenario Sandbox Flag")
        environments = client.get(f"/projects/{project_id}").json()["environments"]
        qa = next(env for env in environments if env["name"] == "QA")
        prod = next(env for env in environments if env["name"] == "Prod")
        assert qa["allows_test_writes"] is False
        assert client.patch(f"/projects/{project_id}/environments/{prod['id']}",
                            json={"allows_test_writes": True}).status_code == 422
        assert client.patch(f"/projects/{project_id}/environments/{qa['id']}",
                            json={"base_url": _url(server) + "/", "is_allowlisted": True}).status_code == 200

        created = client.post(f"/projects/{project_id}/scenario-plans/parse-text", json={
            "text": "Open /w1 as Write one\nWrites: posts one QA-TEST row\nExpect Write one",
        }).json()
        assert client.post(f"/projects/{project_id}/scenario-plans/{created['id']}/approve",
                           json={"fingerprint": created["fingerprint"], "confirm_data_changes": True}).status_code == 200
        run_url = f"/projects/{project_id}/scenario-plans/{created['id']}/run"
        refused = client.post(run_url, json={"environment_id": qa["id"]})
        assert refused.status_code == 403 and "test-data sandbox" in refused.json()["detail"]

        flagged = client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={"allows_test_writes": True})
        assert flagged.status_code == 200 and flagged.json()["allows_test_writes"] is True
        ran = client.post(run_url, json={"environment_id": qa["id"]})
        assert ran.status_code == 201, ran.text
        assert ran.json()["result"] == "PASS", ran.json()["log"]
    finally:
        server.shutdown()
        server.server_close()


# A small controlled trading app: place an option order, then check the saved order, the position and the P&L.

class _TradingApp:
    def __init__(self, pnl_bug: bool = False):
        self.orders: list[dict] = []
        self.ltp = 105.5
        self.pnl_bug = pnl_bug

    def position(self) -> dict:
        qty = sum(order["quantity"] if order["side"] == "BUY" else -order["quantity"] for order in self.orders)
        cost = sum(order["quantity"] * order["price"] for order in self.orders if order["side"] == "BUY")
        avg = round(cost / qty, 2) if qty else 0
        pnl = (self.ltp - avg) * qty * (2 if self.pnl_bug else 1)
        return {"quantity": qty, "avg_price": avg, "pnl": round(pnl, 2)}


TRADE_PAGE = (
    "<!doctype html><html><body><h1>New order</h1>"
    "<label>Portfolio <select id='portfolio'><option>Choose…</option><option>QA-TEST Growth</option></select></label>"
    "<label>Contract <input id='contract'></label><label>Strike <input id='strike'></label>"
    "<label>Expiry <input id='expiry'></label>"
    "<label>Side <select id='side'><option>BUY</option><option>SELL</option></select></label>"
    "<label>Quantity <input id='quantity'></label><label>Price <input id='price'></label>"
    "<label>Reference <input id='reference'></label>"
    "<button onclick=\"fetch('/api/orders', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({"
    "contract: contract.value, strike: Number(strike.value), expiry: expiry.value, side: side.value,"
    "quantity: Number(quantity.value), price: Number(price.value), reference: reference.value})})"
    ".then(r => r.ok && document.body.append('Order placed'))\">Place order</button>"
    "</body></html>"
)


PORTFOLIO_PAGE = (
    "<!doctype html><html><body><h1>Portfolio</h1>"
    "<label>Portfolio <select id='portfolio'><option>Choose…</option><option>QA-TEST Growth</option></select></label>"
    "<a href='/trade'>New order</a></body></html>"
)


def _serve_trading(app: _TradingApp) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: bytes, status: int = 200, kind: str = "application/json"):
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            url = urlparse(self.path)
            if url.path == "/trade":
                return self._send(TRADE_PAGE.encode(), kind="text/html")
            if url.path == "/portfolio":
                return self._send(PORTFOLIO_PAGE.encode(), kind="text/html")
            if url.path == "/positions":
                pos = app.position()
                page = (f"<!doctype html><html><body><h1>Positions</h1><p>Quantity: {pos['quantity']}</p>"
                        f"<p>Avg price: {pos['avg_price']:.2f}</p><p>LTP: {app.ltp:.2f}</p>"
                        f"<p>Net P&amp;L: {pos['pnl']:,.2f}</p></body></html>")
                return self._send(page.encode(), kind="text/html")
            if url.path == "/api/orders":
                ref = parse_qs(url.query).get("reference", [None])[0]
                items = [order for order in app.orders if ref is None or order["reference"] == ref]
                return self._send(json.dumps({"items": items, "totalCount": len(items)}).encode())
            if url.path == "/api/positions":
                pos = app.position()
                return self._send(json.dumps({"items": [pos] if pos["quantity"] else [], "totalQuantity": pos["quantity"]}).encode())
            return self._send(b"not found", 404, "text/plain")

        def do_POST(self):  # noqa: N802
            if self.path != "/api/orders":
                return self._send(b"{}", 404)
            order = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            order["id"] = f"ord-{len(app.orders) + 1}"
            app.orders.append(order)
            return self._send(json.dumps({"id": order["id"]}).encode(), 201)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


TRADING_FLOW = """Title: Trader buys a NIFTY call and P&L matches the rule
Input ltp = 105.5
Open /positions as Before
API /api/positions save qty_before = totalQuantity
Expect Positions
Open /trade as Place order
Writes: places one QA-TEST option order (reference {{record_name}})
Fill Contract = NIFTY
Fill Strike = 22000
Fill Expiry = 2026-12-31
Select Side = BUY
Fill Quantity = 50
Fill Price = 100
Fill Reference = {{record_name}}
Click Place order
Expect Order placed
Open /trade as Saved order
API /api/orders?reference={{record_name}} check totalCount equals 1
API /api/orders?reference={{record_name}} check items.0.contract equals NIFTY
API /api/orders?reference={{record_name}} check items.0.strike equals 22000
API /api/orders?reference={{record_name}} check items.0.expiry equals 2026-12-31
API /api/orders?reference={{record_name}} check items.0.side equals BUY
API /api/orders?reference={{record_name}} check items.0.quantity equals 50
Open /positions as Position and P&L
API /api/positions save qty_after = totalQuantity, avg_price = items.0.avg_price
Compare qty_after increased by 50 from qty_before
Capture pnl after Net P&L:
Compare pnl matches rule net_pnl
"""

PNL_RULE = {"name": "net_pnl", "formula": "(ltp - avg_price) * qty_after", "tolerance": 0.01,
            "source": "Trading spec 4.2: Net P&L = (LTP - average buy price) x open quantity"}


def _run_trading_flow(client, name: str, app: _TradingApp, flow: str = TRADING_FLOW, review_usability: bool = False) -> dict:
    server = _serve_trading(app)
    try:
        project_id = _make_project(client, name)
        qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
        assert client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={
            "base_url": f"http://127.0.0.1:{server.server_port}/", "is_allowlisted": True, "allows_test_writes": True,
        }).status_code == 200
        assert client.put(f"/projects/{project_id}/test-profile", json={"rules": [PNL_RULE]}).status_code == 200
        created = client.post(f"/projects/{project_id}/scenario-plans/parse-text", json={"text": flow})
        assert created.status_code == 201, created.text
        plan = created.json()
        assert plan["open_items"] == [] and plan["writes_data"] is True
        assert client.post(f"/projects/{project_id}/scenario-plans/{plan['id']}/approve",
                           json={"fingerprint": plan["fingerprint"], "confirm_data_changes": True}).status_code == 200
        run = client.post(f"/projects/{project_id}/scenario-plans/{plan['id']}/run",
                          json={"environment_id": qa["id"], "shared_record_name": "QA-TEST-ORD-1", "review_usability": review_usability})
        assert run.status_code == 201, run.text
        return run.json()
    finally:
        server.shutdown()
        server.server_close()


def _check(report: dict, step: str, label_start: str) -> dict:
    entry = next(item for item in report["steps"] if item["name"] == step)
    return next(check for check in entry["checks"] if check["label"].startswith(label_start))


def test_controlled_trading_app_order_position_and_pnl_pass_with_an_independent_rule(client):
    app = _TradingApp()
    report = _run_trading_flow(client, "Trading Correct", app)
    assert report["result"] == "PASS", report["log"]

    assert app.orders[0]["reference"] == "QA-TEST-ORD-1" and app.orders[0]["contract"] == "NIFTY"
    assert _check(report, "Saved order", "Data: items.0.strike equals 22000")["result"] == "PASS"
    assert _check(report, "Position and P&L", "Compare: qty_after increased by 50")["result"] == "PASS"
    pnl = _check(report, "Position and P&L", "Compare: pnl matches rule net_pnl")
    assert pnl["result"] == "PASS"
    assert pnl["expected"] == pytest.approx(275.0) and pnl["actual"] == pytest.approx(275.0)
    assert pnl["source"].startswith("Trading spec 4.2") and pnl["tolerance"] == 0.01
    assert _check(report, "Place order", "Every write targets a QA-TEST record")["result"] == "PASS"


def test_hidden_runs_and_flows_keep_evidence_and_flow_results_reach_the_dashboard(client):
    from app.main import ScenarioRunIn, ScenarioSuiteRunIn
    assert ScenarioRunIn(environment_id="x").review_usability is True
    assert ScenarioSuiteRunIn(environment_id="x", plan_ids=["a"]).review_usability is True

    report = _run_trading_flow(client, "Trading Hide", _TradingApp())
    project_id = next(item["id"] for item in client.get("/projects").json() if item["name"] == "Trading Hide")
    base = f"/projects/{project_id}/scenario-plans"
    plan = client.get(base).json()[0]
    assert plan["hidden"] is False and plan["last_run"]["run_id"] == report["run_id"] and plan["last_run"]["result"] == "PASS"
    flows = client.get(f"/dashboard/projects/{project_id}").json()["flows"]
    assert (flows["approved"], flows["passed"], flows["failed"], flows["not_run"], flows["attention"]) == (1, 1, 0, 0, [])

    assert client.post(f"{base}/runs/hide", json={"run_ids": [report["run_id"]]}).status_code == 200
    assert client.get(f"{base}/runs").json()[0]["hidden"] is True
    assert client.get(f"{base}/runs/{report['run_id']}").status_code == 200
    assert client.post(f"{base}/runs/hide", json={"run_ids": [report["run_id"]], "hidden": False}).status_code == 200
    assert client.get(f"{base}/runs").json()[0]["hidden"] is False
    assert client.post(f"{base}/runs/hide", json={"run_ids": ["../x"]}).status_code == 422

    hidden = client.post(f"{base}/{plan['id']}/hide", json={"hidden": True})
    assert hidden.status_code == 200 and hidden.json()["hidden"] is True and hidden.json()["status"] == "approved"
    assert client.get(base).json()[0]["hidden"] is True
    assert client.get(f"/dashboard/projects/{project_id}").json()["flows"]["approved"] == 0
    assert client.post(f"{base}/{plan['id']}/hide", json={"hidden": False}).json()["hidden"] is False
    assert client.get(f"/dashboard/projects/{project_id}").json()["flows"]["approved"] == 1


def test_controlled_trading_app_with_a_pnl_bug_fails_on_the_rule_not_on_screen_text(client):
    report = _run_trading_flow(client, "Trading P&L Bug", _TradingApp(pnl_bug=True))
    assert report["result"] == "FAIL", report["log"]
    pnl = _check(report, "Position and P&L", "Compare: pnl matches rule net_pnl")
    assert pnl["result"] == "FAIL"
    assert pnl["expected"] == pytest.approx(275.0) and pnl["actual"] == pytest.approx(550.0)
    assert _check(report, "Saved order", "Data: items.0.quantity equals 50")["result"] == "PASS"


def _comparable(plan: ScenarioPlan) -> dict:
    data = plan.model_dump(mode="json", exclude={"business_flow"})
    for step in data["steps"]:
        step.pop("purpose")
    for item in data["expectations"]:
        item.pop("source_ref")
        item.pop("statement")
    return data


def test_plan_text_round_trips_steps_checks_modules_and_open_questions():
    flow = TRADING_FLOW.replace("Open /trade as Place order\n", "Open /trade as Place order\nModule: Orders\n") + "Question: Which portfolio should the order use?\n"
    plan = parse_text_flow(flow)
    assert plan.steps[1].modules == ["Orders"]
    assert plan.open_items() == ["Open question: Which portfolio should the order use?"]
    again = parse_text_flow(plan_to_text(plan))
    assert _comparable(again) == _comparable(plan)
    assert again.steps[3].actions[2].pattern == plan.steps[3].actions[2].pattern
    assert "Capture pnl after Net P&L:" in plan_to_text(plan)


def test_flows_with_actions_the_text_form_cannot_express_are_not_offered_as_text():
    plan = ScenarioPlan.model_validate({**MANUAL_PLAN, "steps": [{
        "name": "Zones", "path": "/", "purpose": "Upload", "actions": [{"type": "press", "key": "Enter", "allow_invalid": True}],
    }]})
    with pytest.raises(ScenarioPlanError, match="cannot be edited as text"):
        plan_to_text(plan)


def test_draft_text_can_be_edited_until_approved_and_questions_block_approval(client):
    project_id = _make_project(client, "Scenario Text Edit")
    created = client.post(f"/projects/{project_id}/scenario-plans/parse-text", json={"text": "Open /zones\nExpect Zones"}).json()
    url = f"/projects/{project_id}/scenario-plans/{created['id']}"
    detail = client.get(url).json()
    assert detail["text"].startswith("Title: Pasted user flow") and "Expect Zones" in detail["text"]

    edited = client.put(f"{url}/text", json={"text": detail["text"] + "\nQuestion: Which zone code is expected?"})
    assert edited.status_code == 200 and edited.json()["open_items"] == ["Open question: Which zone code is expected?"]
    blocked = client.post(f"{url}/approve", json={"fingerprint": edited.json()["fingerprint"], "confirm_data_changes": False})
    assert blocked.status_code == 409

    fixed = client.put(f"{url}/text", json={"text": detail["text"]}).json()
    assert client.post(f"{url}/approve", json={"fingerprint": fixed["fingerprint"], "confirm_data_changes": False}).status_code == 200
    assert client.put(f"{url}/text", json={"text": detail["text"]}).status_code == 409
    assert client.put(f"{url}/text", json={"text": "Open /zones\nDo something odd"}).status_code == 409


def test_draft_endpoint_keeps_the_login_the_person_chose(client):
    project_id = _make_project(client, "Scenario Draft Login")
    created = client.post(f"/projects/{project_id}/scenario-plans/draft",
                          json={"description": "Open /zones\nExpect Zones", "login_role": "TRADER", "title": "Trader sees zones"})
    assert created.status_code == 201
    assert (created.json()["login_role"], created.json()["title"]) == ("TRADER", "Trader sees zones")


USABILITY_FLOW = """Title: Trader buys from the portfolio screen
Open /portfolio as Choose portfolio
Module: Portfolio
Select Portfolio = QA-TEST Growth
Expect Portfolio
Open /trade as Place order
Module: Orders
Writes: places one QA-TEST option order (reference {{record_name}})
Select Portfolio = QA-TEST Growth
Fill Contract = NIFTY
Fill Strike = 22000
Fill Expiry = 2026-12-31
Select Side = BUY
Fill Quantity = 50
Fill Price = 100
Fill Reference = {{record_name}}
Click Place order
Expect Order placed
Open /positions as Check position
Module: Positions
API /positions check totalQuantity equals 50
Expect Positions
"""


def test_usability_review_separates_observed_friction_from_suggestions_on_a_controlled_app(client):
    report = _run_trading_flow(client, "Trading Usability", _TradingApp(),
                               flow=USABILITY_FLOW.replace("API /positions", "API /api/positions"), review_usability=True)
    assert report["result"] == "PASS", report["log"]
    review = report["usability"]
    observed = [item for item in review["findings"] if item["kind"] == "observed"]
    suggestions = [item for item in review["findings"] if item["kind"] == "suggestion"]
    # The order form did not keep the portfolio chosen on the previous screen; the run recorded "Choose…" there.
    assert [item["title"] for item in observed] == ['Potential friction: "Portfolio" entered twice']
    assert observed[0]["steps"] == [1, 2] and 'held "Choose…"' in observed[0]["evidence"]
    assert [item["title"] for item in suggestions] == ["Show a direct link to the result after saving"]
    assert review["summary"]["actions"] == 10 and review["summary"]["screens"] == 3
    assert [entry["friction"] for entry in review["journey"]] == [False, True, False]
    assert all(entry["duration_ms"] > 0 for entry in review["journey"])

    plain = _run_trading_flow(client, "Trading No Review", _TradingApp())
    assert "usability" not in plain
