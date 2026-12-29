from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from pydantic import ValidationError

from app.explorer import ExploreConfig, run_exploration
from app.screen_planner import affected_modules, default_test_type, parse_module_links, plan_for_screen
from test_agents import _make_project

NAV = (
    "<nav><a href='/zones'>Zones</a> "
    "<button aria-haspopup='menu' aria-label='Masters submenu' onclick=\"document.getElementById('m').hidden=!document.getElementById('m').hidden\">Masters</button>"
    "<div role='menu' id='m' hidden>"
    "<div role='menuitem' tabindex='-1' onclick=\"location.href='/states'\">States</div>"
    "<div role='menuitem' tabindex='-1' onclick=\"location.href='/logout'\">Log out</div>"
    "</div></nav>"
    "<script>document.addEventListener('keydown', e => { if (e.key === 'Escape') document.getElementById('m').hidden = true; });</script>"
)


def _page(title: str, main: str) -> bytes:
    return f"<!doctype html><html><head><title>{title}</title></head><body>{NAV}<main>{main}</main></body></html>".encode()


PAGES = {
    "/": _page("Home", "<h1>Home</h1><p>Welcome</p>"),
    "/zones": _page("Zones", (
        "<h1>Zones</h1><p>3 branchs</p><p id='row'>West zone</p><p id='none' hidden>No zones found</p>"
        "<input placeholder='Search zones' oninput=\"const hit='west zone'.includes(this.value.toLowerCase());"
        "document.getElementById('row').hidden=!hit;document.getElementById('none').hidden=hit\">"
        "<a href='/broken'>Broken report</a>"
        "<button onclick=\"document.getElementById('d').hidden=false\">New zone</button>"
        "<div role='dialog' id='d' hidden><input aria-label='Name'>"
        "<button onclick=\"fetch('/zones', {method: 'POST', body: '{}'}).catch(() => {})\">Create</button>"
        "<button onclick=\"document.getElementById('d').hidden=true\">Cancel</button></div>"
    )),
    "/states": _page("States", (
        "<h1>States</h1><p>No states yet</p><input placeholder='Search states'>"
        "<script>fetch('/api/fail').catch(() => {});</script>"
    )),
    "/broken": _page("Broken", "<h1>Something went wrong.</h1>"),
}
POSTS: list[str] = []
LOGOUTS: list[str] = []


class _Site(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server naming
        if self.path == "/logout":
            LOGOUTS.append(self.path)
        if self.path == "/api/fail":
            body, status = b"{}", 500
        elif self.path in PAGES:
            body, status = PAGES[self.path], 200
        else:
            body, status = b"not found", 404
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        POSTS.append(self.path)
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture()
def site():
    POSTS.clear()
    LOGOUTS.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_config_rejects_off_site_paths_and_mixed_sign_in():
    with pytest.raises(ValidationError):
        ExploreConfig(start_path="https://evil.example/")
    with pytest.raises(ValidationError):
        ExploreConfig(seed_paths=["//evil.example/x"])
    with pytest.raises(ValidationError):
        ExploreConfig(login_role="ADMIN", demo_account="9999000003")
    with pytest.raises(ValidationError):
        ExploreConfig(max_minutes=30)
    with pytest.raises(ValidationError):
        ExploreConfig(checks=["fuzzing"])


def test_explorer_discovers_screens_and_reports_problems_without_writing(tmp_path, site):
    outcome = run_exploration(tmp_path / "run", site, "QA", ExploreConfig(max_screens=10, max_minutes=2), {})
    assert outcome.status == "COMPLETED", outcome.report_md
    visited = [screen["path"] for screen in outcome.screens]
    assert {"/", "/zones", "/states", "/broken"} <= set(visited), visited
    assert "/logout" not in visited and LOGOUTS == []

    titles = [item["title"] for item in outcome.findings]
    assert 'Possible label typo: "branchs"' in titles
    assert any(title.startswith("Screen shows an error message") for title in titles)
    assert "Server errors (5xx) while loading the screen" in titles
    assert "Empty form is sent to the server without checking required fields" in titles
    assert 'Search with no matches shows no "no results" message' in titles
    by_title = {item["title"]: item for item in outcome.findings}
    assert by_title['Search with no matches shows no "no results" message']["path"] == "/states"
    assert by_title["Empty form is sent to the server without checking required fields"]["screenshot"] == "shot-2-form.png"

    # The zones search shows a "no results" message, so it passes; the empty-form POST was blocked.
    assert 'A "no results" message appeared' in outcome.report_md
    assert "| What I did | What should happen | What happened | Result |" in outcome.report_md
    assert "Masters submenu" in outcome.report_md
    assert POSTS == []
    assert (tmp_path / "run" / "shot-1.png").stat().st_size > 1000

    # Screen-driven checks: every finding has a test type, site headers are checked, forms are probed.
    types = {item["title"]: item["test_type"] for item in outcome.findings}
    assert types["Missing Content-Security-Policy header"] == "Security"
    assert types['Possible label typo: "branchs"'] == "Usability"
    assert types["Empty form is sent to the server without checking required fields"] == "Data validation"
    zones = next(screen for screen in outcome.screens if screen["path"] == "/zones")
    assert zones["form"]["fields"][0]["label"] == "Name"
    assert any(row["action"] == 'Typed 300 characters into "Name"' for row in zones["rows"])
    assert any(row["test_type"] == "Security" and "script snippet" in row["action"] and row["result"] == "Pass" for row in zones["rows"])
    plan_types = {item["type"] for item in zones["plan"]["test_types"]}
    assert {"Functional", "Search", "Data validation", "Create / edit (CRUD)", "Accessibility", "Responsive", "Performance"} <= plan_types
    assert zones["plan"]["module"] == "Geo Locations"
    assert {"Performance", "Accessibility", "Responsive"} <= set(outcome.stats["by_type"])
    assert (tmp_path / "run" / "shot-2-mobile.png").is_file()
    assert "## Results by test type" in outcome.report_md and "Test plan:" in outcome.report_md


def test_module_links_and_screen_plan():
    links = parse_module_links([
        "Organisation: needs Geo Locations first",
        "Users and Roles: needs Organisation first",
        "Sales Targets: needs Organisation first; feeds Organisation, Dealers, Collections",
        "Customers: needs Enable direct-sale roles in Customers… first; feeds Orders and Dispatch, Collections",
        "Refunds: depends on the payment",
    ])
    assert links["Organisation"] == {"needs": ["Geo Locations"], "feeds": []}
    assert links["Customers"] == {"needs": [], "feeds": ["Orders and Dispatch", "Collections"]}
    assert "Refunds" not in links
    assert affected_modules("Organisation", links) == ["Users and Roles", "Sales Targets"]

    screen = {
        "path": "/organisation/branches", "heading": "Branches", "via": "Menu People → Organisation",
        "profile": {"has_new": True, "has_import": True, "has_status_toggle": True, "has_pagination": True, "filters": 2},
        "form": {"button": "New branch", "fields": [
            {"label": "Branch name *", "required": True}, {"label": "State", "options": ["Gujarat"]}, {"label": "District", "options": []},
        ]},
    }
    plan = plan_for_screen(screen, links, {"security", "accessibility"})
    assert plan["module"] == "Organisation"
    assert plan["needs"] == ["Geo Locations"]
    assert [link["field"] for link in plan["field_links"]] == ["State", "District"]
    assert plan["affected"] == ["Users and Roles", "Sales Targets"]
    kinds = [item["type"] for item in plan["test_types"]]
    for expected in ["File import", "State transition", "Pagination", "Filter", "Integration / dependency", "Cross-module impact", "Security", "Accessibility"]:
        assert expected in kinds
    assert "Responsive" not in kinds
    zones = plan_for_screen({"path": "/organisation/masters/zones", "heading": "Zones"}, links, set())
    assert zones["module"] == "Geo Locations" and zones["affected"] == ["Organisation"]
    assert default_test_type({"action": "Opened \"New\" and tried to save the empty form"}) == "Data validation"


def test_explorer_endpoint_files_tagged_findings_once_and_serves_report(client, site):
    project_id = _make_project(client, "Explorer Endpoint")
    qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
    assert client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={"base_url": site + "/", "is_allowlisted": True}).status_code == 200

    run = client.post(f"/projects/{project_id}/agents/explorer/run", json={"environment_id": qa["id"], "max_screens": 10, "max_minutes": 2})
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["status"] == "COMPLETED" and body["findings_created"] >= 5

    findings = client.get(f"/projects/{project_id}/agent-findings?kind=exploratory").json()
    assert len(findings) == body["findings_created"]
    assert all(item["title"].startswith("[EXPLORE]") and item["approval_status"] == "pending" for item in findings)

    report = client.get(body["report_url"])
    assert report.status_code == 200 and "What I did" in report.text
    image = client.get(f"/projects/{project_id}/explore/{body['run_id']}/files/shot-1.png")
    assert image.status_code == 200 and image.headers["content-type"].startswith("image/png")
    docx = client.get(body["report_docx_url"])
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    assert "wordprocessingml" in docx.headers["content-type"]
    assert client.get(f"/projects/{project_id}/explore/{body['run_id']}/files/report.md").status_code == 404
    assert client.get(f"/projects/{project_id}/explore/not-a-run/report").status_code == 404

    again = client.post(f"/projects/{project_id}/agents/explorer/run", json={"environment_id": qa["id"], "max_screens": 10, "max_minutes": 2})
    assert again.status_code == 200 and again.json()["findings_created"] == 0
    runs = client.get(f"/projects/{project_id}/agent-runs").json()
    assert sum(1 for item in runs if item["agent_name"] == "explorer_agent") == 2


def test_explorer_endpoint_refuses_production_and_is_registered(client):
    assert any(item["key"] == "explorer" and item["status"] == "ready" for item in client.get("/agents").json())
    project_id = _make_project(client, "Explorer Guards")
    prod = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "Prod")
    response = client.post(f"/projects/{project_id}/agents/explorer/run", json={"environment_id": prod["id"]})
    assert response.status_code == 403 and "Production" in response.json()["detail"]
    bad = client.post(f"/projects/{project_id}/agents/explorer/run", json={"environment_id": prod["id"], "max_minutes": 30})
    assert bad.status_code == 422


def test_explorer_refuses_a_second_run_while_one_is_active(client, tmp_path):
    import app.main as main_module

    project_id = _make_project(client, "Explorer Lock")
    qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
    assert client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={"base_url": "http://127.0.0.1:9/", "is_allowlisted": True}).status_code == 200
    main_module.RUNS.start(project_id, "explore", tmp_path)
    try:
        response = client.post(f"/projects/{project_id}/agents/explorer/run", json={"environment_id": qa["id"], "max_screens": 1, "max_minutes": 1})
        assert response.status_code == 409 and "already running" in response.json()["detail"]
        assert client.get(f"/projects/{project_id}/explore/config").json()["running"] is True
        status = client.get(f"/projects/{project_id}/runs").json()
        assert status["explore"]["running"] is True and status["live"]["running"] is False
        assert client.post(f"/projects/{project_id}/agents/explorer/stop").json() == {"stopping": True}
        assert (tmp_path / "stop.flag").is_file()
        assert client.get(f"/projects/{project_id}/runs").json()["explore"]["stop_requested"] is True
    finally:
        main_module.RUNS.finish(project_id, "explore", "stopped", "test")
    after = client.get(f"/projects/{project_id}/runs").json()["explore"]
    assert after["running"] is False and after["last"]["ended"] == "stopped" and after["last"]["stop_requested_at"]
    assert client.post(f"/projects/{project_id}/agents/explorer/stop").json() == {"stopping": False}
    explore_root = main_module.PROJECTS_ROOT / project_id / "explore"
    assert not explore_root.exists() or not any(explore_root.iterdir())


def test_explorer_config_can_be_saved_and_loaded(client):
    project_id = _make_project(client, "Explorer Config")
    qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
    initial = client.get(f"/projects/{project_id}/explore/config")
    assert initial.status_code == 200 and initial.json()["demo_account"] is None

    saved = client.put(
        f"/projects/{project_id}/explore/config",
        json={"environment_id": qa["id"], "demo_account": "9999000003", "start_path": "/zones", "max_screens": 20, "max_minutes": 6},
    )
    assert saved.status_code == 200, saved.text
    loaded = client.get(f"/projects/{project_id}/explore/config").json()
    assert loaded["environment_id"] == qa["id"]
    assert loaded["demo_account"] == "9999000003"
    assert loaded["start_path"] == "/zones"
    assert loaded["max_screens"] == 20

