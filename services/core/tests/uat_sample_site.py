"""A small ordering website for UAT Testing tests. Run it directly to try UAT Testing by hand: python uat_sample_site.py 8099

Faults left in on purpose, so tests can prove PIOS finds them:
- a dealer is saved with a wrong email address
- an order is saved above the 500 units the document allows
- double-clicking Save on an order makes two orders
- Sales can open /reports by its address although the menu hides it
"""
from __future__ import annotations

import io
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

PAGE = """<!doctype html><html lang=en><head><meta name=viewport content="width=device-width"><title>Sample orders</title>
<style>body{font-family:sans-serif;margin:12px}[role=dialog]{position:fixed;top:40px;left:20px;background:#fff;border:1px solid #888;padding:12px}</style>
</head><body><div id=app></div><script>
const who = localStorage.getItem('who');
const app = document.getElementById('app');
const esc = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
async function call(method, path, body) {
  const r = await fetch(path, {method, headers: {'content-type': 'application/json', 'x-role': who}, body: body ? JSON.stringify(body) : undefined});
  return {ok: r.ok, status: r.status, body: await r.json()};
}
function say(text) { const t = document.createElement('div'); t.setAttribute('role', 'status'); t.textContent = text; document.body.appendChild(t); setTimeout(() => t.remove(), 4000); }
function dialog(html) {
  const d = document.createElement('div'); d.setAttribute('role', 'dialog'); d.innerHTML = html; document.body.appendChild(d);
  return d;
}
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') document.querySelectorAll('[role=dialog]').forEach((d) => d.remove()); });
function table(columns, rows) {
  return `<table><thead><tr>${columns.map((c) => `<th><button data-s="${c}">${c}</button></th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table>`;
}
function sortable(redraw) {
  document.querySelectorAll('[data-s]').forEach((b) => b.onclick = () => redraw(b.dataset.s));
}
async function dealers(m) {
  let order = null, up = true;
  m.innerHTML = `<h1>Dealers</h1><button id=nw>New dealer</button> <a role=button href="/export.csv" download="dealers.csv">Export</a>
    <label>Search <input type=search id=q></label> <label for=fc>City</label><select id=fc><option>All</option><option>Pune</option><option>Nashik</option></select><div id=l></div>`;
  const draw = async () => {
    const {body} = await call('GET', `/api/dealers?q=${encodeURIComponent(q.value)}&city=${fc.value}`);
    if (order) body.sort((a, b) => (up ? 1 : -1) * String(a[order]).localeCompare(String(b[order])));
    l.innerHTML = table(['Name', 'City', 'Email'], body.map((d) => `<tr><td><a href="/dealers/${d.id}">${esc(d.name)}</a></td><td>${esc(d.city)}</td><td>${esc(d.email)}</td></tr>`));
    sortable((c) => { const k = c.toLowerCase(); up = order === k ? !up : true; order = k; draw(); });
  };
  q.oninput = draw; fc.onchange = draw; await draw();
  nw.onclick = () => {
    const d = dialog(`<h2>New dealer</h2><label for=n>Dealer name *</label><input id=n maxlength=80><label for=e>Email *</label><input id=e>
      <label for=c>Credit limit</label><input id=c type=number min=0 max=100000><label for=ci>City *</label><select id=ci><option value="">Select</option><option>Pune</option><option>Nashik</option></select>
      <p role=alert id=err></p><button id=s>Save</button><button id=x>Cancel</button>`);
    const el = (id) => d.querySelector('#' + id);
    el('x').onclick = () => d.remove();
    el('s').onclick = async () => {
      if (!el('n').value.trim() || !el('e').value.trim() || !el('ci').value) { el('err').textContent = 'Dealer name, email and city are required'; return; }
      el('s').disabled = true;
      const r = await call('POST', '/api/dealers', {name: el('n').value.trim(), email: el('e').value, credit: el('c').value, city: el('ci').value});
      el('s').disabled = false;
      if (!r.ok) { el('err').textContent = r.body.message; return; }
      d.remove(); say('Dealer saved'); draw();
    };
  };
}
async function orders(m) {
  const list = (await call('GET', '/api/dealers?q=&city=All')).body;
  m.innerHTML = `<h1>Orders</h1><button id=nw>New order</button><label>Search <input type=search id=q></label><div id=l></div>`;
  const draw = async () => {
    const {body} = await call('GET', `/api/orders?q=${encodeURIComponent(q.value)}`);
    l.innerHTML = table(['Reference', 'Dealer', 'Status'], body.map((o) => `<tr><td><a href="/orders/${o.id}">${esc(o.reference)}</a></td><td>${esc(o.dealer)}</td><td>${o.status}</td></tr>`));
  };
  q.oninput = draw; await draw();
  nw.onclick = () => {
    const d = dialog(`<h2>New order</h2><label for=r>Order reference *</label><input id=r maxlength=80><label for=de>Dealer *</label><select id=de><option value="">Select</option>${list.map((x) => `<option>${esc(x.name)}</option>`).join('')}</select>
      <label for=qt>Quantity *</label><input id=qt type=number><label for=p>Price *</label><input id=p type=number min=1><label for=t>Order total</label><input id=t readonly>
      <p role=alert id=err></p><button id=s>Save</button>`);
    const el = (id) => d.querySelector('#' + id);
    const sum = () => { el('t').value = Number(el('qt').value) * Number(el('p').value); };
    el('qt').oninput = sum; el('p').oninput = sum;
    el('s').onclick = async () => {
      if (!el('r').value.trim() || !el('de').value || Number(el('qt').value) < 1 || Number(el('p').value) < 1) { el('err').textContent = 'Fill the reference, dealer, a quantity and a price'; return; }
      const r = await call('POST', '/api/orders', {reference: el('r').value, dealer: el('de').value, quantity: el('qt').value, price: el('p').value});
      if (!r.ok) { el('err').textContent = r.body.message; return; }
      d.remove(); say('Order saved'); draw();
    };
  };
}
async function render() {
  if (!who) {
    app.innerHTML = '<button id=demo>Demo sign in</button><div id=list></div>';
    demo.onclick = () => { list.innerHTML = '<button data-w=Sales>Sales user</button><button data-w=Admin>Admin user</button>';
      list.querySelectorAll('button').forEach((b) => b.onclick = () => { localStorage.setItem('who', b.dataset.w); location.href = '/'; }); };
    return;
  }
  const p = location.pathname;
  app.innerHTML = `<nav><a href="/">Dashboard</a> <a href="/dealers">Dealers</a> <a href="/orders">Orders</a>
    ${who === 'Admin' ? '<a href="/reports">Reports</a> <a href="/settings">Settings</a>' : ''}</nav><main id=m></main>`;
  const one = p.match(/^\\/(dealers|orders)\\/(.+)$/);
  if (one) {
    const {body: o} = await call('GET', `/api/${one[1]}/${one[2]}`);
    if (one[1] === 'dealers') { m.innerHTML = `<h1>${esc(o.name)}</h1><p>${esc(o.email)}</p><p>${esc(o.city)}</p><p>Credit ${esc(o.credit)}</p>`; return; }
    m.innerHTML = `<h1>${esc(o.reference)}</h1><p>Dealer: ${esc(o.dealer)}</p><p>Quantity: ${o.quantity}</p><p>Price: ${o.price}</p><p>Total: ${o.quantity * o.price}</p><p>Status: <b id=st>${o.status}</b></p>`
      + (who === 'Admin' ? '<button id=ap>Approve</button><button id=re>Reject</button>' : '');
    const move = async (status) => { await call('PATCH', `/api/orders/${o.id}`, {status}); st.textContent = status; say(`Order ${status.toLowerCase()}`); };
    if (who === 'Admin') { ap.onclick = () => move('Approved'); re.onclick = () => move('Rejected'); }
    return;
  }
  if (p === '/dealers') return dealers(m);
  if (p === '/orders') return orders(m);
  if (p === '/settings') { m.innerHTML = who === 'Admin' ? '<h1>Settings</h1><p>Company settings</p>' : '<h1>Settings</h1><p>Access denied</p>'; return; }
  if (p === '/reports') { m.innerHTML = '<h1>Reports</h1><p>Sales by dealer</p>'; return; }
  const {body} = await call('GET', '/api/summary');
  m.innerHTML = `<h1>Dashboard</h1><p>Dealers</p><p>${body.dealers}</p>`;
}
render();
</script></body></html>"""


class SampleSite:
    def __init__(self, port: int = 0):
        self.dealers = {i: {"id": i, "name": name, "email": "a@example.com", "city": city, "credit": 10}
                        for i, name, city in ((str(uuid4()), "Asha Traders", "Pune"), (str(uuid4()), "Best Farms", "Nashik"))}
        first = str(uuid4())
        self.orders = {first: {"id": first, "reference": "SO first", "dealer": "Asha Traders", "quantity": 2, "price": 5, "status": "Draft"}}
        self.writes: list[tuple[str, dict]] = []
        self.menu_extra = ""
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def send(self, body, status=200, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                url = urlparse(self.path)
                ask = {k: v[0] for k, v in parse_qs(url.query).items()}
                parts = url.path.strip("/").split("/")
                if url.path == "/api/summary":
                    return self.send({"dealers": len(site.dealers)})
                if parts[:2] == ["api", "dealers"]:
                    if len(parts) == 3:
                        return self.send(site.dealers[parts[2]])
                    want = ask.get("q", "").casefold()
                    return self.send([d for d in site.dealers.values() if want in d["name"].casefold() and ask.get("city") in ("All", d["city"])])
                if parts[:2] == ["api", "orders"]:
                    if len(parts) == 3:
                        return self.send(site.orders[parts[2]])
                    return self.send([o for o in site.orders.values() if ask.get("q", "").casefold() in o["reference"].casefold()])
                if url.path == "/export.csv":
                    return self.send(b"name\nAsha Traders\n", kind="text/csv")
                return self.send(PAGE.replace("Company settings", f"Company settings{site.menu_extra}").encode(), kind="text/html; charset=utf-8")

            def body(self):
                return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

            def do_POST(self):  # noqa: N802
                body = self.body()
                new_id = str(uuid4())
                if self.path == "/api/dealers":
                    credit = float(body.get("credit") or 0)
                    if not 0 <= credit <= 100000:
                        return self.send({"message": "Credit limit must be from 0 to 100000"}, 422)
                    if any(d["name"] == body["name"] for d in site.dealers.values()):
                        return self.send({"message": "A dealer with this name already exists"}, 409)
                    site.dealers[new_id] = {**body, "id": new_id}
                else:
                    site.orders[new_id] = {**body, "id": new_id, "quantity": float(body["quantity"]), "price": float(body["price"]), "status": "Draft"}
                site.writes.append((self.path, body))
                return self.send({"id": new_id}, 201)

            def do_PATCH(self):  # noqa: N802
                order = site.orders[self.path.rsplit("/", 1)[1]]
                order.update(self.body())
                site.writes.append((self.path, order))
                return self.send(order)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"

    def start(self) -> "SampleSite":
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def sample_document() -> bytes:
    from docx import Document
    doc = Document()
    doc.add_heading("Orders", 1)
    doc.add_paragraph("Dealers must exist before you can create an order.")
    rows = [("Step", "Action", "Who Does It", "Menu", "Done when"),
            ("1", "Create an order for a dealer", "Sales Executive", "Orders", "Draft"),
            ("2", "Approve the order", "Admin", "Orders", "Approved")]
    table = doc.add_table(rows=0, cols=5)
    for row in rows:
        for cell, value in zip(table.add_row().cells, row):
            cell.text = value
    doc.add_paragraph("Only the Admin can approve orders above 5000.")
    doc.add_paragraph("The order total is calculated as quantity multiplied by price.")
    doc.add_paragraph("The order quantity can be at most 500 units.")
    doc.add_paragraph("Orders are archived automatically if they stay in draft for a long time and then nobody will see them.")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


if __name__ == "__main__":
    site = SampleSite(int(sys.argv[1]) if len(sys.argv) > 1 else 8099)
    print(site.url, flush=True)
    site.server.serve_forever()
