from __future__ import annotations

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
from uuid import uuid4

import pytest

from app import uat_testing as ut
from app import uat_testing_api
from app.live_runner import LivePlanError, parse_plan
from app.scenario_plan import ScenarioPlanError, parse_text_flow, plan_to_text

PAGE = """<!doctype html><html><body><div id=app></div><script>
const who = localStorage.getItem('who');
const app = document.getElementById('app');
async function send(method, path, body) {
  const r = await fetch(path, {method, headers: {'content-type': 'application/json'}, body: JSON.stringify(body || {})});
  return r.json();
}
function say(text) { const t = document.createElement('div'); t.setAttribute('role', 'status'); t.textContent = text; document.body.appendChild(t); }
async function render() {
  if (!who) {
    app.innerHTML = '<button id=demo>Demo sign in</button><div id=list></div>';
    demo.onclick = () => { list.innerHTML = '<button data-w=Sales>Sales user</button><button data-w=Manager>Manager user</button>';
      list.querySelectorAll('button').forEach(b => b.onclick = () => { localStorage.setItem('who', b.dataset.w); location.reload(); }); };
    return;
  }
  const nav = '<nav><a href="/orders">Orders</a>' + (who === 'Manager' ? '<a href="/admin">Admin</a>' : '') + '</nav>';
  const m = location.pathname.match(/^\\/orders\\/(.+)$/);
  if (m) {
    const o = await (await fetch('/api/orders/' + m[1])).json();
    app.innerHTML = nav + `<main><h1>${o.name}</h1><p id=st>${o.status}</p>` + (who === 'Manager' ? '<button id=ap>Approve</button>' : '') + '</main>';
    if (window.ap) ap.onclick = () => {
      const d = document.createElement('div'); d.setAttribute('role', 'alertdialog');
      d.innerHTML = '<button>Yes</button>'; document.body.appendChild(d);
      d.querySelector('button').onclick = async () => { await send('PATCH', '/api/orders/' + o.id, {status: 'Approved'}); d.remove(); st.textContent = 'Approved'; say('Order approved'); };
    };
    return;
  }
  const rows = await (await fetch('/api/orders')).json();
  app.innerHTML = nav + `<main><h1>Orders for ${who}</h1>
    <label>Reference <input id=ref></label>
    <label for=kind>Kind</label><button id=kind role=combobox>Choose</button><div id=opts></div>
    <input type=file id=file><a href="/export.csv" download="orders.csv">Export</a>
    <button id=save>Save</button><button id=link>Link</button><button id=att>Check in</button>
    <table><thead><tr><th>Name</th><th>Go</th></tr></thead><tbody>${rows.map(r => `<tr><td>${r.name}</td><td><a href="/orders/${r.id}">View</a></td></tr>`).join('')}</tbody></table></main>`;
  kind.onclick = () => { opts.innerHTML = '<div role=listbox><div role=option>Retail</div><div role=option>Wholesale</div></div>';
    opts.querySelectorAll('[role=option]').forEach(o => o.onclick = () => { kind.textContent = o.textContent; opts.innerHTML = ''; }); };
  file.onchange = () => say('Attached ' + file.files[0].name);
  save.onclick = async () => { const o = await send('POST', '/api/orders', {name: ref.value, kind: kind.textContent}); say('Order saved'); history.pushState({}, '', '/orders/' + o.id); };
  link.onclick = async () => { await send('POST', '/api/links', {orderId: rows[rows.length - 1].id}); say('Linked'); };
  att.onclick = async () => { await send('POST', '/api/attendance', {at: 1}); say('Checked in'); };
}
render();
</script></body></html>"""


@pytest.fixture
def site():
    orders: dict[str, dict] = {}
    posts: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _send(self, body, kind="application/json", status=200):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            path = urlparse(self.path).path
            if path == "/api/orders":
                return self._send(list(orders.values()))
            if path.startswith("/api/orders/"):
                return self._send(orders[path.rsplit("/", 1)[1]])
            if path == "/export.csv":
                return self._send(b"a,b\n1,2\n", "text/csv")
            return self._send(PAGE.encode(), "text/html; charset=utf-8")

        def _body(self):
            return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

        def do_POST(self):  # noqa: N802
            body = self._body()
            posts.append(self.path)
            new_id = str(uuid4())
            if self.path == "/api/orders":
                orders[new_id] = {"id": new_id, "name": body["name"], "kind": body.get("kind"), "status": "Draft"}
                return self._send(orders[new_id])
            return self._send({"id": new_id})

        def do_PATCH(self):  # noqa: N802
            order = orders[self.path.rsplit("/", 1)[1]]
            order.update(self._body())
            return self._send(order)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/", orders, posts
    server.shutdown()
    server.server_close()


def _env(client, project_id, url, writes=True):
    env = next(e for e in client.get(f"/projects/{project_id}").json()["environments"] if e["name"] == "QA")
    response = client.patch(f"/projects/{project_id}/environments/{env['id']}",
                            json={"base_url": url, "is_allowlisted": True, "allows_test_writes": writes})
    assert response.status_code == 200, response.text
    return env["id"]


def _approve(client, base, confirm=True):
    checks = client.get(base).json()["checks"]
    return client.post(f"{base}/checks/approve", json={
        "checks": [{"id": c["id"], "fingerprint": c["fingerprint"]} for c in checks if c["approval_status"] == "draft"],
        "confirm_data_changes": confirm})


def _wait(client, base, seconds=180):
    deadline = time.time() + seconds
    while time.time() < deadline:
        body = client.get(base).json()
        if body["status"] != "running":
            return body
        time.sleep(0.5)
    raise AssertionError("round did not finish")


def test_templates_and_new_commands_compile_and_round_trip():
    for template in ut.templates():
        ut.definition(ut.CheckIn(title="T", module="M", steps=template["steps"]))
    text = "\n".join([
        "Open /a as A", "Click exactly Save", "Click #2 Edit", "Fill #2 Phone = 1", "Optionally Click Later",
        "Pick Dealer = X searching Y", "Row QA-TEST-1 -> Edit", "Upload my file.csv with Choose", "Key Enter",
        "Remember page as here", "Reload", "Download Export named .csv", "Screenshot Shot", "Expect message Saved",
        "Expect menu A, B", "Expect button Go", "Expect no button Stop", "Expect disabled Save", "Expect enabled Go",
        "Expect refusal", "Continue as More", "Expect Done", "Switch to Manager", "Open ${here} as Other", "Expect Done"])
    plan = parse_text_flow(text)
    assert plan.steps[1].stay and plan.steps[2].as_role == "Manager" and plan.steps[0].allow_write_errors
    again = parse_text_flow(plan_to_text(plan))
    assert [s.model_dump(exclude={"purpose"}) for s in again.steps] == [s.model_dump(exclude={"purpose"}) for s in plan.steps]
    with pytest.raises(ScenarioPlanError):
        parse_text_flow("Open /a\nSwitch to Manager\nClick Go")


def test_live_plan_safety_limits():
    step = {"name": "A", "path": "/"}
    with pytest.raises(LivePlanError, match="QA-TEST"):
        parse_plan({"record_prefix": "ACME", "steps": [step]})
    with pytest.raises(LivePlanError, match="QA_OS_TEST_"):
        parse_plan({"steps": [{**step, "actions": [{"type": "fill", "label": "P", "value": "env:PATH"}]}]})
    parse_plan({"steps": [{**step, "actions": [{"type": "fill", "label": "P", "value": "env:QA_OS_TEST_PIN"}]}]})
    with pytest.raises(LivePlanError):
        parse_plan({"steps": [{**step, "actions": [{"type": "upload", "value": "../x.csv"}]}]})


def test_check_validation_and_approval_rules(client, created_project):
    pid = created_project["id"]
    root = f"/projects/{pid}/uat-testing"
    rnd = client.post(f"{root}/rounds", json={"title": "R1"}).json()
    base = f"{root}/rounds/{rnd['id']}"

    bad = client.post(f"{base}/checks", json={"checks": [{"title": "x", "module": "m", "steps": "Role: A\nOpen /"}]})
    assert bad.status_code == 422
    exc = {"path": "/api/x", "role": "Sales", "reason": "attendance"}
    assert client.post(f"{base}/checks", json={"checks": [{"title": "x", "module": "m", "role": "Sales",
                                                           "steps": "Open /\nExpect A", "write_exceptions": [exc]}]}).status_code == 422

    added = client.post(f"{base}/checks", json={"checks": [
        {"title": "Create", "module": "Orders", "role": "Sales", "steps": "Open /\nWrites: makes one\nClick Save\nExpect A"},
        {"title": "Next", "module": "Orders", "role": "Sales", "steps": "Open /\nExpect A", "depends_on": "UAT-001"},
    ]}).json()
    assert added[0]["approval_problem"] == "Set up the role Sales first"
    assert client.put(f"{root}/roles", json={"roles": [{"name": "Sales", "kind": "none"}, {"name": "Ops", "kind": "none"}]}).status_code == 200
    assert _approve(client, base, confirm=False).status_code == 409
    assert _approve(client, base).json() == {"approved": 2}

    assert client.post(f"{base}/checks/{added[0]['id']}/copy-roles", json={"roles": [{"role": "Ops", "access": "denied"}]}).json() == {"added": 1}
    body = client.get(base).json()
    assert body["checks"][0]["approval_status"] == "approved" and set(body["access"][0]["roles"]) == {"Sales", "Ops"}

    client.put(f"{root}/roles", json={"roles": [{"name": "Sales", "kind": "session"}, {"name": "Ops", "kind": "none"}]})
    assert client.get(base).json()["checks"][0]["approval_status"] == "draft"

    exported = client.get(f"{base}/checks/export").content
    imported = client.post(f"{base}/checks/import", files={"file": ("c.json", exported, "application/json")})
    assert imported.json() == {"imported": 3}
    assert client.get(base).json()["checks"][4]["definition"]["depends_on"] == "UAT-004"

    assert client.post(f"{root}/uploads", files={"file": ("x.exe", b"1")}).status_code == 422
    assert client.post(f"{root}/uploads", files={"file": ("stock.csv", b"a,b")}).status_code == 201
    assert client.get(f"{root}/setup").json()["uploads"] == ["stock.csv"]

    csv = b"Step,Action,Who,Done when\n1,Create order,Sales,Order saved\n2,Approve order,Ops,Approved\n"
    assert client.post(f"{base}/workflow", files={"file": ("Orders.csv", csv)}).json()["steps"] == 2
    assert client.get(base).json()["coverage"][0]["state"] == "not_run"

    assert client.post(f"{base}/run", json={}).status_code == 422
    assert client.delete(base).status_code == 200
    assert client.get(f"{root}/rounds").json() == []


def test_full_round_runs_reviews_and_publishes(client, created_project, site, monkeypatch):
    url, orders, posts = site
    pid = created_project["id"]
    root = f"/projects/{pid}/uat-testing"
    env = _env(client, pid, url)
    profile = client.get(f"/projects/{pid}/test-profile").json()
    assert client.put(f"/projects/{pid}/test-profile", json={**profile, "demo_sign_in_button": "Demo sign in"}).status_code == 200
    client.put(f"{root}/roles", json={"roles": [{"name": "Sales", "kind": "demo", "account": "Sales user"},
                                                {"name": "Manager", "kind": "demo", "account": "Manager user"}]})
    client.post(f"{root}/uploads", files={"file": ("stock.csv", b"a,b")})
    rnd = client.post(f"{root}/rounds", json={"title": "Acceptance", "environment_id": env,
                                              "settings": {"viewport_width": 1280, "viewport_height": 800}}).json()
    base = f"{root}/rounds/{rnd['id']}"
    client.post(f"{base}/workflow", files={"file": ("Orders.csv", b"Step,Action\n1,Create order\n")})
    checks = [
        {"title": "Create order", "module": "Orders", "role": "Sales", "workflow_module": "Orders", "workflow_step": "1",
         "steps": "Open /orders as Orders\nExpect menu Orders\nExpect no button Admin\nFill Reference = {{record_name}}\n"
                  "Pick Kind = Wholesale\nUpload stock.csv\nExpect message Attached stock.csv\nDownload Export named orders\n"
                  "Optionally Click Not there\nWrites: creates an order\nClick Save\nExpect message Order saved\n"
                  "Screenshot Saved\nRemember page as order_page"},
        {"title": "Approve order", "module": "Orders", "role": "Sales", "depends_on": "UAT-001",
         "steps": "Open /orders as List\nRow {{record_name}} -> View\nExpect Draft\nSwitch to Manager\n"
                  "Open ${order_page} as Approve\nClick Approve\nConfirm Yes\nExpect Approved"},
        {"title": "Link order", "module": "Orders", "role": "Sales", "linked_creates": True,
         "steps": "Open /orders as List\nWrites: links the order\nClick Link\nExpect message Linked"},
        {"title": "Check in", "module": "Attendance", "role": "Sales",
         "write_exceptions": [{"path": "/api/attendance", "role": "Sales", "reason": "Attendance has no name"}],
         "steps": "Open /orders as List\nWrites: checks in\nClick Check in\nExpect message Checked in"},
        {"title": "Unmarked write", "module": "Attendance", "role": "Sales",
         "steps": "Open /orders as List\nWrites: tries to check in\nClick Check in\nExpect Orders"},
        {"title": "After failure", "module": "Attendance", "role": "Sales", "depends_on": "UAT-005",
         "steps": "Open /orders as List\nExpect Orders"},
    ]
    response = client.post(f"{base}/checks", json={"checks": checks})
    assert response.status_code == 201, response.text
    assert _approve(client, base).status_code == 200
    assert client.post(f"{base}/run", json={"scope": "pending"}).status_code == 202
    body = _wait(client, base)
    assert body["status"] == "finished", body["last_run"]
    runs = [client.get(f"{base}/checks/{c['id']}").json() for c in body["checks"]]
    assert [r["run"]["status"] for r in runs] == ["PASS", "PASS", "PASS", "PASS", "FAIL", "BLOCKED"], \
        "\n".join(r["run"]["log"] for r in runs)
    assert posts == ["/api/orders", "/api/links", "/api/attendance"]
    order = next(iter(orders.values()))
    assert order["status"] == "Approved" and order["kind"] == "Wholesale" and order["name"].startswith("QA-TEST-")
    assert "Reused the sign-in" in runs[1]["run"]["log"]
    assert runs[1]["run"]["steps"][1]["role"] == "Manager"
    assert len(body["records"]) == 2
    assert body["coverage"][0]["state"] == "done"
    assert body["counts"]["needs_review"] == 1 and body["counts"]["pass"] == 4

    shot = runs[0]["run"]["screenshots"][0]["file"]
    assert client.get(f"{base}/checks/{runs[0]['id']}/screenshots/{shot}").content[:4] == b"\x89PNG"
    assert client.post(f"{base}/publish").status_code == 409

    monkeypatch.setattr(uat_testing_api, "complete", lambda *_a: (json.dumps({"result": "fail", "severity": "high", "actual": "x"}), {}))
    failed = runs[4]["id"]
    assert client.post(f"{base}/checks/{failed}/suggest").json()["severity"] == "high"
    assert client.get(f"{base}/checks/{failed}").json()["review"]["result"] is None
    reviewed = client.put(f"{base}/checks/{failed}/review", json={"result": "fail", "severity": "high", "suggestion": "Fix it"})
    assert reviewed.json()["review"]["by"] == "person"

    published = client.post(f"{base}/publish")
    assert published.status_code == 201, published.text
    uat_id = published.json()["uat_round_id"]
    assert any(r["id"] == uat_id for r in client.get(f"/projects/{pid}/uat").json())
    assert client.post(f"{base}/publish").status_code == 201
    for kind in ("validation", "actions"):
        report = client.get(f"{base}/report/{kind}")
        assert report.status_code == 200 and report.content[:2] == b"PK"
    assert len(client.get(f"{base}/compare/{uat_id}").json()["still_failing"]) == 1

    copy = client.post(f"{base}/copy").json()
    assert copy["counts"]["approved"] == 6 and copy["counts"]["done"] == 0


def test_pause_and_resume(client, created_project, monkeypatch):
    from app.live_runner import LiveOutcome
    pid = created_project["id"]
    root = f"/projects/{pid}/uat-testing"
    env = _env(client, pid, "http://127.0.0.1:9/", writes=False)
    rnd = client.post(f"{root}/rounds", json={"title": "P", "environment_id": env}).json()
    base = f"{root}/rounds/{rnd['id']}"
    client.post(f"{base}/checks", json={"checks": [{"title": f"C{i}", "module": "M", "steps": "Open /\nExpect A"} for i in range(3)]})
    _approve(client, base)
    gate = threading.Event()

    def fake(*_args, **_kwargs):
        gate.wait(10)
        return LiveOutcome("PASS", "ok", [], None, [{"index": 1, "name": "A", "path": "/", "status": "PASS", "error": None, "checks": []}])

    monkeypatch.setattr(uat_testing_api, "run_live_plan", fake)
    assert client.post(f"{base}/run", json={}).status_code == 202
    assert client.post(f"{base}/checks", json={"checks": [{"title": "x", "module": "M", "steps": "Open /"}]}).status_code == 409
    assert client.post(f"{base}/stop", json={"pause": True}).json()["pausing"] is True
    gate.set()
    body = _wait(client, base, 20)
    assert body["status"] == "paused" and body["counts"]["done"] <= 1
    time.sleep(0.2)
    assert client.post(f"{base}/run", json={"scope": "pending"}).status_code == 202
    assert _wait(client, base, 20)["counts"]["done"] == 3


def test_workflow_workbook_prefers_module_sheets():
    from openpyxl import Workbook
    book = Workbook()
    guide = book.active
    guide.append(["Step", "Module", "What You Need to Do"])
    guide.append([1, "Orders", "Overview"])
    sheet = book.create_sheet("1_Orders")
    sheet.append(["Module 1: Orders"])
    sheet.append(["Step", "Who Does It", "Action", "Result / Status"])
    sheet.append([1, "Sales", "Create order", "Draft"])
    sheet.append([2, "Manager", "Approve order", "Approved"])
    out = io.BytesIO()
    book.save(out)
    steps = ut.read_workflow("w.xlsx", out.getvalue())
    assert [(s["module"], s["step"], s["who"]) for s in steps] == [("1. Orders", "1", "Sales"), ("1. Orders", "2", "Manager")]
