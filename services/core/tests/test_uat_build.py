from __future__ import annotations

import copy
import time

import pytest
from uat_sample_site import SampleSite, sample_document

from app import uat_coverage, uat_discovery, uat_testing_api
from app import uat_generate as gen
from app.live_runner import LiveOutcome
from app.uat_testing_api import round_dir

ALL = ["screens", "flows", "logic", "access"]


def _start(client, pid, url, writes=True):
    env = next(e for e in client.get(f"/projects/{pid}").json()["environments"] if e["name"] == "QA")
    client.patch(f"/projects/{pid}/environments/{env['id']}", json={"base_url": url, "is_allowlisted": True, "allows_test_writes": writes})
    profile = client.get(f"/projects/{pid}/test-profile").json()
    client.put(f"/projects/{pid}/test-profile", json={**profile, "demo_sign_in_button": "Demo sign in"})
    root = f"/projects/{pid}/uat-testing"
    client.put(f"{root}/roles", json={"roles": [{"name": "Sales", "kind": "demo", "account": "Sales user"},
                                                {"name": "Admin", "kind": "demo", "account": "Admin user"}]})
    rnd = client.post(f"{root}/rounds", json={"title": "Build", "environment_id": env["id"]}).json()
    return f"{root}/rounds/{rnd['id']}"


def _finish(read, seconds=400):
    end = time.time() + seconds
    while time.time() < end:
        body = read()
        if body["status"] != "running":
            return body
        time.sleep(0.5)
    raise AssertionError("did not finish")


def _approve(client, base, wanted=lambda c: True):
    checks = [c for c in client.get(base).json()["checks"] if not c["approval_problem"] and c["approval_status"] == "draft" and wanted(c)]
    response = client.post(f"{base}/checks/approve", json={"confirm_data_changes": True,
                                                           "checks": [{"id": c["id"], "fingerprint": c["fingerprint"]} for c in checks]})
    assert response.status_code == 200, response.text
    return checks


@pytest.fixture
def site():
    sample = SampleSite().start()
    yield sample
    sample.stop()


def test_drafts_run_and_find_the_faults(client, created_project, site):
    pid = created_project["id"]
    base = _start(client, pid, site.url)
    assert client.post(f"{base}/build", json={"kinds": ["screens"]}).status_code == 409
    client.post(f"{base}/site-map", json={})
    assert _finish(lambda: client.get(f"{base}/site-map").json()["site_map"])["status"] == "finished"
    assert site.writes == []
    assert client.post(f"{base}/build", json={"kinds": ["flows"]}).status_code == 409
    source = client.post(f"/projects/{pid}/sources", files={"file": ("orders.docx", sample_document())}).json()
    client.post(f"{base}/plan", json={"source_id": source["id"]})

    # The document's access rule is offered, and nothing is a rule until a person saves it.
    access = client.get(f"{base}/access").json()
    rows = {r["key"]: r for r in access["rows"]}
    approve_row = next(r for r in access["rows"] if r["label"] == "Approve")
    assert {k: v["says"] for k, v in approve_row["roles"].items()} == {"Sales": "denied", "Admin": "allowed"}
    assert rows["screen:/reports"]["roles"]["Sales"]["seen"] is False and rows["screen:/reports"]["roles"]["Sales"]["rule"] == ""
    assert client.put(f"{base}/access", json={"rules": {"screen:/nowhere": {"Sales": "allowed"}}}).status_code == 422
    rules = {r["key"]: {role: "allowed" if cell["seen"] else "denied" for role, cell in r["roles"].items()} for r in access["rows"]}
    assert client.put(f"{base}/access", json={"rules": rules}).status_code == 200

    preview = client.post(f"{base}/build", json={"kinds": ALL, "preview": True}).json()
    assert preview["total"] > 20 and all(preview["kinds"].values()), preview["kinds"]
    assert client.get(base).json()["checks"] == []
    made = client.post(f"{base}/build", json={"kinds": ALL}).json()
    assert made["total"] == preview["total"]
    checks = client.get(base).json()["checks"]
    assert all(c["approval_status"] == "draft" for c in checks)
    assert any(c["definition"]["questions"] for c in checks), "a rule PIOS cannot test asks a person"
    assert client.post(f"{base}/build", json={"kinds": ALL}).json()["total"] == 0

    keys = ("flow:", "wrong:", "create:", "format:", "rule:", "linked:", "kept:", "deny:", "can:", "search:", "filter:")
    chosen = _approve(client, base, lambda c: c["definition"]["source_key"].startswith(keys))
    assert client.post(f"{base}/run", json={}).status_code == 202
    assert _finish(lambda: client.get(base).json())["status"] == "finished"
    done = {c["definition"]["source_key"]: client.get(f"{base}/checks/{c['id']}").json() for c in chosen}
    failed = {key for key, c in done.items() if c["run"]["status"] != "PASS"}
    logs = "\n\n".join(done[key]["run"]["log"] for key in failed)
    assert {key.split(":")[0] for key in failed} == {"format", "rule", "deny"} and len(failed) == 3, f"{failed}\n{logs}"
    flow = next(c for key, c in done.items() if key.startswith("flow:"))
    assert "Switch to Admin" in flow["definition"]["steps"] and any(s["role"] == "Admin" for s in flow["run"]["steps"])
    statuses = [o["status"] for o in site.orders.values() if o["reference"].startswith("QA-TEST-")]
    assert "Approved" in statuses and "Rejected" in statuses
    # Only records with the QA-TEST name were changed.
    assert all("QA-TEST" in str(body) for _path, body in site.writes)
    # The denied page was tried twice because it only reads, a failed save only once.
    assert next(c for key, c in done.items() if key.startswith("deny:") and key in failed)["run"]["first_try"]
    assert not next(c for key, c in done.items() if key.startswith("format:"))["run"].get("first_try")

    coverage = client.get(f"{base}/site-coverage").json()
    states = {i["id"]: i for i in coverage["plan"]}
    assert states["T-001"]["state"] == states["T-002"]["state"] == states["D-001"]["state"] == "tested"
    dealers = next(m for m in coverage["site"]["modules"] if m["module"] == "Dealers")
    assert dealers["fields_tested"] >= 4 and dealers["screens_tested"] >= 1
    reports = {r["key"]: r for r in client.get(f"{base}/access").json()["rows"]}["screen:/reports"]["roles"]["Sales"]
    assert reports["rule"] == "denied" and reports["check"]["result"] == "review"

    # A second look after the site changed.
    assert client.get(f"{base}/site-map/changes").json() == {"changes": None}
    copied = client.post(f"{base}/copy").json()
    again = f"/projects/{pid}/uat-testing/rounds/{copied['id']}"
    assert copied["retest_of"] and client.get(f"{again}/access").json()["rows"][0]["roles"]["Sales"]["rule"] == "allowed"
    site.menu_extra = "</p><button>Export</button><p>"
    client.post(f"{again}/site-map", json={"roles": ["Admin"]})
    _finish(lambda: client.get(f"{again}/site-map").json()["site_map"])
    changes = client.get(f"{again}/site-map/changes").json()["changes"]
    assert [(c["key"], c["change"], c["details"]) for c in changes if c["change"] != "new"] == [("/settings", "changed", ["New actions: Export"])], changes


def test_rebuilding_keeps_what_a_person_touched(client, created_project, monkeypatch):
    pid = created_project["id"]
    base = _start(client, pid, "http://127.0.0.1:9/", writes=False)
    state = {"ended": "finished", "queue": [], "screens": [
        {"key": f"/{n}", "path": f"/{n}", "title": n.title(), "heading": n.title(), "menu": [n.title()], "via": "menu", "kind": "page"} for n in ("a", "b", "c", "d")]}

    def fake(_run, state_file, *_rest):
        uat_discovery.write_json(state_file, state)
        return state

    monkeypatch.setattr(uat_discovery, "map_role", fake)
    client.post(f"{base}/site-map", json={"roles": ["Sales"]})
    _finish(lambda: client.get(f"{base}/site-map").json()["site_map"], 20)
    time.sleep(0.3)
    body = {"kinds": ["screens"], "depth": "essential"}
    assert client.post(f"{base}/build", json=body).status_code == 200
    checks = client.get(base).json()["checks"]
    nav = [c for c in checks if c["definition"]["source_key"].startswith("nav:")]
    assert len(nav) == 4
    approved, edited, plain = nav[0], nav[1], nav[2]
    _approve(client, base, lambda c: c["id"] == approved["id"])
    changed = {k: edited["definition"][k] for k in ("title", "module", "role", "type", "expected", "source_key", "covers")}
    client.put(f"{base}/checks/{edited['id']}", json={**changed, "steps": edited["definition"]["steps"] + "\nExpect My own line"})
    for screen in state["screens"]:
        screen["heading"] = screen["title"] = screen["title"] + " page"
    client.post(f"{base}/site-map", json={"roles": ["Sales"]})
    _finish(lambda: client.get(f"{base}/site-map").json()["site_map"], 20)
    time.sleep(0.3)
    result = client.post(f"{base}/build", json=body).json()
    after = {c["definition"]["source_key"]: c for c in client.get(base).json()["checks"] if c["definition"]["source_key"].startswith("nav:")}
    assert len(after) == 4 and result["removed"] >= 2
    assert after[approved["definition"]["source_key"]]["id"] == approved["id"] and after[approved["definition"]["source_key"]]["approval_status"] == "approved"
    assert "My own line" in after[edited["definition"]["source_key"]]["definition"]["steps"]
    assert "Must show C page" in after[plain["definition"]["source_key"]]["definition"]["steps"]

    # A check that only reads is tried again once, and passes with a note.
    tries = []

    def flaky(*_args, **_kwargs):
        tries.append(1)
        ok = len(tries) > 1
        return LiveOutcome("PASS" if ok else "FAIL", "log", [], None, [{"index": 1, "name": "A", "path": "/a", "status": "PASS" if ok else "FAIL",
                                                                       "error": None, "checks": [{"label": "Shows A", "result": "PASS" if ok else "FAIL"}]}])

    monkeypatch.setattr(uat_testing_api, "run_live_plan", flaky)
    assert client.post(f"{base}/run", json={}).status_code == 202
    _finish(lambda: client.get(base).json(), 60)
    done = client.get(f"{base}/checks/{approved['id']}").json()
    assert len(tries) == 2 and done["review"]["result"] == "pass" and done["review"]["actual"].startswith("Passed on the second try")
    assert done["run"]["signals"][0] == "Passed only on the second try"

    retest = client.post(f"{base}/copy").json()
    again = f"/projects/{pid}/uat-testing/rounds/{retest['id']}"
    assert client.post(f"{again}/run", json={}).status_code == 202
    _finish(lambda: client.get(again).json(), 60)
    other = client.get(f"{again}/compare-round/{retest['retest_of']}")
    assert other.status_code == 200 and other.json()["against"] == "Build" and other.json()["new_failures"] == []
    assert round_dir(pid, retest["id"]).is_dir()


def _form(**extra):
    fields = [{"label": "Name", "type": "text", "required": True}, {"label": "Email", "type": "email", "required": True}]
    return {"opener": "New dealer", "kind": "dialog", "title": "New dealer", "buttons": ["Cancel", "Save"], "fields": fields, **extra}


def _states(form):
    return {"Sales": {"ended": "finished", "screens": [{"key": "/dealers", "path": "/dealers", "title": "Dealers", "menu": ["Dealers"], "via": "menu", "kind": "list",
                                                        "lists": [{"columns": ["Name"], "rows": 2}], "forms": [form], "actions": [{"label": "New dealer"}]}]}}


def test_generator_skips_what_it_cannot_do_safely():
    form = _form()
    made = gen.Builder(_states(form), None).build(["screens"])
    assert "create:/dealers#New dealer" in made.keys and made.skipped == []
    unsafe = (
        (_form(fields=[{"label": "Amount", "type": "number", "required": True}]), "QA-TEST name"),
        (_form(fields=[*form["fields"], {"label": "Scan", "type": "file", "required": True}]), "cannot choose"),
        (_form(buttons=["Cancel"]), "Save button"),
        (_form(kind="immediate", fields=[]), "straight away"),
    )
    for broken, reason in unsafe:
        made = gen.Builder(_states(broken), None).build(["screens"])
        assert not any(d["writes"] for d in made.out) and reason in made.skipped[0]["why"], (reason, made.skipped)
    assert gen.Builder(_states(form), None).build(["access"]).out == []
    denied = gen.Builder(_states(form), None, rules={"screen:/dealers": {"Sales": "denied"}}).build(["access"])
    assert [d["raw"]["access"] for d in denied.out] == ["denied"]


def test_map_changes_and_keys():
    assert uat_coverage.key_of("/orders/101?page=2&tab=open#x") == "/orders/:id?tab=open"
    assert uat_coverage.key_of("/orders/") == "/orders" and uat_coverage.key_of("/") == "/"
    before, after = _states(_form()), copy.deepcopy(_states(_form()))
    screen = after["Sales"]["screens"][0]
    screen["forms"][0]["fields"][1]["required"] = False
    after["Sales"]["screens"].append({"key": "/new", "path": "/new", "title": "New"})
    before["Sales"]["screens"].append({"key": "/old", "path": "/old", "title": "Old"})
    checks = [{"ref": "UAT-001", "definition": {"covers": ["screen:/dealers"]}}]
    changes = {c["key"]: c for c in uat_coverage.map_changes(before, after, checks)}
    assert changes["/dealers"]["details"] == ["New fields: New dealer: Email (email)", "Missing fields: New dealer: Email (email, required)"]
    assert changes["/dealers"]["checks"] == ["UAT-001"] and changes["/new"]["change"] == "new" and changes["/old"]["change"] == "missing"
    after["Sales"]["ended"] = "paused"
    assert "/old" not in {c["key"] for c in uat_coverage.map_changes(before, after, checks)}
