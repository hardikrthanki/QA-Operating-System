from __future__ import annotations

from app.live_runner import parse_plan
from app.usability import review_usability


def _plan(*writes: bool):
    return parse_plan({"mode": "full", "steps": [
        {"name": f"S{i + 1}", "path": f"/p{i + 1}", "writes_data": flag} for i, flag in enumerate(writes)
    ]})


def _step(index, path, checks=(), status="PASS", **extra):
    return {"index": index, "name": f"S{index}", "path": path, "status": status, "duration_ms": 1000,
            "load_ms": 500, "opened_path": path, "checks": list(checks), **extra}


def _fill(label, value, previous=None, kind="Fill"):
    verb = "entered" if kind == "Fill" else "selected"
    return {"label": f'{kind} "{label}"', "result": "PASS", "detail": f'{verb} "{value}"', "previous": previous}


def test_repeated_entry_is_observed_only_when_the_app_did_not_keep_the_value():
    steps = [
        _step(1, "/portfolio", [_fill("Portfolio", "Growth", kind="Select")]),
        _step(2, "/trade", [_fill("Portfolio", "Growth", previous="Choose…", kind="Select")]),
    ]
    review = review_usability(_plan(False, False), steps)
    observed = [item for item in review["findings"] if item["kind"] == "observed"]
    assert len(observed) == 1 and observed[0]["title"] == 'Potential friction: "Portfolio" entered twice'
    assert observed[0]["steps"] == [1, 2] and 'held "Choose…"' in observed[0]["evidence"]

    kept = [_step(1, "/portfolio", [_fill("Portfolio", "Growth", kind="Select")]),
            _step(2, "/trade", [_fill("Portfolio", "Growth", previous="Growth", kind="Select")])]
    assert review_usability(_plan(False, False), kept)["findings"] == []


def test_confirmation_fields_are_never_reported_as_friction():
    steps = [_step(1, "/a", [_fill("Quantity", "50")]), _step(2, "/b", [_fill("Confirm quantity", "50"), _fill("Quantity", "50", previous="")])]
    titles = [item["title"] for item in review_usability(_plan(False, False), steps)["findings"]]
    assert titles == ['Potential friction: "Quantity" entered twice']
    assert any("never suggests removing a confirmation" in line for line in review_usability(_plan(False, False), steps)["boundaries"])


def test_backtrack_slow_screen_redirect_and_missing_control_are_observed_from_run_evidence():
    steps = [
        _step(1, "/orders", [_fill("Search", "x")]),
        _step(2, "/positions", opened_path="/login?next=/positions"),
        _step(3, "/orders", [_fill("Search", "y")], load_ms=9000),
        _step(4, "/help", status="FAIL", error='Error: No button named "Submit order" was found'),
    ]
    review = review_usability(_plan(False, False, False, False), steps)
    titles = {item["title"]: item for item in review["findings"]}
    assert "Potential friction: the path returns to /orders" in titles
    assert "Opening /positions showed /login instead" in titles
    assert titles["Slow screen: S3 took 9.0 s to be ready"]["impact"] == "high"
    assert 'Not found by name: "Submit order"' in titles
    assert all(item["kind"] == "observed" for item in review["findings"])
    assert [entry["friction"] for entry in review["journey"]] == [False, True, True, True]


def test_link_after_save_is_a_labelled_suggestion_and_summary_counts_effort():
    steps = [
        _step(1, "/trade", [{"label": 'Click "Place order"', "result": "PASS", "detail": "clicked"}, _fill("Quantity", "5")]),
        _step(2, "/positions"),
        {"index": 3, "name": "S3", "path": "/p3", "status": "BLOCKED", "checks": [], "error": "Not run: stopped by user"},
    ]
    review = review_usability(_plan(True, False, False), steps)
    suggestion = review["findings"][0]
    assert suggestion["kind"] == "suggestion" and "did not show that users are confused" in suggestion["caution"]
    summary = review["summary"]
    assert (summary["actions"], summary["screens"], summary["steps_not_run"], summary["suggestions"], summary["observed"]) == (2, 2, 1, 1, 0)
