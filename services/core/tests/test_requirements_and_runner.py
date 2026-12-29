from __future__ import annotations

import threading
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.main import app


class LocalPage(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<!doctype html><html><head><title>Local QA Fixture</title></head><body><h1>Local test target</h1></body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        return


def test_ai_suggestions_require_human_approval_and_cases_are_deduplicated(client, created_project):
    project = created_project
    response = client.post(f"/projects/{project['id']}/ai/invoke", json={
        "operation": "rule_extraction", "provider": "manual", "project_id": project["id"],
        "input_text": "A registered customer can update a saved shipping address.",
    })
    assert response.status_code == 200, response.text
    assert response.json()["template_version"]
    rules = response.json()["result"]["rules"]
    assert rules and rules[0]["confidence"] == 0.35
    assert response.json()["approval_status"] == "pending"
    requirement = client.get(f"/projects/{project['id']}/requirements").json()[0]
    assert requirement["approval_status"] == "pending"
    assert requirement["provenance"] == "ai_suggested"
    rejected = client.post(f"/projects/{project['id']}/requirements/{requirement['id']}/test-cases")
    assert rejected.status_code == 409

    approved = client.patch(f"/projects/{project['id']}/requirements/{requirement['id']}", json={"approval_status": "approved"})
    assert approved.status_code == 200
    assert approved.json()["provenance"] == "confirmed"
    generated = client.post(f"/projects/{project['id']}/requirements/{requirement['id']}/test-cases")
    assert generated.status_code == 200, generated.text
    created_types = {case["scenario_type"] for case in generated.json()["test_cases"]}
    assert generated.json()["created"] >= 2
    assert "positive" in created_types
    assert "responsive" not in created_types
    assert "accessibility" not in created_types
    again = client.post(f"/projects/{project['id']}/requirements/{requirement['id']}/test-cases")
    assert again.status_code == 200
    assert again.json()["created"] == 0
    assert again.json()["duplicates_skipped"] == generated.json()["created"]


def test_prod_is_blocked_and_safe_playwright_run_creates_linked_evidence(client, created_project):
    project = created_project
    prod = next(env for env in project["environments"] if env["name"] == "Prod")
    assert client.patch(f"/projects/{project['id']}/environments/{prod['id']}", json={"is_allowlisted": True}).status_code == 422
    smoke = next(item for item in client.get(f"/projects/{project['id']}/test-cases").json() if item["eligibility"] == "AUTO")
    assert client.patch(f"/projects/{project['id']}/test-cases/{smoke['id']}", json={"approval_status": "approved"}).status_code == 200
    blocked_run = client.post(f"/projects/{project['id']}/test-cases/{smoke['id']}/run", json={"environment_id": prod["id"]})
    assert blocked_run.status_code == 403
    assert "Production" in blocked_run.json()["detail"]

    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalPage)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        qa = next(env for env in project["environments"] if env["name"] == "QA")
        runtime_root = Path(client.get("/health").json()["runtime_root"])
        database_path = runtime_root / "pios.db"
        configured = client.patch(f"/projects/{project['id']}/environments/{qa['id']}", json={"base_url": url, "is_allowlisted": True, "sqlite_db_path": str(database_path)})
        assert configured.status_code == 200, configured.text

        run = client.post(f"/projects/{project['id']}/test-cases/{smoke['id']}/run", json={"environment_id": qa["id"]})
        assert run.status_code == 201, run.text
        execution = run.json()
        assert execution["status"] == "PASS", execution["logs"]
        assert "Local QA Fixture" in execution["logs"]
        db_result = json.loads(execution["db_check_result"])
        assert db_result["mode"] == "read-only"
        assert "projects" in db_result["tables"]
        kinds = {item["kind"] for item in execution["evidence"]}
        assert {"log", "screenshot", "database_check"} <= kinds
        screenshot = next(item for item in execution["evidence"] if item["kind"] == "screenshot")
        evidence_response = client.get(f"/projects/{project['id']}/evidence/{screenshot['id']}/file")
        assert evidence_response.status_code == 200
        assert evidence_response.headers["content-type"].startswith("image/png")
        assert len(evidence_response.content) > 1000
        assert client.get(f"/projects/{project['id']}/executions").json()[0]["id"] == execution["id"]
        with sqlite3.connect(database_path) as database:
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                database.execute("UPDATE evidence_items SET kind='tampered' WHERE id=?", (screenshot["id"],))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_manual_cases_cannot_be_executed(client, created_project):
    project = created_project
    response = client.post(f"/projects/{project['id']}/ai/invoke", json={
        "operation": "rule_extraction", "provider": "manual", "project_id": project["id"],
        "input_text": "An account owner can update the contact email address.",
    })
    requirement = client.get(f"/projects/{project['id']}/requirements").json()[0]
    client.patch(f"/projects/{project['id']}/requirements/{requirement['id']}", json={"approval_status": "approved"})
    client.post(f"/projects/{project['id']}/requirements/{requirement['id']}/test-cases")
    cases = client.get(f"/projects/{project['id']}/test-cases").json()
    manual = next(item for item in cases if item["eligibility"] == "MANUAL")
    client.patch(f"/projects/{project['id']}/test-cases/{manual['id']}", json={"approval_status": "approved"})
    qa = next(env for env in project["environments"] if env["name"] == "QA")
    client.patch(f"/projects/{project['id']}/environments/{qa['id']}", json={"base_url": "http://127.0.0.1:9999", "is_allowlisted": True})
    run = client.post(f"/projects/{project['id']}/test-cases/{manual['id']}/run", json={"environment_id": qa["id"]})
    assert run.status_code == 422
    assert "manual execution" in run.json()["detail"]
