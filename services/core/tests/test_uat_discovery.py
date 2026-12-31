from __future__ import annotations

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import pytest
from docx import Document

from app import uat_discovery, uat_plan

PAGE = """<!doctype html><html><body><div id=app></div><script>
const who = localStorage.getItem('who');
const app = document.getElementById('app');
const go = (p) => { location.href = p; };
function render() {
  if (!who) {
    app.innerHTML = '<button id=demo>Demo sign in</button><div id=list></div>';
    demo.onclick = () => { list.innerHTML = '<button data-w=Sales>Sales user</button><button data-w=Admin>Admin user</button>';
      list.querySelectorAll('button').forEach(b => b.onclick = () => { localStorage.setItem('who', b.dataset.w); location.reload(); }); };
    return;
  }
  const p = location.pathname;
  const stock = p.startsWith('/stock');
  app.innerHTML = `<header><button id=sec>Stock</button><button id=sales aria-haspopup=menu>Sales</button>
    ${stock ? '<button id=wh aria-haspopup=menu>Warehouses</button>' : ''}
    ${who === 'Admin' ? '<a href="/admin">Admin</a>' : ''}<button id=out>Sign out</button></header><main id=m></main>`;
  sec.onclick = () => go('/stock');
  out.onclick = () => { localStorage.removeItem('who'); location.reload(); };
  const menu = (btn, items) => btn.onclick = () => {
    const d = document.createElement('div'); d.setAttribute('role', 'menu');
    d.innerHTML = items.map(([t, u]) => `<div role=menuitem data-u="${u}">${t}</div>`).join('');
    document.body.appendChild(d);
    d.querySelectorAll('[role=menuitem]').forEach(i => i.onclick = () => go(i.dataset.u));
  };
  menu(sales, [['Orders', '/orders'], ['Customers', '/customers']]);
  if (stock) menu(wh, [['Main warehouse', '/stock/main']]);
  fetch('/api/data' + p);
  if (p === '/orders') {
    m.innerHTML = `<h1>Orders</h1><div role=tablist><button role=tab aria-selected=true>Open</button><button role=tab id=t2 aria-selected=false>Closed</button></div>
      <button id=nw>New order</button><button id=ex>Export</button><button id=del>Delete all</button>
      <table><thead><tr><th>Name</th></tr></thead><tbody><tr><td><a href="/orders/101">One</a></td></tr><tr><td><a href="/orders/102">Two</a></td></tr></tbody></table>`;
    del.onclick = () => fetch('/api/delete', {method: 'POST'});
    t2.onclick = () => { t2.setAttribute('aria-selected', 'true'); m.insertAdjacentHTML('beforeend', '<button>Reopen</button>'); };
    nw.onclick = () => {
      const d = document.createElement('div'); d.setAttribute('role', 'dialog');
      d.innerHTML = `<h2>New order</h2><label for=n>Name *</label><input id=n maxlength=40>
        <label for=q>Quantity</label><input id=q type=number min=1 max=500 required>
        <label for=k>Kind</label><select id=k><option>Select</option><option>Retail</option><option>Wholesale</option></select>
        <label for=c>Channel</label><button id=c role=combobox aria-expanded=false>Choose</button><div id=o></div>
        <button type=button id=next>Next</button><button>Save</button>`;
      document.body.appendChild(d);
      c.onclick = () => { c.setAttribute('aria-expanded', 'true'); o.innerHTML = '<div role=listbox><div role=option>Web</div><div role=option>Phone</div></div>'; };
      next.onclick = () => { d.insertAdjacentHTML('beforeend', '<label for=ad>Address</label><input id=ad>'); next.remove(); };
    };
  } else if (p === '/customers') {
    m.innerHTML = '<h1>Customers</h1><button id=add>Add customer</button>';
    add.onclick = () => go('/customers/new');
  } else if (p === '/customers/new') {
    m.innerHTML = '<h1>Add customer</h1><label for=e>Email</label><input id=e type=email required><button>Save</button>';
  } else if (p.startsWith('/orders/')) {
    m.innerHTML = '<h1>Order detail</h1><button>Approve</button>';
  } else if (p === '/stock') {
    m.innerHTML = '<h1>Stock</h1><button id=cr>Create snapshot</button>';
    cr.onclick = () => fetch('/api/snapshot', {method: 'POST'}).catch(() => {});
  } else {
    m.innerHTML = `<h1>${p === '/' ? 'Home' : p === '/admin' ? 'Admin' : 'Main warehouse'}</h1>`;
  }
}
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  const lb = document.querySelector('[role=listbox]');
  if (lb) { lb.remove(); document.getElementById('c').setAttribute('aria-expanded', 'false'); return; }
  document.querySelectorAll('[role=menu],[role=dialog]').forEach(x => x.remove());
});
render();
</script></body></html>"""


@pytest.fixture
def site():
    posts: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):  # noqa: N802
            api = urlparse(self.path).path.startswith("/api/")
            data = b"{}" if api else PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json" if api else "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):  # noqa: N802
            posts.append(self.path)
            self.send_response(200)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/", posts
    server.shutdown()
    server.server_close()


def _docx() -> bytes:
    doc = Document()
    doc.add_heading("Orders", 1)
    doc.add_paragraph("Customers must exist before you can create an order.")
    rows = [("Step", "Action", "Who Does It", "Menu", "Done when"),
            ("1", "Create a draft order for a customer", "Sales Executive", "Sales → Orders", "Draft"),
            ("2", "Approve the order", "Admin", "Sales → Orders", "Approved")]
    table = doc.add_table(rows=0, cols=5)
    for row in rows:
        for cell, value in zip(table.add_row().cells, row):
            cell.text = value
    doc.add_paragraph("Only the Admin can approve orders above 5000.")
    doc.add_paragraph("The order total is calculated as quantity multiplied by price.")
    doc.add_paragraph("A customer can place at most 10 orders per day.")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _setup(client, pid, url):
    env = next(e for e in client.get(f"/projects/{pid}").json()["environments"] if e["name"] == "QA")
    client.patch(f"/projects/{pid}/environments/{env['id']}", json={"base_url": url, "is_allowlisted": True})
    profile = client.get(f"/projects/{pid}/test-profile").json()
    client.put(f"/projects/{pid}/test-profile", json={**profile, "demo_sign_in_button": "Demo sign in"})
    root = f"/projects/{pid}/uat-testing"
    client.put(f"{root}/roles", json={"roles": [{"name": "Sales", "kind": "demo", "account": "Sales user"},
                                                {"name": "Admin", "kind": "demo", "account": "Admin user"}]})
    rnd = client.post(f"{root}/rounds", json={"title": "Plan", "environment_id": env["id"]}).json()
    return f"{root}/rounds/{rnd['id']}"


def _wait(client, base, seconds=240):
    end = time.time() + seconds
    while time.time() < end:
        body = client.get(f"{base}/site-map").json()["site_map"]
        if body["status"] != "running":
            return body
        time.sleep(0.5)
    raise AssertionError("site map did not finish")


def test_plan_from_word_table(client, created_project):
    pid = created_project["id"]
    base = _setup(client, pid, "http://127.0.0.1:9/")
    assert client.get(f"{base}/plan").json() == {"plan": None}
    assert client.get(f"{base}/prepared").json() == {"plan": None, "map": None, "access": False}
    source = client.post(f"/projects/{pid}/sources", files={"file": ("orders.docx", _docx())}).json()
    response = client.post(f"{base}/plan", json={"source_id": source["id"]})
    assert response.status_code == 201, response.text
    plan = response.json()["plan"]
    tests = [i for i in plan["items"] if i["section"] == "tests"]
    assert [(t["title"], t["who"], t["expected"]) for t in tests] == [
        ("Create a draft order for a customer", "Sales Executive", "Draft"), ("Approve the order", "Admin", "Approved")]
    assert tests[0]["where"] == "Sales → Orders" and "Create a draft order" in tests[0]["source_line"]
    kinds = {i["kind"] for i in plan["items"] if i["section"] == "rules"}
    assert {"Calculation", "Limit"} <= kinds, kinds
    assert [i["needs"] for i in plan["items"] if i["section"] == "dependencies"] == [["Customers"]]
    assert "table, row 2" in tests[0]["source_place"]
    assert {r["name"]: r["role"] for r in plan["document_roles"]} == {"Sales Executive": "Sales", "Admin": "Admin"}

    item = {k: tests[0][k] for k in uat_plan.PlanItemIn.model_fields}
    edited = client.put(f"{base}/plan/items/{tests[0]['id']}", json={**item, "expected": "Saved as draft"}).json()["plan"]
    first = edited["items"][0]
    assert first["edited"] and first["expected"] == "Saved as draft" and first["source_line"] == tests[0]["source_line"]
    plan = client.post(f"{base}/plan/status", json={"ids": [tests[1]["id"]], "status": "rejected"}).json()["plan"]
    assert plan["counts"]["tests"]["rejected"] == 1
    plan = client.post(f"{base}/plan/items", json={"section": "rules", "title": "No weekend orders"}).json()["plan"]
    assert plan["items"][-1]["source_place"] == "Added by you"
    ready = client.get(f"{base}/prepared").json()["plan"]
    assert ready == {"items": len(plan["items"]), "open": sum(i["status"] == "open" for i in plan["items"])}
    assert client.put(f"{base}/plan/roles", json={"roles": {"Admin": "Nobody"}}).status_code == 422
    plan = client.put(f"{base}/plan/roles", json={"roles": {"Sales Executive": "Sales", "Admin": "Admin"}}).json()["plan"]
    assert plan["roles_confirmed"]

    copy = client.post(f"{base}/copy").json()
    copied = client.get(f"/projects/{pid}/uat-testing/rounds/{copy['id']}/plan").json()["plan"]
    assert copied["roles_confirmed"]
    assert client.delete(f"{base}/plan").json() == {"plan": None}


def test_plan_from_plain_text_and_csv(client, created_project):
    pid = created_project["id"]
    base = _setup(client, pid, "http://127.0.0.1:9/")
    text = b"# Leave\nThe Employee submits a leave request with dates.\nLeave requests cannot exceed 20 days.\nPayroll depends on approved leave.\n"
    source = client.post(f"/projects/{pid}/sources", files={"file": ("leave.md", text)}).json()
    plan = client.post(f"{base}/plan", json={"source_id": source["id"]}).json()["plan"]
    assert plan["items"][0]["who"] == "Employee" and plan["counts"]["rules"]["total"] >= 1
    assert plan["counts"]["dependencies"]["total"] >= 1
    csv = b"Step,Action,Who,Done when\n1,Raise a purchase request,Buyer,Raised\n2,Approve the purchase request,Manager,Approved\n"
    source = client.post(f"/projects/{pid}/sources", files={"file": ("Purchase.csv", csv)}, data={"mode": "new_document"}).json()
    plan = client.post(f"{base}/plan", json={"source_id": source["id"]}).json()["plan"]
    assert [i["who"] for i in plan["items"] if i["section"] == "tests"] == ["Buyer", "Manager"]


def test_site_map_per_role(client, created_project, site):
    url, posts = site
    pid = created_project["id"]
    base = _setup(client, pid, url)
    assert client.post(f"{base}/site-map", json={}).status_code == 202
    body = _wait(client, base)
    assert body["status"] == "finished", json.dumps(body)[:2000]
    assert posts == []
    sales, admin = body["roles"]
    paths = {s["path"]: s for s in sales["screens"]}
    assert {"/", "/orders", "/customers", "/stock", "/stock/main", "/orders/101"} <= set(paths), list(paths)
    assert "/orders/102" not in paths and "/admin" not in paths
    assert "/admin" in {s["path"] for s in admin["screens"]}
    assert paths["/orders"]["menu"] == ["Sales", "Orders"]
    assert paths["/stock/main"]["menu"] == ["Stock", "Warehouses", "Main warehouse"]

    assert client.get(f"{base}/prepared").json()["map"] == "finished"
    orders = client.get(f"{base}/site-map/screen", params={"role": "Sales", "key": "/orders"}).json()
    assert orders["kind"] == "list" and orders["lists"][0]["columns"] == ["Name"]
    assert {"New order", "Export", "Delete all"} <= {a["label"] for a in orders["actions"]}
    assert [t["name"] for t in orders["tabs"]] == ["Open", "Closed"]
    assert any(r["request"] == "GET /api/data/orders" for r in orders["requests"])
    form = orders["forms"][0]
    assert form["kind"] == "steps" and len(form["steps"]) == 2
    fields = {f["label"]: f for f in form["fields"]}
    assert fields["Name"]["required"] and fields["Name"]["max_length"] == 40
    assert fields["Quantity"]["min"] == "1" and fields["Quantity"]["max"] == "500"
    assert fields["Kind"]["options"] == ["Retail", "Wholesale"]
    assert fields["Channel"]["options"] == ["Web", "Phone"]
    assert "Address" in fields

    customers = client.get(f"{base}/site-map/screen", params={"role": "Sales", "key": "/customers"}).json()
    assert customers["forms"][0]["kind"] == "page" and customers["forms"][0]["path"] == "/customers/new"
    stock = client.get(f"{base}/site-map/screen", params={"role": "Sales", "key": "/stock"}).json()
    assert stock["forms"][0]["kind"] == "immediate" and sales["blocked_writes"] >= 1

    source = client.post(f"/projects/{pid}/sources", files={"file": ("orders.docx", _docx())}).json()
    plan = client.post(f"{base}/plan", json={"source_id": source["id"]}).json()["plan"]
    assert plan["has_site_map"] and plan["items"][0]["matches"][0]["path"] == "/orders"
    assert client.post(f"{base}/site-map", json={"resume": True}).status_code == 409
    assert client.delete(f"{base}/site-map").json() == {"site_map": None}


def test_site_map_pause_and_resume(client, created_project, monkeypatch):
    pid = created_project["id"]
    base = _setup(client, pid, "http://127.0.0.1:9/")
    started = threading.Event()

    def fake(_run, state_file, _url, _role, _creds, _profile, should_stop, *_rest):
        state = uat_discovery.read_json(state_file) or {"screens": [], "queue": [{"path": "/b"}]}
        state["screens"].append({"key": f"/{len(state['screens'])}", "path": "/", "title": "A"})
        started.set()
        if len(state["screens"]) == 1:
            while not should_stop():
                time.sleep(0.05)
            state["ended"] = "paused"
        else:
            state.update(ended="finished", queue=[])
        uat_discovery.write_json(state_file, state)
        return state

    monkeypatch.setattr(uat_discovery, "map_role", fake)
    assert client.post(f"{base}/site-map", json={"roles": ["Sales"]}).status_code == 202
    started.wait(10)
    assert client.delete(base).status_code == 409
    assert client.post(f"{base}/site-map/pause").status_code == 200
    body = _wait(client, base, 20)
    assert body["status"] == "paused" and body["roles"][0]["waiting"] == 1
    time.sleep(0.2)
    assert client.post(f"{base}/site-map", json={"resume": True}).status_code == 202
    body = _wait(client, base, 20)
    assert body["status"] == "finished" and len(body["roles"][0]["screens"]) == 2
