from __future__ import annotations

import os
import sys
import time

import pytest

from app.live_runner import parse_plan, run_live_plan
from app.project_profile import TestProfile
from app.run_control import AlreadyRunning, RunRegistry, run_process
from test_agents import _make_project, _seed_approved_case
from test_live_runner import _serve, _url

WATCHES_FLAG = "import os, time\nwhile not os.path.exists('stop.flag'):\n    time.sleep(0.1)\nprint('clean stop')\n"
IGNORES_FLAG = "import time\nwhile True:\n    time.sleep(0.1)\n"


def _after(seconds: float):
    start = time.monotonic()
    return lambda: time.monotonic() - start > seconds


def test_stop_is_graceful_first_then_forced(tmp_path):
    env = os.environ.copy()
    clean = run_process([sys.executable, "-c", WATCHES_FLAG], tmp_path, env, timeout=30, should_stop=_after(0.5), grace=10)
    assert clean.ended == "stopped" and "clean stop" in clean.stdout

    (tmp_path / "stop.flag").unlink()
    started = time.monotonic()
    forced = run_process([sys.executable, "-c", IGNORES_FLAG], tmp_path, env, timeout=30, should_stop=_after(0.5), grace=1)
    assert forced.ended == "force_stopped" and time.monotonic() - started < 15

    finished = run_process([sys.executable, "-c", "print('done')"], tmp_path, env, timeout=30, should_stop=lambda: False)
    assert finished.ended == "finished" and "done" in finished.stdout
    timed_out = run_process([sys.executable, "-c", IGNORES_FLAG], tmp_path, env, timeout=1, should_stop=lambda: False)
    assert timed_out.ended == "timeout"


def test_registry_allows_one_run_per_kind_and_records_how_it_ended(tmp_path):
    runs = RunRegistry()
    runs.start("p1", "live")
    runs.start("p1", "explore", tmp_path)
    with pytest.raises(AlreadyRunning, match="Live QA run is already running"):
        runs.start("p1", "live")
    assert runs.request_stop("p1", "explore") and (tmp_path / "stop.flag").is_file()
    runs.set_dir("p1", "live", tmp_path / "case")
    assert runs.request_stop("p1", "live") and (tmp_path / "case" / "stop.flag").is_file()
    runs.finish("p1", "live", "stopped", "Stopped by user after 1 of 3 test case(s)")
    status = runs.status("p1")
    assert status["live"]["running"] is False and status["live"]["last"]["ended"] == "stopped"
    assert status["explore"]["running"] is True and status["explore"]["stop_requested"] is True
    assert runs.request_stop("p2", "live") is False


def test_live_run_stops_between_steps_and_reports_what_was_not_run(tmp_path):
    server = _serve()
    try:
        plan = parse_plan({"steps": [
            {"name": "First", "path": "/", "expect_text": ["Zones"]},
            {"name": "Second", "path": "/home", "expect_text": ["Dashboard"]},
            {"name": "Third", "path": "/home", "expect_text": ["Dashboard"]},
        ]})
        run_dir = tmp_path / "run"
        first_done = lambda: (run_dir / "screens" / "step-1.png").exists()
        outcome = run_live_plan(run_dir, _url(server), "QA", plan, {}, TestProfile(ignored_requests=["/save"]), should_stop=first_done)
    finally:
        server.shutdown()
        server.server_close()
    logs = outcome.logs
    assert "Screen 1: First (/) — PASS" in logs, logs
    assert "Stopped by user: steps after the stop request were not run." in logs
    assert "Error: Not run: stopped by user" in logs
    assert outcome.status == "BLOCKED"


def test_live_run_endpoint_refuses_overlap_and_can_be_stopped(client):
    import app.main as main_module

    project_id = _make_project(client, "Live Stop")
    _req_id, case_id = _seed_approved_case(project_id)
    qa = next(env for env in client.get(f"/projects/{project_id}").json()["environments"] if env["name"] == "QA")
    assert client.patch(f"/projects/{project_id}/environments/{qa['id']}", json={"base_url": "http://127.0.0.1:9/", "is_allowlisted": True}).status_code == 200
    plan = {"steps": [{"name": "Home", "path": "/"}]}
    assert client.patch(f"/projects/{project_id}/test-cases/{case_id}", json={"live_plan": plan, "approval_status": "approved"}).status_code == 200

    assert client.post(f"/projects/{project_id}/live-run/stop").json() == {"stopping": False}
    main_module.RUNS.start(project_id, "live")
    try:
        busy = client.post(f"/projects/{project_id}/live-run", json={"environment_id": qa["id"], "test_case_ids": [case_id]})
        assert busy.status_code == 409 and "already running" in busy.json()["detail"]
        assert client.post(f"/projects/{project_id}/live-run/stop").json() == {"stopping": True}
    finally:
        main_module.RUNS.finish(project_id, "live", "stopped")
    assert client.get(f"/projects/{project_id}/runs").json()["live"]["last"]["ended"] == "stopped"
