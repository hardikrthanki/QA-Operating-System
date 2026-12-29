from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sqlalchemy import select

from app.agents import run_automation_agent
from app.config import PROJECTS_ROOT
from app.db import SessionFactory
from app.models import AgentFinding
from test_agents import _make_project, _seed_approved_case

PAGE = (
    "<!doctype html><html><head><title>Local QA Fixture</title></head><body>"
    "<h1>Local QA Fixture</h1>"
    "<button onclick=\"document.getElementById('s').textContent='Invoice status: Approved'\">Approve invoice</button>"
    "<p id='s'>Invoice status: Pending</p></body></html>"
).encode()

PASS_SCRIPT = """import { test, expect } from '@playwright/test';

test('Finance approves invoice above 5000', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Local QA Fixture' })).toBeVisible();
  await page.getByRole('button', { name: 'Approve invoice' }).click();
  await expect(page.getByText('Invoice status: Approved')).toBeVisible();
});
"""

FAIL_SCRIPT = PASS_SCRIPT.replace("Invoice status: Approved')).toBeVisible", "Invoice status: Rejected')).toBeVisible")


class _Fixture(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server naming
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *args):
        pass


def _serve():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _draft_for(client, project_id: str, case_id: str, script: str) -> str:
    """Run the Automation Engineer (local), replace its draft with a known script, return the finding id."""
    with SessionFactory() as db:
        run_automation_agent(db, project_id, provider="local")
        finding = db.scalars(select(AgentFinding).where(AgentFinding.project_id == project_id, AgentFinding.kind == "automation")).one()
        file_name = json.loads(finding.payload_json)["file_name"]
        finding_id = finding.id
    (PROJECTS_ROOT / project_id / "automation" / "drafts" / file_name).write_text(script, encoding="utf-8")
    return finding_id


def _configure_qa(client, project_id: str, url: str) -> str:
    project = client.get(f"/projects/{project_id}").json()
    qa = next(env for env in project["environments"] if env["name"] == "QA")
    response = client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={"base_url": url, "is_allowlisted": True})
    assert response.status_code == 200, response.text
    return qa["id"]


def test_approved_script_runs_and_records_pass_with_screenshot(client):
    server = _serve()
    try:
        project_id = _make_project(client, "Automation Run Pass")
        _req_id, case_id = _seed_approved_case(project_id)
        finding_id = _draft_for(client, project_id, case_id, PASS_SCRIPT)

        blocked = client.post(f"/projects/{project_id}/test-cases/{case_id}/automation-run", json={"environment_id": _configure_qa(client, project_id, f"http://127.0.0.1:{server.server_port}/")})
        assert blocked.status_code == 422 and "No approved automation script" in blocked.json()["detail"]

        approve = client.patch(f"/projects/{project_id}/agent-findings/{finding_id}", json={"approval_status": "approved"})
        assert approve.status_code == 200, approve.text
        qa_id = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")["id"]

        run = client.post(f"/projects/{project_id}/test-cases/{case_id}/automation-run", json={"environment_id": qa_id})
        assert run.status_code == 201, run.text
        execution = run.json()
        assert execution["status"] == "PASS", execution["logs"]
        assert "Result: PASS" in execution["logs"]
        kinds = {item["kind"] for item in execution["evidence"]}
        assert {"log", "screenshot"} <= kinds
        shot = next(item for item in execution["evidence"] if item["kind"] == "screenshot")
        image = client.get(f"/projects/{project_id}/evidence/{shot['id']}/file")
        assert image.status_code == 200 and image.headers["content-type"].startswith("image/png")
        assert len(image.content) > 1000
    finally:
        server.shutdown()
        server.server_close()


def test_failing_assertion_records_fail_with_error_and_screenshot(client):
    server = _serve()
    try:
        project_id = _make_project(client, "Automation Run Fail")
        _req_id, case_id = _seed_approved_case(project_id)
        finding_id = _draft_for(client, project_id, case_id, FAIL_SCRIPT)
        assert client.patch(f"/projects/{project_id}/agent-findings/{finding_id}", json={"approval_status": "approved"}).status_code == 200
        qa_id = _configure_qa(client, project_id, f"http://127.0.0.1:{server.server_port}/")

        run = client.post(f"/projects/{project_id}/test-cases/{case_id}/automation-run", json={"environment_id": qa_id})
        assert run.status_code == 201, run.text
        execution = run.json()
        assert execution["status"] == "FAIL"
        assert "Result: FAIL" in execution["logs"]
        assert "Invoice status: Rejected" in execution["logs"]
        assert "screenshot" in {item["kind"] for item in execution["evidence"]}
    finally:
        server.shutdown()
        server.server_close()


def test_production_and_unapproved_scripts_are_blocked(client):
    project_id = _make_project(client, "Automation Run Guards")
    _req_id, case_id = _seed_approved_case(project_id)
    project = client.get(f"/projects/{project_id}").json()
    prod = next(env for env in project["environments"] if env["name"] == "Prod")
    response = client.post(f"/projects/{project_id}/test-cases/{case_id}/automation-run", json={"environment_id": prod["id"]})
    assert response.status_code == 403
    assert "Production" in response.json()["detail"]
