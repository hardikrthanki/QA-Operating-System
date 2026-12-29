from __future__ import annotations

import pytest

from app.live_runner import LivePlanError, parse_plan, run_live_plan
from app.project_profile import MissingValue, ProfileError, TestProfile, evaluate_formula, formula_names, parse_profile
from test_agents import _make_project, _seed_approved_case
from test_live_runner import EXTRA_PAGES, POSTS, _posting_page, _serve, _url

LONG_CALL = "max(underlying - strike, 0) * multiplier * qty - premium * multiplier * qty - fees"
TRADE = {"underlying": 110, "strike": 100, "premium": 2.5, "multiplier": 100, "qty": 2, "fees": 1.5}
RULES = [
    {"name": "net_pnl", "formula": LONG_CALL, "source": "Options P&L spec §3.2", "tolerance": 0.01},
    {"name": "gross_payoff", "formula": "max(underlying - strike, 0) * multiplier * qty", "source": "Options P&L spec §3.1"},
    {"name": "unconfirmed_pnl", "formula": LONG_CALL},
    {"name": "needs_rate", "formula": "premium * fx_rate", "source": "FX spec §1"},
]


def test_formulas_allow_business_arithmetic_only():
    assert formula_names(LONG_CALL) == ["underlying", "strike", "multiplier", "qty", "premium", "fees"]
    assert evaluate_formula(LONG_CALL, TRADE) == pytest.approx(1498.5)
    assert evaluate_formula("0 if qty == 0 else round(premium * qty, 1)", {"qty": 3, "premium": 1.25}) == 3.8
    assert evaluate_formula("abs(pnl) <= limit and not blocked", {"pnl": -40, "limit": 50, "blocked": False}) is True
    assert evaluate_formula("premium * qty", {"premium": "1,250.50", "qty": 2}) == pytest.approx(2501)
    with pytest.raises(MissingValue) as missing:
        evaluate_formula(LONG_CALL, {**TRADE, "fees": None})
    assert missing.value.name == "fees"
    for bad in ["__import__('os')", "trade.price", "price ** 2", "'text'", "open(1)", "lambda: 1", "[1, 2]",
                "max(x, key=y)", "Price * 2", "x[0]", "price;1"]:
        with pytest.raises(ProfileError):
            formula_names(bad)
    with pytest.raises(ProfileError, match="divides by zero"):
        evaluate_formula("a / b", {"a": 1, "b": 0})


def test_profile_validates_hosts_texts_and_rules():
    profile = parse_profile({
        "api_origin": "https://api.example.com/",
        "sandbox_origins": ["https://sandbox.payments.example/", "https://sandbox.payments.example", " "],
        "error_texts": ["Save failed", "Save failed", " "],
        "demo_sign_in_button": "  Try a demo account ",
        "modules": ["Orders", "Billing"],
        "rules": RULES,
    })
    assert profile.api_origin == "https://api.example.com"
    assert profile.sandbox_origins == ["https://sandbox.payments.example"]
    assert profile.error_texts == ["Save failed"]
    assert profile.demo_sign_in_button == "Try a demo account"
    assert profile.rule("net_pnl").tolerance == 0.01 and profile.rule("missing") is None

    for bad, message in [
        ({"sandbox_origins": ["http://sandbox.example"]}, "https"),
        ({"sandbox_origins": ["https://sandbox.example/pay"]}, "scheme and host"),
        ({"rules": [{"name": "x", "formula": "__import__('os')"}]}, "rules.0.formula"),
        ({"rules": [{"name": "Net PnL", "formula": "1"}]}, "lowercase"),
        ({"rules": [{"name": "a", "formula": "1"}, {"name": "a", "formula": "2"}]}, "unique"),
    ]:
        with pytest.raises(ProfileError, match=message):
            parse_profile(bad)

    with pytest.raises(LivePlanError):
        parse_plan({"inputs": {"Bad Name": 1}, "steps": [{"name": "x", "path": "/"}]})
    with pytest.raises(LivePlanError, match="matches_rule"):
        parse_plan({"steps": [{"name": "x", "path": "/", "actions": [
            {"type": "compare", "checks": [{"field": "pnl", "op": "matches_rule"}]}]}]})


def _pnl_plan(*steps: dict) -> dict:
    return {"inputs": {key: value for key, value in TRADE.items() if key != "underlying"}, "steps": [
        {"name": "Position", "path": "/pnl", "actions": [
            {"type": "capture_text", "pattern": r"Underlying: (\S+)", "save_as": "underlying"},
            {"type": "capture_text", "pattern": r"Net P&L: (\S+)", "save_as": "shown_pnl"},
        ]},
        *steps,
    ]}


def _compare(name: str, field: str, rule: str) -> dict:
    return {"name": name, "path": "/pnl", "actions": [{"type": "compare", "checks": [{"field": field, "op": "matches_rule", "value": rule}]}]}


def test_rule_checks_report_expected_actual_evidence_and_never_guess(tmp_path):
    EXTRA_PAGES["/pnl"] = "<!doctype html><html><body><h1>Position</h1><p>Underlying: 110</p><p>Net P&amp;L: ₹1,498.50</p></body></html>".encode()
    server = _serve()
    try:
        profile = TestProfile.model_validate({"rules": RULES})
        mixed = parse_plan(_pnl_plan(
            _compare("Net P&L", "shown_pnl", "net_pnl"),
            _compare("Wrong figure", "shown_pnl", "gross_payoff"),
            _compare("Unsourced rule", "shown_pnl", "unconfirmed_pnl"),
            _compare("Unknown rule", "shown_pnl", "fee_schedule"),
            _compare("Missing input", "shown_pnl", "needs_rate"),
        ))
        outcome = run_live_plan(tmp_path / "mixed", _url(server), "QA", mixed, {}, profile)
        undefined = run_live_plan(tmp_path / "undefined", _url(server), "QA",
                                  parse_plan(_pnl_plan(_compare("Net P&L", "shown_pnl", "net_pnl"), _compare("Unknown rule", "shown_pnl", "fee_schedule"))),
                                  {}, profile)
    finally:
        EXTRA_PAGES.pop("/pnl", None)
        server.shutdown()
        server.server_close()

    logs = outcome.logs
    assert "Scenario inputs: strike = 100, premium = 2.5" in logs, logs
    assert "Screen 2: Net P&L (/pnl) — PASS" in logs, logs
    assert ("[PASS] Compare: shown_pnl matches rule net_pnl — expected 1498.5 (±0.01) · actual 1498.5 · rule net_pnl = "
            f"{LONG_CALL}; source: Options P&L spec §3.2; using underlying=110, strike=100") in logs
    assert "Screen 3: Wrong figure (/pnl) — FAIL" in logs
    assert "[FAIL] Compare: shown_pnl matches rule gross_payoff — expected 2000 · actual 1498.5" in logs
    assert "Screen 4: Unsourced rule (/pnl) — NEEDS EXPECTATION" in logs
    assert "[NEEDS EXPECTATION] Compare: shown_pnl matches rule unconfirmed_pnl — Rule 'unconfirmed_pnl' has no source reference" in logs
    assert "No rule named 'fee_schedule' in the project's test profile" in logs
    assert "Value 'fx_rate' needed by rule 'needs_rate' was not given" in logs
    assert "Checks that need a defined expectation (not counted as passed): 3" in logs
    assert outcome.status == "FAIL"
    # Passing checks plus a missing expectation must not add up to a PASS.
    assert undefined.status == "NOT_VERIFIED", undefined.logs
    assert "Result: NOT_VERIFIED" in undefined.logs
    assert "Screen 2: Net P&L (/pnl) — PASS" in undefined.logs


def test_sandbox_hosts_approved_in_the_profile_may_receive_test_writes(tmp_path):
    POSTS.clear()
    server = _serve()
    EXTRA_PAGES["/pay"] = _posting_page("Checkout", f"http://localhost:{server.server_port}/sandbox-charge")
    try:
        plan = parse_plan({"mode": "full", "steps": [
            {"name": "Read only", "path": "/pay", "expect_text": ["Checkout"]},
            {"name": "Pay", "path": "/pay", "writes_data": True, "expect_text": ["Checkout"]},
        ]})
        profile = TestProfile(sandbox_origins=[f"http://localhost:{server.server_port}"])
        unapproved = run_live_plan(tmp_path / "none", _url(server), "QA", plan, {})
        approved_posts_before = len(POSTS)
        approved = run_live_plan(tmp_path / "ok", _url(server), "QA", plan, {}, profile)
    finally:
        EXTRA_PAGES.pop("/pay", None)
        server.shutdown()
        server.server_close()

    assert approved_posts_before == 0, unapproved.logs
    assert f"Approved sandbox hosts (writes allowed in write steps): http://localhost:{server.server_port}" in approved.logs
    # Only the write step reaches the sandbox; the read-only step is still blocked.
    assert POSTS == ["/sandbox-charge"], approved.logs


def test_test_profile_api_saves_validates_and_drives_live_runs(client):
    server = _serve()
    try:
        project_id = _make_project(client, "Profile Project")
        assert client.get(f"/projects/{project_id}/test-profile").json()["rules"] == []
        bad = client.put(f"/projects/{project_id}/test-profile", json={"rules": [{"name": "x", "formula": "open('f')"}]})
        assert bad.status_code == 422 and "rules.0.formula" in bad.json()["detail"]

        _req_id, case_id = _seed_approved_case(project_id)
        qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
        assert client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={"base_url": _url(server) + "/", "is_allowlisted": True}).status_code == 200
        plan = {"demo_account": "9999000003", "steps": [{"name": "Dashboard", "path": "/home", "expect_text": ["Dashboard"]}]}
        assert client.patch(f"/projects/{project_id}/test-cases/{case_id}", json={"live_plan": plan, "approval_status": "approved"}).status_code == 200
        run = lambda: client.post(f"/projects/{project_id}/live-run", json={"environment_id": qa["id"], "test_case_ids": [case_id]}).json()[0]

        assert run()["status"] == "BLOCKED"
        saved = client.put(f"/projects/{project_id}/test-profile", json={"demo_sign_in_button": "Sign in with a demo account", "rules": RULES})
        assert saved.status_code == 200 and saved.json()["rules"][0]["name"] == "net_pnl"
        assert client.get(f"/projects/{project_id}/test-profile").json()["demo_sign_in_button"] == "Sign in with a demo account"
        execution = run()
        assert execution["status"] == "PASS", execution["logs"]
    finally:
        server.shutdown()
        server.server_close()


def test_request_paths_must_be_same_site_paths_without_queries():
    profile = TestProfile.model_validate({"read_requests": ["/get-installations"], "ignored_requests": ["/cdn-cgi/rum"]})
    assert profile.read_requests == ["/get-installations"]
    for bad in ["https://other.example/x", "//other.example/x", "/search?q=1", "get-installations"]:
        with pytest.raises(ValueError):
            TestProfile.model_validate({"read_requests": [bad]})


def test_request_rules_endpoint_classifies_moves_and_clears_paths(client):
    project_id = _make_project(client, "Request Rules Project")
    url = f"/projects/{project_id}/test-profile/request-rules"
    read = client.post(url, json={"request": "POST /get-installations?draw=3", "decision": "read"})
    assert read.status_code == 200 and read.json()["read_requests"] == ["/get-installations"]
    # Marking the same path the other way moves it; it is never in both lists.
    moved = client.post(url, json={"request": "/get-installations", "decision": "ignore"}).json()
    assert moved["read_requests"] == [] and moved["ignored_requests"] == ["/get-installations"]
    cleared = client.post(url, json={"request": "/get-installations", "decision": "clear"}).json()
    assert cleared["read_requests"] == [] and cleared["ignored_requests"] == []
    assert client.post(url, json={"request": "/x", "decision": "allow_all"}).status_code == 422
    assert client.post(url, json={"request": "https://other.example/x", "decision": "read"}).status_code == 422
    assert client.get(f"/projects/{project_id}/test-profile").json()["read_requests"] == []
