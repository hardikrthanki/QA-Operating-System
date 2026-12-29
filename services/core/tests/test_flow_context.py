"""End-to-End Flows built from what PIOS already knows: discovered screens, approved test cases, recordings."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
from uuid import uuid4

from app import main as main_module
from app.db import SessionFactory
from app.flow_context import apply_repair, compare_runs, ground_task, repair_proposals, starter_flows
from app.models import TestCase as CaseRow
from app.recorder import events_to_lines
from app.scenario_plan import parse_text_flow
from test_agents import _make_project

CATALOG = [
    {"path": "/orders", "name": "Orders", "module": "Orders and Dispatch", "affects": ["Inventory and Stock"],
     "buttons": ["Export"], "tabs": [], "columns": ["Reference"], "form_button": None, "fields": [], "seen_at": ""},
    {"path": "/orders/new", "name": "New order", "module": "Orders and Dispatch", "affects": [],
     "buttons": ["Place order", "Cancel"], "tabs": [], "columns": [], "form_button": None, "seen_at": "",
     "fields": [{"label": "Portfolio", "type": "", "required": True, "options": ["QA-TEST Growth", "Income"], "in_form": False},
                {"label": "Quantity", "type": "text", "required": True, "options": None, "in_form": False},
                {"label": "Reference", "type": "text", "required": False, "options": None, "in_form": False}]},
]


def test_plain_task_is_matched_to_discovered_screens_fields_and_choices():
    grounding = ground_task("Go to the new order page, select qa-test growth in portfolio, enter 5 in quantity, "
                            "type the QA-TEST record name into Reference, then click place order",
                            CATALOG, outcome='The screen shows "Order placed"')
    lines = grounding.text.splitlines()
    assert "Open /orders/new as New order" in lines
    assert "Module: Orders and Dispatch" in lines
    # Names and choices come out exactly as the app shows them, not as typed.
    assert "Select Portfolio = QA-TEST Growth" in lines
    assert "Fill Quantity = 5" in lines and "Fill Reference = {{record_name}}" in lines
    assert "Click Place order" in lines and "Writes: clicks 'Place order'" in lines
    assert "Expect Order placed" in lines
    assert grounding.questions == [] and grounding.notes == []
    plan = parse_text_flow(grounding.text)
    assert plan.open_items() == [] and plan.steps[0].writes_data


def test_plain_words_become_row_and_count_validations():
    grounding = ground_task("Open orders, count the rows, check every row's reference contains QA-TEST, "
                            "then click Export and check the count returns to the original", CATALOG)
    lines = grounding.text.splitlines()
    assert lines[lines.index("Open /orders as Orders") + 2:] == [
        "Count count_1", "Expect every row Reference contains QA-TEST", "Click Export",
        "Count count_2", "Compare count_2 unchanged from count_1"]
    assert "Column \"Reference\" on Orders" in grounding.matched and grounding.questions == []
    plan = parse_text_flow(grounding.text)
    kinds = [action.type for action in plan.steps[0].actions]
    assert kinds == ["count_rows", "rows_check", "click", "count_rows", "compare"]
    assert plan.open_items() == []
    # Without an earlier count there is nothing to compare against, so PIOS asks instead of guessing.
    lonely = ground_task("Open orders. Check the count is unchanged", CATALOG)
    assert any("Count the rows first" in item for item in lonely.questions)
    unknown = ground_task("Open orders. Check every row Zone is West", CATALOG)
    assert "Expect every row Zone is West" in unknown.text
    assert any("Column \"Zone\" is not among the columns" in note for note in unknown.notes)


def test_starter_flows_use_only_explored_facts_and_parse_into_read_only_plans():
    catalog = [
        {"path": "/installations", "name": "Installation list", "module": "Installations", "affects": [],
         "buttons": ["Search", "Reset", "Delete"], "tabs": [], "columns": ["Status", "Customer"], "form_button": None, "seen_at": "",
         "fields": [{"label": "Status", "type": "select", "required": False, "options": ["All", "Delayed", "Completed"], "in_form": False},
                    {"label": "Zone", "type": "select", "required": False, "options": ["Select zone", "West", "East"], "in_form": False}]},
        {"path": "/installations/map", "name": "Map", "module": "Installations", "affects": [],
         "buttons": [], "tabs": [], "columns": [], "form_button": None, "fields": [], "seen_at": ""},
        {"path": "/login", "name": "Sign in", "module": None, "affects": [], "buttons": ["Sign in"], "tabs": [],
         "columns": [], "form_button": None, "fields": [], "seen_at": ""},
    ]
    starters = starter_flows(catalog)
    assert [item["module"] for item in starters] == ["Installations"]
    starter = starters[0]
    lines = starter["text"].splitlines()
    assert lines[0] == "Title: Installations: screens open and lists filter correctly"
    assert lines[1:4] == ["Open /installations as Installation list", "Module: Installations", "Expect Installation list"]
    # Placeholder choices are skipped; a filter with a matching column gets a row check, one without only a selection.
    assert "Select Status = Delayed" in lines and "Expect every row Status contains Delayed" in lines
    assert "Select Zone = West" in lines and not any(line.startswith("Expect every row Zone") for line in lines)
    assert "Click Search" in lines and "Click Reset" in lines and "Click Delete" not in lines
    assert any(line.startswith("Compare ") and line.endswith("unchanged from rows_1") for line in lines)
    assert any("no matching column" in check for check in starter["checks"])
    plan = parse_text_flow(starter["text"])
    assert plan.open_items() == [] and not any(step.writes_data for step in plan.steps)
    assert [step.path for step in plan.steps] == ["/installations", "/installations/map"]


def test_grounding_never_guesses_outcomes_choices_or_unknown_screens():
    grounding = ground_task("Open the invoices screen. Click Place order. Select Platinum in Portfolio. Click Approve all",
                            CATALOG, outcome="the order is saved correctly")
    # Unknown screen: a question, not a made-up path. A button seen on one screen opens that screen.
    assert any("Which screen is \"invoices\"" in item for item in grounding.questions)
    assert "Open /orders/new as New order" in grounding.text
    assert any("not one of the choices PIOS saw for Portfolio" in item for item in grounding.questions)
    # A button nobody has seen is kept in the person's words and flagged.
    assert any("\"Approve all\" is not among the buttons" in note for note in grounding.notes)
    # An outcome without quoted text cannot be checked, so it becomes a question.
    assert any("What does the screen show when this is done correctly" in item for item in grounding.questions)
    # A save without a QA-TEST value would be blocked at run time, so PIOS asks for the field.
    assert any("QA-TEST record name" in item for item in grounding.questions)
    assert parse_text_flow(grounding.text).open_items()


def test_recorded_events_become_steps_without_secrets_and_with_a_fresh_record_name():
    events = [
        {"type": "open", "path": "/login", "at": 0, "sign_in": True},
        {"type": "secret_skipped", "path": "/login", "sign_in": True, "at": 10},
        {"type": "recording_started", "at": 20},
        {"type": "open", "path": "/orders", "at": 30},
        {"type": "click", "target": "New order", "link": True, "path": "/orders", "at": 40},
        {"type": "open", "path": "/orders/new", "at": 400},
        {"type": "select", "label": "Portfolio", "value": "QA-TEST Growth", "path": "/orders/new", "at": 500},
        {"type": "fill", "label": "Quantity", "value": "4", "path": "/orders/new", "at": 600},
        {"type": "fill", "label": "Quantity", "value": "5", "path": "/orders/new", "at": 700},
        {"type": "secret_skipped", "path": "/orders/new", "at": 750},
        {"type": "fill", "label": "Reference", "value": "QA-TEST order 7", "path": "/orders/new", "at": 800},
        {"type": "click", "target": "Place order", "link": False, "path": "/orders/new", "at": 900},
        {"type": "open", "path": "/orders/ord-12", "at": 1500},
        {"type": "click", "target": "Back to orders", "link": True, "path": "/orders/ord-12", "at": 9000},
    ]
    text, notes = events_to_lines(events)
    lines = text.splitlines()
    # The link click is replaced by opening its screen directly, and the screen only passed through is dropped.
    # The save's redirect continues the same step.
    assert lines[0] == "Open /orders/new as Step 1"
    assert "Click New order" not in lines and "Open /orders " not in text
    assert "Fill Quantity = 5" in lines and "Fill Quantity = 4" not in lines
    assert "Fill Reference = {{record_name}}" in lines
    assert lines[-1] == "Click Back to orders" and "Open /orders/ord-12" not in text
    assert "/login" not in text
    assert any("password, PIN or secret" in note for note in notes)
    assert any("record name" in note for note in notes)
    assert parse_text_flow(text).steps[0].writes_data


def test_repair_proposes_the_renamed_control_and_compare_reports_what_changed():
    plan = parse_text_flow("Open /orders/new as New order\nFill Reference = {{record_name}}\nClick Place order\nExpect Order placed")
    run_steps = [{"name": "New order", "error": 'Error: No button named "Place order" was found',
                  "available": {"buttons": ["Cancel", "Submit order"], "fields": ["Reference"]}}]
    proposals = repair_proposals(plan.steps, run_steps)
    assert proposals == [{"step": "New order", "kind": "button", "missing": "Place order", "replacement": "Submit order",
                          "available": ["Cancel", "Submit order"]}]
    fixed = apply_repair("Open /x as A\nClick Place order\nFill Place order = 1", "Place order", "Submit order", "button")
    assert fixed.splitlines()[1] == "Click Submit order" and fixed.splitlines()[2] == "Fill Place order = 1"

    before = {"run_id": "r1", "result": "PASS", "plan_fingerprint": "f", "steps": [
        {"name": "A", "duration_ms": 1000, "checks": [{"label": "Shows \"Order placed\"", "result": "PASS"}]}]}
    after = {"run_id": "r2", "result": "FAIL", "plan_fingerprint": "f", "steps": [
        {"name": "A", "duration_ms": 1600, "checks": [{"label": "Shows \"Order placed\"", "result": "FAIL"}]}]}
    change = compare_runs(after, before)
    assert change["result_changed"] and change["previous_result"] == "PASS" and change["same_version"]
    assert change["changed_checks"] == [{"check": "A · Shows \"Order placed\"", "before": "PASS", "after": "FAIL"}]
    assert change["duration_change_ms"] == 600
    assert compare_runs(after, None) is None


# A small controlled order app. The order button's name can change between runs, as after a UI update.
class _OrderApp:
    def __init__(self):
        self.orders: list[dict] = []
        self.button = "Place order"
        self.auto_record = False


def _page(title: str, body: str, script: str = "") -> bytes:
    return (f"<!doctype html><html><head><title>{title}</title></head><body><main><h1>{title}</h1>{body}</main>"
            f"{f'<script>{script}</script>' if script else ''}</body></html>").encode()


def _serve(app: _OrderApp) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: bytes, status: int = 200, kind: str = "text/html"):
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            path = urlparse(self.path).path
            if path == "/":
                script = "setTimeout(() => document.querySelector('a').click(), 600)" if app.auto_record else ""
                return self._send(_page("Home", "<a href='/orders/new'>New order</a> <a href='/orders'>Orders</a>", script))
            if path == "/orders":
                rows = "".join(f"<tr><td>{order['reference']}</td></tr>" for order in app.orders)
                return self._send(_page("Orders", f"<table><tr><th>Reference</th></tr>{rows}</table><a href='/orders/new'>New order</a>"))
            if path == "/orders/new":
                script = ""
                if app.auto_record:
                    # Stands in for a person using the screen while PIOS records.
                    script = ("setTimeout(() => {"
                              "const set = (id, v) => { const el = document.getElementById(id); el.value = v; el.dispatchEvent(new Event('change', {bubbles: true})); };"
                              "set('portfolio', 'QA-TEST Growth'); set('quantity', '7'); set('reference', 'QA-TEST rec 1');"
                              "document.querySelector('button').click(); }, 800)")
                form = ("<label>Portfolio <select id='portfolio'><option>Choose…</option><option>QA-TEST Growth</option>"
                        "<option>Income</option></select></label><label>Quantity <input id='quantity'></label>"
                        "<label>Reference <input id='reference'></label>"
                        f"<button onclick=\"fetch('/api/orders', {{method: 'POST', headers: {{'Content-Type': 'application/json'}}, "
                        "body: JSON.stringify({portfolio: portfolio.value, quantity: Number(quantity.value), reference: reference.value})})"
                        f".then(r => r.ok && document.body.append('Order placed'))\">{app.button}</button>")
                return self._send(_page("New order", form, script))
            if path == "/api/orders":
                return self._send(json.dumps({"items": app.orders, "totalCount": len(app.orders)}).encode(), kind="application/json")
            return self._send(b"not found", 404, "text/plain")

        def do_POST(self):  # noqa: N802
            if self.path != "/api/orders":
                return self._send(b"{}", 404, "application/json")
            order = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            order["id"] = f"ord-{len(app.orders) + 1}"
            app.orders.append(order)
            return self._send(json.dumps({"id": order["id"]}).encode(), 201, "application/json")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _project_with_app(client, name: str, server: ThreadingHTTPServer) -> tuple[str, dict]:
    project_id = _make_project(client, name)
    qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
    assert client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={
        "base_url": f"http://127.0.0.1:{server.server_port}/", "is_allowlisted": True, "allows_test_writes": True,
    }).status_code == 200
    return project_id, qa


def _approve(client, project_id: str, plan: dict) -> None:
    response = client.post(f"/projects/{project_id}/scenario-plans/{plan['id']}/approve",
                           json={"fingerprint": plan["fingerprint"], "confirm_data_changes": True})
    assert response.status_code == 200, response.text


def test_explored_screens_and_an_approved_test_case_become_a_flow_that_runs_repairs_and_is_recorded(client, monkeypatch):
    app = _OrderApp()
    server = _serve(app)
    try:
        project_id, qa = _project_with_app(client, f"Flow context {uuid4().hex[:6]}", server)
        explored = client.post(f"/projects/{project_id}/agents/explorer/run", json={
            "environment_id": qa["id"], "start_path": "/", "max_screens": 4, "max_minutes": 2, "resume": False})
        assert explored.status_code == 200, explored.text
        context = client.get(f"/projects/{project_id}/scenario-plans/context").json()
        new_order = next(screen for screen in context["screens"] if screen["path"] == "/orders/new")
        assert new_order["name"] == "New order" and "Place order" in new_order["buttons"]
        portfolio = next(item for item in new_order["fields"] if item["label"] == "Portfolio")
        assert portfolio["options"] == ["QA-TEST Growth", "Income"]

        starters = client.get(f"/projects/{project_id}/scenario-plans/starters").json()
        assert starters["screens"] == len(context["screens"]) and starters["starters"]
        starter = next(item for item in starters["starters"] if any(screen["path"] == "/orders/new" for screen in item["screens"]))
        assert starter["exists"] is False and "Place order" not in starter["text"]
        draft = client.post(f"/projects/{project_id}/scenario-plans/parse-text", json={"text": starter["text"]})
        assert draft.status_code == 201, draft.text
        assert next(item for item in client.get(f"/projects/{project_id}/scenario-plans/starters").json()["starters"]
                    if item["key"] == starter["key"])["exists"] is True

        # An approved test case written in plain words, as the Test Design agent writes them.
        case_id = str(uuid4())
        with SessionFactory() as db:
            db.add(CaseRow(id=case_id, project_id=project_id, title="Place a QA-TEST order", scenario_type="positive",
                            steps_json=json.dumps(["Open the New order screen", "Select QA-TEST Growth in Portfolio",
                                                   "Enter 5 in Quantity", "Type the QA-TEST record name into Reference",
                                                   "Click Place order"]),
                            expected_result='The screen shows "Order placed"', approval_status="approved",
                            dedupe_hash=uuid4().hex))
            db.commit()
        assert any(case["id"] == case_id for case in client.get(f"/projects/{project_id}/scenario-plans/context").json()["test_cases"])

        def no_model(*_args, **_kwargs):
            raise AssertionError("the local model must not be needed when the screens are known")
        monkeypatch.setattr(main_module, "complete_local", no_model)
        created = client.post(f"/projects/{project_id}/scenario-plans/from-test-case/{case_id}", json={})
        assert created.status_code == 201, created.text
        plan = created.json()
        assert plan["test_case_id"] == case_id and plan["open_items"] == [] and plan["writes_data"]
        detail = client.get(f"/projects/{project_id}/scenario-plans/{plan['id']}").json()
        for line in ("Open /orders/new as New order", "Select Portfolio = QA-TEST Growth", "Fill Quantity = 5",
                     "Fill Reference = {{record_name}}", "Click Place order", "Expect Order placed"):
            assert line in detail["text"].splitlines()
        assert detail["grounding"]["screens_known"] >= 2

        _approve(client, project_id, plan)
        first = client.post(f"/projects/{project_id}/scenario-plans/{plan['id']}/run", json={"environment_id": qa["id"]})
        assert first.status_code == 201, first.text
        first = first.json()
        assert first["result"] == "PASS", first["log"]
        assert first["since_last_run"] is None and first["repairs"] == []
        assert app.orders[0]["portfolio"] == "QA-TEST Growth" and app.orders[0]["reference"].startswith("QA-TEST")
        safety = first["safety"]
        assert safety["sandbox"] and safety["plan_saves_data"] and safety["not_production"]
        assert safety["network"]["allowed_writes"] == len(app.orders) == 1
        assert safety["network"]["allowed_write_urls"] == ["POST /api/orders"]
        executions = client.get(f"/projects/{project_id}/executions").json()
        assert any(item["id"] == first["execution_id"] and item["test_case_id"] == case_id and item["status"] == "PASS"
                   for item in executions)

        # The app renames the button. The run fails, and PIOS proposes the new name from what the screen showed.
        app.button = "Submit order"
        second = client.post(f"/projects/{project_id}/scenario-plans/{plan['id']}/run", json={"environment_id": qa["id"]}).json()
        assert second["result"] == "FAIL"
        assert second["repairs"][0]["missing"] == "Place order" and second["repairs"][0]["replacement"] == "Submit order"
        assert second["since_last_run"]["previous_result"] == "PASS" and second["since_last_run"]["result_changed"]

        # The failure reaches the findings inbox once (the linked test case run is covered by the flow) and waits for a person.
        inbox = client.get(f"/projects/{project_id}/findings").json()
        failed = [item for item in inbox["items"] if item["source"] == "flow"]
        assert len(failed) == 1 and failed[0]["decision"] is None and failed[0]["suggested"] == "defect"
        assert not any(item["source"] == "test_run" for item in inbox["items"]) and inbox["counts"]["open"] >= 1
        assert failed[0]["evidence"]["run_id"] == second["run_id"] and failed[0]["evidence"]["steps_to_reproduce"]
        decide = f"/projects/{project_id}/findings/decision"
        assert client.put(decide, json={"key": failed[0]["key"], "decision": "not_issue"}).status_code == 422
        assert client.put(decide, json={"key": "flow:unknown:1:x", "decision": "defect"}).status_code == 404
        assert client.put(decide, json={"key": failed[0]["key"], "decision": "defect", "severity": "critical"}).status_code == 200
        decided = next(item for item in client.get(f"/projects/{project_id}/findings").json()["items"] if item["key"] == failed[0]["key"])
        assert decided["decision"]["decision"] == "defect" and decided["decision"]["severity"] == "critical"
        assert client.put(decide, json={"key": failed[0]["key"], "decision": "open"}).status_code == 200
        assert next(item for item in client.get(f"/projects/{project_id}/findings").json()["items"]
                    if item["key"] == failed[0]["key"])["decision"] is None
        assert client.put(decide, json={"key": failed[0]["key"], "decision": "defect"}).status_code == 200

        # Phase 4 reports: the decided defect is in the defect report (Word, CSV, Jira text); the summary needs no decisions.
        cards = {card["kind"]: card for card in client.get(f"/projects/{project_id}/reports").json()}
        assert cards["defect"]["available"] and cards["defect"]["count"] == 1 and cards["defect"]["formats"] == ["word", "csv"]
        assert cards["improvement"]["available"] is False and cards["improvement"]["reason"]
        assert cards["summary"]["available"] and cards["summary"]["formats"] == ["word"]
        preview = client.get(f"/projects/{project_id}/reports/defect").json()
        assert preview["rows"][0]["title"] == failed[0]["title"] and preview["rows"][0]["jira"].startswith("Summary: ")
        assert "Steps to reproduce" in preview["rows"][0]["jira"]
        word = client.get(f"/projects/{project_id}/reports/defect/word")
        assert word.status_code == 200 and word.content[:2] == b"PK"
        csv_text = client.get(f"/projects/{project_id}/reports/defect/csv").text
        assert csv_text.lstrip("\ufeff").startswith("Summary,Issue Type,Priority,Description,Environment,Labels")
        assert client.get(f"/projects/{project_id}/reports/improvement/word").status_code == 409
        assert client.get(f"/projects/{project_id}/reports/summary/csv").status_code == 409
        assert client.get(f"/projects/{project_id}/reports/nope").status_code == 404
        summary_word = client.get(f"/projects/{project_id}/reports/summary/word")
        assert summary_word.status_code == 200 and summary_word.content[:2] == b"PK"
        assert any(fact["label"] == "Defects" and fact["value"].startswith("1 (") for fact in client.get(
            f"/projects/{project_id}/reports/summary").json()["facts"])

        repaired = client.post(f"/projects/{project_id}/scenario-plans/{plan['id']}/repair",
                               json={"missing": "Place order", "replacement": "Submit order", "kind": "button"})
        assert repaired.status_code == 200, repaired.text
        repaired = repaired.json()
        # The approved flow is untouched; the fix is a new draft that needs approval and keeps the test case link.
        assert repaired["id"] != plan["id"] and repaired["status"] == "draft" and repaired["repaired_from"] == plan["id"]
        assert repaired["test_case_id"] == case_id and "Click Submit order" in repaired["text"].splitlines()
        assert client.get(f"/projects/{project_id}/scenario-plans/{plan['id']}").json()["status"] == "approved"
        _approve(client, project_id, repaired)
        third = client.post(f"/projects/{project_id}/scenario-plans/{repaired['id']}/run", json={"environment_id": qa["id"]}).json()
        assert third["result"] == "PASS", third["log"]

        # A plain-language task is drafted from the known screens, without the model.
        drafted = client.post(f"/projects/{project_id}/scenario-plans/draft", json={
            "description": "Open the orders screen", "outcome": 'It shows "Reference"'})
        assert drafted.status_code == 201, drafted.text
        assert drafted.json()["source"] == "project_context"
        drafted_detail = client.get(f"/projects/{project_id}/scenario-plans/{drafted.json()['id']}").json()
        assert "Open /orders as Orders" in drafted_detail["text"].splitlines()
        assert "Expect Reference" in drafted_detail["text"] and drafted_detail["open_items"] == []

        # Scheduled runs: flows that save data are refused; an approved read-only flow runs when due.
        refused = client.put(f"/projects/{project_id}/scenario-plans/schedule", json={
            "enabled": True, "environment_id": qa["id"], "plan_ids": [repaired["id"]], "every_hours": 24})
        assert refused.status_code == 422 and "never save data" in refused.json()["detail"]
        _approve(client, project_id, drafted_detail)
        saved = client.put(f"/projects/{project_id}/scenario-plans/schedule", json={
            "enabled": True, "environment_id": qa["id"], "plan_ids": [drafted_detail["id"]], "every_hours": 6})
        assert saved.status_code == 200, saved.text
        assert project_id in main_module.run_due_schedules()
        schedule = client.get(f"/projects/{project_id}/scenario-plans/schedule").json()
        assert schedule["last_result"] == "PASS" and schedule["last_error"] is None
        assert datetime.fromisoformat(schedule["next_run_at"]) > datetime.now(timezone.utc) + timedelta(hours=5)
        assert project_id not in main_module.run_due_schedules()
        runs = client.get(f"/projects/{project_id}/scenario-plans/runs").json()
        assert any(run.get("trigger") == "schedule" and run["result"] == "PASS" for run in runs)
    finally:
        server.shutdown()
        server.server_close()


def test_recording_a_click_through_becomes_a_draft_and_only_qa_test_saves_go_through(client, monkeypatch):
    app = _OrderApp()
    app.auto_record = True
    server = _serve(app)
    monkeypatch.setenv("QA_OS_RECORD_HEADLESS", "1")
    try:
        project_id, qa = _project_with_app(client, f"Recorder {uuid4().hex[:6]}", server)
        started = client.post(f"/projects/{project_id}/scenario-plans/record", json={
            "environment_id": qa["id"], "allow_test_writes": True, "title": "Recorded order"})
        assert started.status_code == 202, started.text
        recording_id = started.json()["id"]
        deadline = time.monotonic() + 60
        while not app.orders and time.monotonic() < deadline:
            time.sleep(0.5)
        assert app.orders and app.orders[0]["reference"] == "QA-TEST rec 1"
        time.sleep(1)
        assert client.post(f"/projects/{project_id}/scenario-plans/record/stop").json()["stopping"] is True
        state = {}
        while time.monotonic() < deadline:
            state = client.get(f"/projects/{project_id}/scenario-plans/record/{recording_id}").json()
            if state["status"] != "recording":
                break
            time.sleep(0.5)
        assert state["status"] == "recorded", state
        detail = client.get(f"/projects/{project_id}/scenario-plans/{state['plan_id']}").json()
        lines = detail["text"].splitlines()
        assert "Open /orders/new as Step 1" in lines
        assert "Select Portfolio = QA-TEST Growth" in lines and "Fill Quantity = 7" in lines
        assert "Fill Reference = {{record_name}}" in lines and "Click Place order" in lines
        assert detail["title"] == "Recorded order" and detail["status"] == "draft"
        # Nothing recorded says what "correct" is, so the draft cannot be approved until a person adds a check.
        assert any("no expected result" in item for item in detail["open_items"])
    finally:
        server.shutdown()
        server.server_close()


def test_saving_while_recording_needs_a_sandbox_environment(client):
    server = _serve(_OrderApp())
    try:
        project_id, qa = _project_with_app(client, f"Recorder sandbox {uuid4().hex[:6]}", server)
        assert client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={"allows_test_writes": False}).status_code == 200
        refused = client.post(f"/projects/{project_id}/scenario-plans/record", json={"environment_id": qa["id"], "allow_test_writes": True})
        assert refused.status_code == 403
    finally:
        server.shutdown()
        server.server_close()
