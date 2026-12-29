from __future__ import annotations

import json
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.agents import (
    AgentContext,
    RequirementAgent,
    TestDesignAgent,
    run_agent,
    run_requirement_agent,
    run_test_design_agent,
)
from app.db import SessionFactory
from app.models import AgentFinding, AgentRun, AuditEvent, Requirement, TestCase


def _make_project(client, name: str = "Agent Test Project") -> str:
    response = client.post("/projects", json={"name": name, "description": "Block 1B test"})
    assert response.status_code == 201
    return response.json()["id"]


class _FakeAdapter:
    def __init__(self, responses: list[object]):
        self.responses = list(responses)
        self.calls = 0

    def __call__(self, provider: str, prompt: str) -> tuple[str, dict[str, object]]:
        self.calls += 1
        item = self.responses[min(self.calls - 1, len(self.responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return str(item), {"model": "fake-qwen2.5:7b", "tokens_in": 120, "tokens_out": 85}


def test_runner_single_call_transport_retry_and_audit(client):
    project_id = _make_project(client)
    rows = [("Refunds must be approved by Finance within 5 days.", "Paragraph 1 · Refunds")]
    ctx = AgentContext(project_id=project_id, provider="ollama", unit_ref="Refunds", unit_rows=rows)

    # 1. Malformed JSON is rejected with exactly 1 call (no retry loop)
    fake_bad = _FakeAdapter(["{not valid json"])
    with SessionFactory() as db:
        res = run_agent(RequirementAgent(), db, ctx, call=fake_bad)
        assert fake_bad.calls == 1
        assert res.outcome == "rejected"
        assert res.items_inserted == 0
        assert db.get(AgentRun, res.run_id) is not None
        audit = db.scalars(select(AuditEvent).where(AuditEvent.entity_id == res.run_id)).first()
        assert audit is not None and audit.action == "agent.requirement_agent.run"

    # 2. Transport error retries once, then records failed
    fake_err = _FakeAdapter([httpx.ConnectError("offline"), httpx.ConnectError("offline")])
    with SessionFactory() as db:
        res = run_agent(RequirementAgent(), db, ctx, call=fake_err)
        assert fake_err.calls == 2
        assert res.outcome == "failed"
        assert res.items_inserted == 0


def test_requirement_agent_valid_and_rejection_gates(client):
    project_id = _make_project(client)
    text = "Finance must approve refunds above 1000 before payout."
    ref = "Paragraph 3 · Refunds"
    ctx = AgentContext(project_id=project_id, provider="ollama", unit_ref="Refunds", unit_rows=[(text, ref)])

    # Missing source_ref -> rejected
    bad_missing_ref = json.dumps({
        "actors": [],
        "business_rules": [{"rule_text": text, "actors": ["Finance"], "category": "functional", "confidence": 0.9, "quote": text}],
        "dependencies": [], "gaps_and_ambiguities": [], "clarification_questions": [],
    })
    with SessionFactory() as db:
        res = run_agent(RequirementAgent(), db, ctx, call=_FakeAdapter([bad_missing_ref]))
        assert res.outcome == "rejected"
        assert res.items_inserted == 0

    # Invented quote not in source -> rejected
    bad_quote = json.dumps({
        "actors": [],
        "business_rules": [{"rule_text": text, "actors": ["Finance"], "category": "functional", "confidence": 0.9, "source_ref": ref, "quote": "This text was never in the document"}],
        "dependencies": [], "gaps_and_ambiguities": [], "clarification_questions": [],
    })
    with SessionFactory() as db:
        res = run_agent(RequirementAgent(), db, ctx, call=_FakeAdapter([bad_quote]))
        assert res.outcome == "rejected"
        assert any(e.code == "QUOTE_NOT_IN_SOURCE" for e in res.errors)

    # Extra field attempting self-approval -> rejected by extra="forbid"
    bad_extra = json.dumps({
        "actors": [],
        "business_rules": [{"rule_text": text, "actors": ["Finance"], "category": "functional", "confidence": 0.9, "source_ref": ref, "quote": text, "approval_status": "approved"}],
        "dependencies": [], "gaps_and_ambiguities": [], "clarification_questions": [],
    })
    with SessionFactory() as db:
        res = run_agent(RequirementAgent(), db, ctx, call=_FakeAdapter([bad_extra]))
        assert res.outcome == "rejected"

    # Valid output -> inserted as pending + ai_suggested with provenance
    good = json.dumps({
        "actors": [{"name": "Finance", "source_ref": ref, "quote": text}],
        "business_rules": [{"rule_text": text, "actors": ["Finance"], "category": "permission", "confidence": 0.9, "source_ref": ref, "quote": text}],
        "dependencies": [],
        "gaps_and_ambiguities": [],
        "clarification_questions": [{"question": "What happens if Finance rejects a refund?", "why_it_matters": "Needed for negative test cases.", "source_ref": ref, "quote": text}],
    })
    with SessionFactory() as db:
        res = run_agent(RequirementAgent(), db, ctx, call=_FakeAdapter([good]))
        assert res.outcome == "inserted"
        assert res.items_inserted == 3
        assert res.tokens_in == 120 and res.tokens_out == 85
        req = db.scalars(select(Requirement).where(Requirement.project_id == project_id)).first()
        assert req is not None
        assert req.approval_status == "pending"
        assert req.provenance == "ai_suggested"
        assert req.prompt_version == "requirement_agent_v1"
        assert req.model_version == "fake-qwen2.5:7b"
        assert req.provider == "ollama"

    # Duplicate run -> existing items are skipped, nothing new is saved, no rejection
    with SessionFactory() as db:
        res_dup = run_agent(RequirementAgent(), db, ctx, call=_FakeAdapter([good]))
        assert res_dup.outcome == "inserted"
        assert res_dup.items_inserted == 0
        assert res_dup.errors == []


def test_test_design_agent_valid_and_rejection_gates(client):
    project_id = _make_project(client)
    rule_id = str(uuid4())
    ref = "Paragraph 5 · Refunds"
    with SessionFactory() as db:
        db.add(Requirement(
            id=rule_id, project_id=project_id, page_ref=ref,
            rule_text="Finance must approve refunds above 1000 before payout.",
            actors_json=json.dumps(["Finance"]), category="permission",
            provenance="confirmed", approval_status="approved",
        ))
        db.commit()

    ctx = AgentContext(project_id=project_id, provider="ollama", unit_ref="batch-1", rule_ids=[rule_id])

    # Missing source_ref -> rejected
    bad_missing = json.dumps({"test_cases": [{
        "rule_id": rule_id, "title": "Approve valid refund", "type": "positive",
        "priority": "P1", "classification": "MANUAL", "role": None,
        "steps": ["Open refund request", "Submit valid amount", "Check status"], "expected_result": "Refund is approved.",
    }]})
    with SessionFactory() as db:
        res = run_agent(TestDesignAgent(), db, ctx, call=_FakeAdapter([bad_missing]))
        assert res.outcome == "rejected"

    # Hardcoded URL -> rejected
    bad_url = json.dumps({"test_cases": [{
        "rule_id": rule_id, "source_ref": ref, "title": "Approve valid refund", "type": "positive",
        "priority": "P1", "classification": "MANUAL", "role": None,
        "steps": ["Open https://prod.example.com", "Submit valid amount", "Check status"], "expected_result": "Refund is approved.",
    }]})
    with SessionFactory() as db:
        res = run_agent(TestDesignAgent(), db, ctx, call=_FakeAdapter([bad_url]))
        assert res.outcome == "rejected"
        assert any(e.code == "HARDCODED_URL" for e in res.errors)

    # Role not in rule actors -> rejected
    bad_role = json.dumps({"test_cases": [{
        "rule_id": rule_id, "source_ref": ref, "title": "Check unauthorized role", "type": "role_based",
        "priority": "P1", "classification": "MANUAL", "role": "Intern",
        "steps": ["Login as Intern", "Open refund", "Try to approve"], "expected_result": "Action is blocked.",
    }]})
    with SessionFactory() as db:
        res = run_agent(TestDesignAgent(), db, ctx, call=_FakeAdapter([bad_role]))
        assert res.outcome == "rejected"
        assert any(e.code == "ROLE_NOT_IN_RULE" for e in res.errors)

    # Local zero-cost deterministic run -> inserts pending cases (positive, negative, boundary, role_based)
    with SessionFactory() as db:
        runs = run_test_design_agent(db, project_id, provider="local", rule_ids=[rule_id])
        assert len(runs) == 1 and runs[0].outcome == "inserted"
        assert runs[0].items_inserted == 4
        cases = db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.requirement_id == rule_id)).all()
        assert len(cases) == 4
        assert all(c.approval_status == "pending" for c in cases)
        assert all(c.source_ref == ref and c.prompt_version == "test_design_agent_v1" for c in cases)

    # Second run -> existing cases are skipped, none are added twice
    with SessionFactory() as db:
        runs_dup = run_test_design_agent(db, project_id, provider="local", rule_ids=[rule_id])
        assert runs_dup[0].outcome == "inserted"
        assert runs_dup[0].items_inserted == 0
        assert runs_dup[0].errors == []
        assert len(db.scalars(select(TestCase).where(TestCase.requirement_id == rule_id)).all()) == 4


def test_agent_endpoints_and_finding_approval(client):
    project_id = _make_project(client)
    upload = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("rules.md", b"# Billing\n\nFinance must approve invoices above 5000. Duration to be finalized.\n", "text/markdown")},
    )
    assert upload.status_code == 201
    source_id = upload.json()["id"]

    # Run Requirement Agent via API (zero-cost local provider)
    resp = client.post(f"/projects/{project_id}/agents/requirement/run", json={"source_id": source_id, "provider": "local"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["agent_name"] == "requirement_agent"
    assert body["units_run"] >= 1

    # List runs & findings
    runs = client.get(f"/projects/{project_id}/agent-runs")
    assert runs.status_code == 200 and len(runs.json()) >= 1
    findings = client.get(f"/projects/{project_id}/agent-findings")
    assert findings.status_code == 200
    if findings.json():
        fid = findings.json()[0]["id"]
        dec = client.patch(f"/projects/{project_id}/agent-findings/{fid}", json={"approval_status": "approved"})
        assert dec.status_code == 200 and dec.json()["approval_status"] == "approved"

    # Run Quality Review Agent and Release Readiness Agent (zero-cost local)
    q_resp = client.post(f"/projects/{project_id}/agents/quality/run", json={"provider": "local"})
    assert q_resp.status_code == 200 and q_resp.json()["outcome"] == "inserted"
    r_resp = client.post(f"/projects/{project_id}/agents/release/run", json={"provider": "local"})
    assert r_resp.status_code == 200 and r_resp.json()["outcome"] == "inserted"

    # Quality rerun no longer fails on findings that already exist
    q_again = client.post(f"/projects/{project_id}/agents/quality/run", json={"provider": "local"})
    assert q_again.status_code == 200 and q_again.json()["outcome"] == "inserted"
    assert q_again.json()["items_inserted"] == 0


def _seed_approved_case(project_id: str, ref: str = "Paragraph 7 · Billing") -> tuple[str, str]:
    req_id, case_id = str(uuid4()), str(uuid4())
    with SessionFactory() as db:
        db.add(Requirement(
            id=req_id, project_id=project_id, page_ref=ref,
            rule_text="Finance must approve invoices above 5000 before payment.",
            actors_json=json.dumps(["Finance"]), category="permission",
            provenance="confirmed", approval_status="approved",
        ))
        db.flush()
        db.add(TestCase(
            id=case_id, project_id=project_id, requirement_id=req_id,
            title="Finance approves invoice above 5000", scenario_type="positive",
            steps_json=json.dumps(["Log in as Finance", "Open invoice of 6000", "Click Approve"]),
            expected_result="Invoice status changes to Approved.", approval_status="approved",
            dedupe_hash=uuid4().hex, source_ref=ref, details_json=json.dumps({"priority": "P2"}),
        ))
        db.commit()
    return req_id, case_id


def test_automation_agent_drafts_and_gates(client):
    from app.agents import AutomationAgent, run_automation_agent

    project_id = _make_project(client)
    _req_id, case_id = _seed_approved_case(project_id)
    ref = "Paragraph 7 · Billing"
    ctx = AgentContext(project_id=project_id, provider="ollama", unit_ref="automation", rule_ids=[case_id])
    base_script = "import { test, expect } from '@playwright/test';\ntest('x', async ({ page }) => {\n  await page.goto('/');\n"

    bad_url = json.dumps({"scripts": [{"test_case_id": case_id, "source_ref": ref, "file_name": "finance-approves.spec.ts",
                                       "script": base_script + "  await page.goto('https://prod.example.com');\n  await expect(page).toHaveTitle(/x/);\n});"}]})
    bad_wait = json.dumps({"scripts": [{"test_case_id": case_id, "source_ref": ref, "file_name": "finance-approves.spec.ts",
                                        "script": base_script + "  await page.waitForTimeout(5000);\n  await expect(page).toHaveTitle(/x/);\n});"}]})
    no_assert = json.dumps({"scripts": [{"test_case_id": case_id, "source_ref": ref, "file_name": "finance-approves.spec.ts",
                                         "script": base_script + "  await page.getByRole('button', { name: 'Approve' }).click();\n});"}]})
    only_opens = json.dumps({"scripts": [{"test_case_id": case_id, "source_ref": ref, "file_name": "finance-approves.spec.ts",
                                          "script": base_script + "  await expect(page).toHaveTitle(/Billing/);\n});"}]})
    with SessionFactory() as db:
        for payload, code in ((bad_url, "HARDCODED_URL"), (bad_wait, "ARTIFICIAL_WAIT"), (no_assert, "NO_ASSERTION"), (only_opens, "GENERIC_SCRIPT")):
            res = run_agent(AutomationAgent(), db, ctx, call=_FakeAdapter([payload]))
            assert res.outcome == "rejected"
            assert any(e.code == code for e in res.errors)

    with SessionFactory() as db:
        runs = run_automation_agent(db, project_id, provider="local")
        assert len(runs) == 1 and runs[0].outcome == "inserted" and runs[0].items_inserted == 1
        finding = db.scalars(select(AgentFinding).where(AgentFinding.project_id == project_id, AgentFinding.kind == "automation")).one()
        assert finding.approval_status == "pending" and finding.provenance == "ai_suggested"
        assert db.get(TestCase, case_id).status != "Automated"
        assert "Logs in as Finance" in finding.detail
        file_name = json.loads(finding.payload_json)["file_name"]
    script = client.get(f"/projects/{project_id}/automation/drafts/{file_name}")
    assert script.status_code == 200
    assert 'loginAs(page, "Finance")' in script.text and 'clickAction(page, "Approve")' in script.text
    assert client.get(f"/projects/{project_id}/automation/drafts/pios-helpers.ts").status_code == 200
    assert client.get(f"/projects/{project_id}/automation/drafts/..%2Fsecret.spec.ts").status_code in {400, 404}
    with SessionFactory() as db:
        assert run_automation_agent(db, project_id, provider="local") == []


def test_defect_agent_and_reviewer(client):
    from app.agents import DefectAgent, run_defect_agent, run_review_agent
    from app.models import Environment, Execution

    project_id = _make_project(client)
    req_id, case_id = _seed_approved_case(project_id)
    execution_id = str(uuid4())
    log = "Clicked Approve. Error 500: invoice service unavailable."
    with SessionFactory() as db:
        env = db.scalars(select(Environment).where(Environment.project_id == project_id)).first()
        if env is None:
            env = Environment(id=str(uuid4()), project_id=project_id, name="QA")
            db.add(env)
            db.flush()
        db.add(Execution(id=execution_id, project_id=project_id, test_case_id=case_id, environment_id=env.id,
                         status="FAIL", logs=log, db_check_result="manual_execution"))
        db.commit()

    ctx = AgentContext(project_id=project_id, provider="ollama", unit_ref="defects")
    invented = json.dumps({"defects": [{
        "execution_id": execution_id, "test_case_id": case_id, "title": "Invoice approval fails",
        "steps_to_reproduce": ["Open invoice"], "expected_result": "Invoice approved.", "actual_result": "It crashed.",
        "severity": "major", "environment": "QA", "source_ref": "Paragraph 7 · Billing", "quote": "The whole server exploded badly",
    }]})
    with SessionFactory() as db:
        res = run_agent(DefectAgent(), db, ctx, call=_FakeAdapter([invented]))
        assert res.outcome == "rejected" and any(e.code == "QUOTE_NOT_IN_LOG" for e in res.errors)

    with SessionFactory() as db:
        runs = run_defect_agent(db, project_id, provider="local")
        assert len(runs) == 1 and runs[0].items_inserted == 1
        defect = db.scalars(select(AgentFinding).where(AgentFinding.project_id == project_id, AgentFinding.kind == "defect")).one()
        assert defect.approval_status == "pending" and "Error 500" in defect.quote
    with SessionFactory() as db:
        assert run_defect_agent(db, project_id, provider="local") == []

    with SessionFactory() as db:
        req = db.get(Requirement, req_id)
        req.approval_status = "rejected"
        db.commit()
    with SessionFactory() as db:
        review = run_review_agent(db, project_id, provider="local")
        assert review.outcome == "inserted"
        titles = [f.title for f in db.scalars(select(AgentFinding).where(AgentFinding.project_id == project_id, AgentFinding.kind == "review")).all()]
        assert any("rejected or missing requirement" in t for t in titles)
        assert any(t.startswith("Review verdict: NEEDS_WORK") for t in titles)
    with SessionFactory() as db:
        again = run_review_agent(db, project_id, provider="local")
        assert again.outcome == "inserted" and again.items_inserted == 1

    registry = client.get("/agents")
    assert registry.status_code == 200 and len(registry.json()) == 23
    assert sum(1 for a in registry.json() if a["status"] == "ready") == 9
    assert sum(1 for a in registry.json() if a["status"] == "planned") == 14
    pipeline = client.post(f"/projects/{project_id}/agents/pipeline/run", json={"provider": "local"})
    assert pipeline.status_code == 200 and len(pipeline.json()["steps"]) == 6
