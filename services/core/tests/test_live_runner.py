from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import pytest

from app.live_runner import LivePlan, LivePlanError, parse_plan, run_live_plan, same_site
from app.project_profile import TestProfile
from test_agents import _make_project, _seed_approved_case

HOME = (
    "<!doctype html><html><head><title>Live Fixture</title></head><body>"
    "<h1>Live Fixture</h1><p>Zones</p>"
    "<button onclick=\"document.getElementById('dlg').hidden=false\">Sign in with a demo account</button>"
    "<div id='dlg' hidden><button onclick=\"location.href='/home'\">System Admin 9999000003</button></div>"
    "<script>fetch('/save', {method: 'POST', body: 'x'}).catch(() => {});</script>"
    "</body></html>"
).encode()
DASHBOARD = b"<!doctype html><html><head><title>Dashboard</title></head><body><h1>Dashboard</h1></body></html>"
BROKEN = b"<!doctype html><html><head><title>Broken</title></head><body><h1>Something went wrong.</h1></body></html>"
API_ERROR = (
    "<!doctype html><html><head><title>API</title></head><body><p>Zones</p>"
    "<script>fetch('/api/fail').catch(() => {});</script></body></html>"
).encode()

POSTS: list[str] = []


def _posting_page(title: str, url: str, body: str = "QA-TEST x") -> bytes:
    return (
        f"<!doctype html><html><head><title>{title}</title></head><body><h1>{title}</h1>"
        f"<script>fetch('{url}', {{method: 'POST', body: '{body}'}}).catch(() => {{}});</script></body></html>"
    ).encode()


EXTRA_PAGES: dict[str, bytes] = {
    "/w1": _posting_page("Write one", "/w1-save"),
    "/w2": _posting_page("Read only", "/w2-save"),
    "/w3": _posting_page("Write three", "/w3-save"),
    "/refuse": _posting_page("Refused", "/refuse-save"),
    "/toast": b"<!doctype html><html><body><h1>Branches</h1><p>Create failed - Unauthorized access</p></body></html>",
}
REFUSED_POSTS = {"/refuse-save"}
ITEMS: list[dict] = []
FIXTURE_TOKEN = "Bearer fixture-token"


def _items_page() -> bytes:
    # Like the real app: the page itself calls the API with its token, and "Add item" posts a new record.
    return (
        "<!doctype html><html><head><title>Items</title></head><body>"
        f"<h1>Items</h1><p>{len(ITEMS)} items</p>"
        f"<script>fetch('/api/items', {{headers: {{Authorization: '{FIXTURE_TOKEN}'}}}}).catch(() => {{}});</script>"
        "<button onclick=\"fetch('/api/items', {method: 'POST', headers: {Authorization: '" + FIXTURE_TOKEN + "'},"
        " body: 'QA-TEST Item'}).then(() => document.body.append('Added'))\">Add item</button>"
        "</body></html>"
    ).encode()


class _Fixture(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server naming
        if self.path == "/":
            body, status = HOME, 200
        elif self.path == "/broken":
            body, status = BROKEN, 200
        elif self.path == "/api-error":
            body, status = API_ERROR, 200
        elif self.path == "/api/fail":
            body, status = b"{}", 500
        elif self.path == "/home":
            body, status = DASHBOARD, 200
        elif self.path in EXTRA_PAGES:
            body, status = EXTRA_PAGES[self.path], 200
        elif self.path == "/items":
            body, status = _items_page(), 200
        elif self.path.startswith("/api/items"):
            if self.headers.get("Authorization") != FIXTURE_TOKEN:
                body, status = b'{"title": "Unauthorized"}', 401
            else:
                query = self.path.partition("search=")[2]
                matches = [item for item in ITEMS if query.replace("+", " ") in item["name"]] if query else ITEMS
                body, status = json.dumps({"items": matches, "totalCount": len(matches)}).encode(), 200
        else:
            body, status = b"not found", 404
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        POSTS.append(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        payload = self.rfile.read(length).decode()
        if self.path == "/api/items":
            item = {"id": f"item-{len(ITEMS) + 1}", "name": payload, "stateId": "st-1", "districtId": None}
            ITEMS.append(item)
            body = json.dumps({"id": item["id"]}).encode()
            self.send_response(201)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(409 if self.path in REFUSED_POSTS else 200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_PUT(self):  # noqa: N802
        POSTS.append(f"PUT {self.path}")
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def _serve() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Fixture)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _url(server: ThreadingHTTPServer) -> str:
    return f"http://127.0.0.1:{server.server_port}"


def _plan(*steps: dict) -> LivePlan:
    return parse_plan({"steps": list(steps)})


def test_plan_rejects_off_site_paths_and_bad_sizes():
    for bad_path in ["zones", "//evil.example/x", "https://evil.example/", "/a\\b"]:
        with pytest.raises(LivePlanError):
            parse_plan({"steps": [{"name": "x", "path": bad_path}]})
    with pytest.raises(LivePlanError):
        parse_plan({"steps": []})
    with pytest.raises(LivePlanError):
        parse_plan({"steps": [{"name": "x", "path": "/"}] * 21})
    with pytest.raises(LivePlanError):
        parse_plan({"login_role": "ADMIN;drop", "steps": [{"name": "x", "path": "/"}]})

    plan = parse_plan({"steps": [{"name": " Home ", "path": "/", "expect_text": [" Zones ", "  "]}]})
    assert plan.steps[0].expect_text == ["Zones"]


def test_passing_screen_records_pass_and_screenshot(tmp_path):
    server = _serve()
    try:
        # The home page sends POST /save on load; a person marked it "Not needed", so it stays blocked without a flag.
        outcome = run_live_plan(
            tmp_path / "run", _url(server), "QA", _plan({"name": "Home", "path": "/", "expect_text": ["Zones"]}), {},
            TestProfile(ignored_requests=["/save"]),
        )
    finally:
        server.shutdown()
        server.server_close()
    assert outcome.status == "PASS", outcome.logs
    assert "[PASS] Shows \"Zones\"" in outcome.logs
    assert "Result: PASS" in outcome.logs
    assert len(outcome.screenshots) == 1
    assert outcome.screenshots[0][1].stat().st_size > 1000


def test_failures_are_reported_per_check_and_reads_stay_read_only(tmp_path):
    POSTS.clear()
    server = _serve()
    try:
        outcome = run_live_plan(
            tmp_path / "run", _url(server), "QA",
            _plan(
                {"name": "Home", "path": "/", "expect_text": ["Zones"]},
                {"name": "Broken page", "path": "/broken", "expect_text": ["Broken"]},
                {"name": "Missing text", "path": "/", "expect_text": ["Not on this page"]},
                {"name": "API error", "path": "/api-error", "expect_text": ["Zones"]},
            ),
            {},
        )
    finally:
        server.shutdown()
        server.server_close()

    assert outcome.status == "FAIL"
    # Nobody has said whether the blocked POST /save only loads data, so the home screen is not reported as passed.
    assert "Screen 1: Home (/) — NEEDS EXPECTATION" in outcome.logs
    assert "[NEEDS EXPECTATION] Blocked requests: this screen may not have shown its data" in outcome.logs
    assert "[FAIL] Does not show \"Something went wrong\"" in outcome.logs
    assert "Screen 2: Broken page (/broken) — FAIL" in outcome.logs
    assert "[FAIL] Shows \"Not on this page\" — not found on screen" in outcome.logs
    assert "[FAIL] No server errors (5xx) during this screen — 500 /api/fail" in outcome.logs
    assert len(outcome.screenshots) == 4
    assert outcome.failing_screenshot is not None and outcome.failing_screenshot.is_file()
    # The home page tries to POST. The runner must block it, so the fixture never receives it.
    assert POSTS == []
    assert re.search(r"Write requests blocked: [1-9]", outcome.logs), outcome.logs
    assert "Blocked write endpoints: POST /save" in outcome.logs


def test_demo_account_sign_in_then_screens_are_checked(tmp_path):
    server = _serve()
    try:
        plan = parse_plan({"demo_account": "9999000003", "steps": [{"name": "Dashboard", "path": "/home", "expect_text": ["Dashboard"]}]})
        unlabelled = run_live_plan(tmp_path / "run0", _url(server), "QA", plan, {})
        outcome = run_live_plan(tmp_path / "run", _url(server), "QA", plan, {}, TestProfile(demo_sign_in_button="Sign in with a demo account"))
    finally:
        server.shutdown()
        server.server_close()
    assert unlabelled.status == "BLOCKED" and "label of the demo sign-in button" in unlabelled.logs
    assert outcome.status == "PASS", outcome.logs
    assert "Signed in with demo account 9999000003" in outcome.logs
    assert "Screen 1: Dashboard (/home) — PASS" in outcome.logs


def test_plan_cannot_combine_credential_and_demo_sign_in():
    with pytest.raises(LivePlanError):
        parse_plan({"login_role": "ADMIN", "demo_account": "9999000003", "steps": [{"name": "x", "path": "/"}]})


def test_missing_role_credentials_block_without_running_a_browser(tmp_path):
    plan = parse_plan({"login_role": "ADMIN", "steps": [{"name": "Home", "path": "/"}]})
    outcome = run_live_plan(tmp_path / "run", "http://127.0.0.1:9", "QA", plan, {})
    assert outcome.status == "BLOCKED"
    assert "No saved credential for role ADMIN" in outcome.logs
    assert outcome.screenshots == []


def test_live_run_endpoint_records_execution_with_evidence(client):
    server = _serve()
    try:
        project_id = _make_project(client, "Live Run Endpoint")
        _req_id, case_id = _seed_approved_case(project_id)
        qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
        assert client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={"base_url": _url(server) + "/", "is_allowlisted": True}).status_code == 200

        no_plan = client.post(f"/projects/{project_id}/live-run", json={"environment_id": qa["id"], "test_case_ids": [case_id]})
        assert no_plan.status_code == 422 and "no live plan" in no_plan.json()["detail"]

        bad = client.patch(f"/projects/{project_id}/test-cases/{case_id}", json={"live_plan": {"steps": [{"name": "x", "path": "https://evil.example/"}]}})
        assert bad.status_code == 422 and "Live plan" in bad.json()["detail"]

        plan = {"steps": [
            {"name": "Home", "path": "/", "expect_text": ["Zones"]},
            {"name": "Missing text", "path": "/", "expect_text": ["Not on this page"]},
        ]}
        saved = client.patch(f"/projects/{project_id}/test-cases/{case_id}", json={"live_plan": plan, "approval_status": "approved"})
        assert saved.status_code == 200, saved.text
        assert saved.json()["details"]["live"]["steps"][1]["name"] == "Missing text"

        run = client.post(f"/projects/{project_id}/live-run", json={"environment_id": qa["id"], "test_case_ids": [case_id]})
        assert run.status_code == 201, run.text
        execution = run.json()[0]
        assert execution["status"] == "FAIL"
        assert "Screen 2: Missing text (/) — FAIL" in execution["logs"]
        kinds = [item["kind"] for item in execution["evidence"]]
        assert kinds.count("screenshot") == 2 and "log" in kinds
        assert execution["screenshot_path"] and execution["screenshot_path"].endswith(".png")

        shot = next(item for item in execution["evidence"] if item["kind"] == "screenshot")
        image = client.get(f"/projects/{project_id}/evidence/{shot['id']}/file")
        assert image.status_code == 200 and image.headers["content-type"].startswith("image/png")
    finally:
        server.shutdown()
        server.server_close()


def test_live_run_guards_production_unapproved_and_unknown_cases(client):
    project_id = _make_project(client, "Live Run Guards")
    _req_id, case_id = _seed_approved_case(project_id)
    project = client.get(f"/projects/{project_id}").json()
    prod = next(env for env in project["environments"] if env["name"] == "Prod")
    response = client.post(f"/projects/{project_id}/live-run", json={"environment_id": prod["id"], "test_case_ids": [case_id]})
    assert response.status_code == 403 and "Production" in response.json()["detail"]

    qa = next(env for env in project["environments"] if env["name"] == "QA")
    assert client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={"base_url": "http://127.0.0.1:9/", "is_allowlisted": True}).status_code == 200
    unknown = client.post(f"/projects/{project_id}/live-run", json={"environment_id": qa["id"], "test_case_ids": [str(uuid4())]})
    assert unknown.status_code == 404

    assert client.patch(f"/projects/{project_id}/test-cases/{case_id}", json={"approval_status": "pending"}).status_code == 200
    unapproved = client.post(f"/projects/{project_id}/live-run", json={"environment_id": qa["id"], "test_case_ids": [case_id]})
    assert unapproved.status_code == 403 and "Approve" in unapproved.json()["detail"]


def test_live_qa_agent_is_registered_drafts_prefix_plan_and_attaches_on_approval(client):
    registry = client.get("/agents").json()
    assert any(item["key"] == "live-qa" and item["status"] == "ready" for item in registry)

    project_id = _make_project(client, "Live QA Agent Test")
    _req_id, case_id = _seed_approved_case(project_id)

    run = client.post(f"/projects/{project_id}/agents/live-qa/run", json={"provider": "local"})
    assert run.status_code == 200, run.text
    assert run.json()["items_inserted"] == 1

    findings = client.get(f"/projects/{project_id}/agent-findings?kind=live_qa").json()
    assert len(findings) == 1
    assert findings[0]["title"].startswith("[QA-TEST]")
    assert findings[0]["approval_status"] == "pending"

    approved = client.patch(f"/projects/{project_id}/agent-findings/{findings[0]['id']}", json={"approval_status": "approved"})
    assert approved.status_code == 200, approved.text

    cases = client.get(f"/projects/{project_id}/test-cases").json()
    target = next(c for c in cases if c["id"] == case_id)
    assert target["details"]["live"]["record_prefix"] == "QA-TEST"
    assert target["details"]["live"]["mode"] == "read_only"


def test_write_steps_and_destructive_guards():
    with pytest.raises(LivePlanError, match="switch mode to 'full'"):
        parse_plan({"mode": "read_only", "steps": [{"name": "Create dept", "path": "/", "writes_data": True}]})

    with pytest.raises(LivePlanError, match="Refused destructive click"):
        parse_plan({
            "mode": "full",
            "steps": [{"name": "Bad delete", "path": "/", "writes_data": True, "actions": [{"type": "click", "target": "Delete Gujarat"}]}],
        })

    allowed = parse_plan({
        "mode": "full",
        "record_prefix": "QA-TEST",
        "steps": [{
            "name": "Safe cleanup",
            "path": "/",
            "test_type": "Data Validation",
            "writes_data": True,
            "actions": [
                {"type": "fill", "label": "Name", "value": "QA-TEST Dept"},
                {"type": "click", "target": "Deactivate QA-TEST Dept"},
            ],
        }],
    })
    assert allowed.steps[0].test_type == "Data Validation"
    assert len(allowed.steps[0].actions) == 2

    confirm = parse_plan({
        "mode": "full",
        "steps": [{"name": "Delete QA record", "path": "/", "writes_data": True, "actions": [
            {"type": "click", "target": "Delete QA-TEST Bad Coords"},
            {"type": "click", "target": "Delete branch"},
        ]}],
    })
    assert len(confirm.steps[0].actions) == 2
    for actions in (
        [{"type": "click", "target": "Delete branch"}],
        [{"type": "click", "target": "Delete QA-TEST X"}, {"type": "click", "target": "Delete branch"}, {"type": "click", "target": "Delete Gujarat"}],
        [{"type": "click", "target": "Delete QA-TEST X"}, {"type": "click", "target": "Cancel"}, {"type": "click", "target": "Delete Gujarat"}],
    ):
        with pytest.raises(LivePlanError, match="Refused destructive click"):
            parse_plan({"mode": "full", "steps": [{"name": "Unsafe", "path": "/", "writes_data": True, "actions": actions}]})


def test_full_mode_write_window_is_per_step_and_same_origin_only(tmp_path):
    POSTS.clear()
    server = _serve()
    EXTRA_PAGES["/off"] = _posting_page("Off site", f"http://localhost:{server.server_port}/off-save")
    try:
        plan = parse_plan({"mode": "full", "steps": [
            {"name": "Write one", "path": "/w1", "writes_data": True, "expect_text": ["Write one"]},
            {"name": "Read only", "path": "/w2", "expect_text": ["Read only"]},
            {"name": "Write three", "path": "/w3", "writes_data": True, "expect_text": ["Write three"]},
            {"name": "Off site", "path": "/off", "writes_data": True, "expect_text": ["Off site"]},
        ]})
        outcome = run_live_plan(tmp_path / "run", _url(server), "QA", plan, {})
    finally:
        EXTRA_PAGES.pop("/off", None)
        server.shutdown()
        server.server_close()

    # A step without writes_data never inherits the previous step's write window, and other origins are never written to.
    assert "/w1-save" in POSTS and "/w3-save" in POSTS, outcome.logs
    assert "/w2-save" not in POSTS and "/off-save" not in POSTS, outcome.logs
    assert "POST /w2-save" in outcome.logs
    assert f"POST http://localhost:{server.server_port} /off-save" in outcome.logs


def test_reads_to_other_sites_are_blocked_and_reported(tmp_path):
    server = _serve()
    # Same page, read-only: a GET to another origin (localhost vs 127.0.0.1) must never leave the browser.
    EXTRA_PAGES["/offread"] = (
        "<!doctype html><html><head><title>Off read</title></head><body><h1>Off read</h1>"
        f"<img src='http://localhost:{server.server_port}/w1-asset'></body></html>"
    ).encode()
    try:
        plan = parse_plan({"steps": [{"name": "Off read", "path": "/offread", "expect_text": ["Off read"]}]})
        outcome = run_live_plan(tmp_path / "run", _url(server), "QA", plan, {})
    finally:
        EXTRA_PAGES.pop("/offread", None)
        server.shutdown()
        server.server_close()

    assert "Requests to other sites blocked: 1" in outcome.logs, outcome.logs
    assert f"GET http://localhost:{server.server_port} /w1-asset" in outcome.logs
    assert "Screen 1: Off read" in outcome.logs


def test_write_step_only_lets_through_writes_that_target_a_test_record(tmp_path):
    POSTS.clear()
    ITEMS.clear()
    server = _serve()
    EXTRA_PAGES["/unmarked"] = _posting_page("Unmarked", "/unmarked-save", body="Real customer")
    # Creates a QA-TEST item, then updates it by id only (allowed) and updates someone else's record (blocked).
    EXTRA_PAGES["/byid"] = (
        "<!doctype html><html><body><h1>By id</h1><script>"
        "fetch('/api/items', {method: 'POST', headers: {Authorization: '" + FIXTURE_TOKEN + "'}, body: 'QA-TEST Item'})"
        ".then(r => r.json()).then(d => fetch('/api/items/' + d.id, {method: 'PUT', body: 'renamed'}))"
        ".then(() => fetch('/api/items/real-17', {method: 'PUT', body: 'renamed'}))"
        ".then(() => document.body.append('Done'));"
        "</script></body></html>"
    ).encode()
    try:
        plan = parse_plan({"mode": "full", "steps": [
            {"name": "Unmarked", "path": "/unmarked", "writes_data": True, "expect_text": ["Unmarked"]},
            {"name": "By id", "path": "/byid", "writes_data": True, "expect_text": ["Done"]},
        ]})
        outcome = run_live_plan(tmp_path / "run", _url(server), "QA", plan, {})
    finally:
        EXTRA_PAGES.pop("/unmarked", None)
        EXTRA_PAGES.pop("/byid", None)
        server.shutdown()
        server.server_close()

    assert "/unmarked-save" not in POSTS, outcome.logs
    assert "/api/items" in POSTS and "PUT /api/items/item-1" in POSTS, outcome.logs
    assert "PUT /api/items/real-17" not in POSTS, outcome.logs
    assert "Screen 1: Unmarked (/unmarked) — FAIL" in outcome.logs
    assert "[FAIL] Every write targets a QA-TEST record — blocked writes with no QA-TEST marker: POST /unmarked-save" in outcome.logs
    assert "Writes blocked because they did not target a QA-TEST record: 2" in outcome.logs
    step_two = next(step for step in outcome.steps if step["name"] == "By id")
    boundary = next(check for check in step_two["checks"] if check["label"].startswith("Every write targets"))
    assert boundary["result"] == "FAIL" and "PUT /api/items/real-17" in boundary["detail"]


def test_refused_save_fails_the_step_unless_the_step_expects_it(tmp_path):
    server = _serve()
    try:
        plan = parse_plan({"mode": "full", "steps": [
            {"name": "Refused save", "path": "/refuse", "writes_data": True, "expect_text": ["Refused"]},
            {"name": "Expected refusal", "path": "/refuse", "writes_data": True, "allow_write_errors": True, "expect_text": ["Refused"]},
        ]})
        outcome = run_live_plan(tmp_path / "run", _url(server), "QA", plan, {})
    finally:
        server.shutdown()
        server.server_close()

    assert "Screen 1: Refused save (/refuse) — FAIL" in outcome.logs
    assert "[FAIL] No save request was refused (HTTP 4xx/5xx) — POST /refuse-save -> HTTP 409" in outcome.logs
    assert "Screen 2: Expected refusal (/refuse) — PASS" in outcome.logs


def test_error_toasts_fail_by_default_but_can_be_the_expected_result(tmp_path):
    server = _serve()
    try:
        plan = parse_plan({"error_texts": ["Unauthorized access", "Create failed"], "steps": [
            {"name": "Toast", "path": "/toast", "expect_text": ["Branches"]},
            {"name": "Expected denial", "path": "/toast", "expect_text": ["Unauthorized access"], "forbid_text": ["Something went wrong"]},
        ]})
        outcome = run_live_plan(tmp_path / "run", _url(server), "QA", plan, {})
    finally:
        server.shutdown()
        server.server_close()

    assert "Screen 1: Toast (/toast) — FAIL" in outcome.logs
    assert "[FAIL] Does not show \"Unauthorized access\"" in outcome.logs
    assert "[FAIL] Does not show \"Create failed\"" in outcome.logs
    # Step 2 asks for the denial text, so that default is skipped; "Create failed" is still forbidden.
    assert "Screen 2: Expected denial (/toast) — FAIL" in outcome.logs
    step_two = outcome.logs.split("Screen 2:")[1]
    assert "Does not show \"Unauthorized access\"" not in step_two
    assert "[FAIL] Does not show \"Create failed\"" in step_two


def test_data_checks_validate_saved_record_counts_and_impact(tmp_path):
    ITEMS.clear()
    server = _serve()
    try:
        plan = parse_plan({"mode": "full", "steps": [
            {"name": "Before", "path": "/items", "actions": [
                {"type": "capture_text", "pattern": r"(\d+) items", "save_as": "ui_before"},
                {"type": "api_check", "path": "/api/items", "save": {"api_before": "totalCount"}},
                {"type": "compare", "checks": [{"field": "ui_before", "op": "equals", "value": "$api_before"}]},
            ]},
            {"name": "Create", "path": "/items", "writes_data": True, "actions": [
                {"type": "click", "target": "Add item"}, {"type": "wait", "ms": 800},
            ], "expect_text": ["Added"]},
            {"name": "Saved data", "path": "/items", "actions": [
                {"type": "api_check", "path": "/api/items?search=QA-TEST+Item", "checks": [
                    {"field": "totalCount", "op": "equals", "value": 1},
                    {"field": "items.0.name", "op": "equals", "value": "QA-TEST Item"},
                    {"field": "items.0.stateId", "op": "not_empty"},
                ]},
                {"type": "api_check", "path": "/api/items", "save": {"api_after": "totalCount"}},
                {"type": "capture_text", "pattern": r"(\d+) items", "save_as": "ui_after"},
                {"type": "compare", "checks": [
                    {"field": "api_after", "op": "increased_by", "value": 1, "base": "api_before"},
                    {"field": "ui_after", "op": "increased_by", "value": 1, "base": "ui_before"},
                ]},
            ]},
            {"name": "Wrong expectations", "path": "/items", "actions": [
                {"type": "api_check", "path": "/api/items", "checks": [{"field": "items.0.districtId", "op": "not_empty"}]},
                {"type": "compare", "checks": [{"field": "api_after", "op": "unchanged", "base": "api_before"}]},
            ]},
        ]})
        outcome = run_live_plan(tmp_path / "run", _url(server), "QA", plan, {})
    finally:
        server.shutdown()
        server.server_close()

    logs = outcome.logs
    assert "Screen 1: Before (/items) — PASS" in logs, logs
    assert "[PASS] Compare: ui_before equals 0" in logs
    assert "Screen 2: Create (/items) — PASS" in logs, logs
    assert "Screen 3: Saved data (/items) — PASS" in logs, logs
    assert "[PASS] Data: items.0.name equals \"QA-TEST Item\" — actual \"QA-TEST Item\"" in logs
    assert "[PASS] Compare: api_after increased by 1 from api_before (0) — actual 1" in logs
    assert "Screen 4: Wrong expectations (/items) — FAIL" in logs
    assert "[FAIL] Data: items.0.districtId is filled in — actual null" in logs
    assert "[FAIL] Compare: api_after unchanged from api_before (0) — actual 1" in logs
    assert "Screen 2: POST /api/items -> HTTP 201 (id item-1)" in logs
    assert "Saved values: ui_before = 0, api_before = 0, api_after = 1, ui_after = 1" in logs
    assert outcome.status == "FAIL"


def test_api_origin_must_be_a_bare_same_site_origin(tmp_path):
    assert same_site("https://api.agrione.app", "https://demo1.agrione.app/")
    assert not same_site("https://api.evil.example", "https://demo1.agrione.app/")
    assert not same_site("http://api.agrione.app", "https://demo1.agrione.app/")
    assert not same_site("http://127.0.0.2", "http://127.0.0.1:8000/")
    for bad in ["api.agrione.app", "https://api.agrione.app/v1", "https://user:pw@api.agrione.app", "ftp://api.agrione.app"]:
        with pytest.raises(LivePlanError):
            parse_plan({"api_origin": bad, "steps": [{"name": "x", "path": "/"}]})
    assert parse_plan({"api_origin": "https://api.agrione.app/", "steps": [{"name": "x", "path": "/"}]}).api_origin == "https://api.agrione.app"

    plan = parse_plan({"api_origin": "https://api.evil.example", "steps": [{"name": "x", "path": "/"}]})
    outcome = run_live_plan(tmp_path / "run", "https://demo1.agrione.app/", "QA", plan, {})
    assert outcome.status == "BLOCKED" and "not on the same site" in outcome.logs


def test_data_actions_are_validated():
    def bad(action: dict) -> None:
        with pytest.raises(LivePlanError):
            parse_plan({"steps": [{"name": "x", "path": "/", "actions": [action]}]})

    bad({"type": "api_check", "path": "https://evil.example/api", "save": {"n": "totalCount"}})
    bad({"type": "api_check", "path": "/api/items"})
    bad({"type": "api_check", "path": "/api/items", "save": {"Bad Name": "totalCount"}})
    bad({"type": "api_check", "path": "/api/items", "checks": [{"field": "items[0]", "op": "not_empty"}]})
    bad({"type": "capture_text", "pattern": r"\d+ items", "save_as": "n"})
    bad({"type": "capture_text", "pattern": r"(\d+", "save_as": "n"})
    bad({"type": "compare", "checks": [{"field": "n", "op": "increased_by", "value": 1}]})
    bad({"type": "compare", "checks": [{"field": "n", "op": "increased_by", "value": "1", "base": "m"}]})
    bad({"type": "compare", "checks": [{"field": "n", "op": "equals"}]})


