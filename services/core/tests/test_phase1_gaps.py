from __future__ import annotations


def test_import_extracts_actors_gaps_and_source_version(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("billing.md", b"# Billing\n\nA registered customer must pay before access starts.\nThe refund window is TBD and not specified.\n", "text/markdown")},
    )
    assert imported.status_code == 201, imported.text
    source = imported.json()
    assert source["version"] == 1
    assert source["file_hash"]
    assert source["imported_at"]

    listed = client.get(f"/projects/{project_id}/sources").json()
    assert listed[0]["version"] == 1

    requirement = next(item for item in client.get(f"/projects/{project_id}/requirements").json() if "customer" in item["rule_text"].casefold())
    assert "Customer" in requirement["actors"]
    assert requirement["provenance"] == "imported"
    assert requirement["page_ref"]

    analysis = client.get(f"/projects/{project_id}/sources/{source['id']}/analysis").json()
    assert analysis["gaps"]
    assert any("tbd" in item["description"].casefold() or "not specified" in item["description"].casefold() for item in analysis["gaps"])
    assert any(event["action"] == "source.analysis.created" for event in client.get(f"/projects/{project_id}/audit").json())


def test_upload_checks_verify_file_and_wording(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("orders.md", b"# Orders\n\nA customer must confirm the order before payment is taken.\n", "text/markdown")},
    )
    assert imported.status_code == 201, imported.text
    report = client.get(f"/projects/{project_id}/validation?brief=true&checks=true").json()
    checks = {item["key"]: item for item in report["checks"]}
    assert checks["file"]["status"] == "pass"
    assert checks["text"]["status"] == "pass"
    assert checks["extract"]["status"] == "pass"
    assert checks["match"]["status"] == "pass"
    assert {"refs", "labels", "duplicates", "analysis", "coverage", "steps", "details", "links"} <= set(checks)
    assert client.get(f"/projects/{project_id}/validation?brief=true").json()["checks"] == []

    requirement = client.get(f"/projects/{project_id}/requirements").json()[0]
    client.patch(f"/projects/{project_id}/requirements/{requirement['id']}", json={"rule_text": "Completely rewritten wording for the order rule."})
    checks = {item["key"]: item for item in client.get(f"/projects/{project_id}/validation?brief=true&checks=true").json()["checks"]}
    assert checks["match"]["status"] == "warn"
    assert checks["match"]["examples"]


def test_all_projects_summary_and_execution_progress(client, created_project):
    project_id = created_project["id"]
    client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("dash.md", b"# Dashboard\n\nA user must see project progress on Home.\n", "text/markdown")},
    )
    req = client.get(f"/projects/{project_id}/requirements").json()[0]
    client.patch(f"/projects/{project_id}/requirements/{req['id']}", json={"approval_status": "approved"})
    generated = client.post(f"/projects/{project_id}/requirements/{req['id']}/test-cases").json()["test_cases"]
    case = generated[0]
    client.post(f"/projects/{project_id}/test-cases/bulk", json={"ids": [case["id"]], "approval_status": "approved"})

    env = next(item for item in created_project["environments"] if not item["is_read_only"])
    manual = client.post(
        f"/projects/{project_id}/test-cases/{case['id']}/manual-run",
        json={"environment_id": env["id"], "status": "PASS", "notes": "Verified on QA"},
    )
    assert manual.status_code == 201, manual.text

    single = client.get(f"/projects/{project_id}/summary").json()
    assert single["execution"]["passed"] == 1
    assert single["execution"]["total"] == 1
    assert single["execution"]["not_run"] == 0

    board = client.get("/projects/summary").json()
    item = next(entry for entry in board if entry["project_id"] == project_id)
    assert item["project_name"] == created_project["name"]
    assert item["execution"]["passed"] == 1
    assert item["requirements"]["approved"] == 1


def test_dashboard_overview_and_project_detail(client, created_project):
    project_id = created_project["id"]
    client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("charts.md", b"# Billing\n\nA customer must pay before access starts.\nThe refund window is TBD and not specified.\n", "text/markdown")},
    )
    req = next(item for item in client.get(f"/projects/{project_id}/requirements").json() if "customer" in item["rule_text"].casefold())
    client.patch(f"/projects/{project_id}/requirements/{req['id']}", json={"approval_status": "approved"})
    cases = client.post(f"/projects/{project_id}/requirements/{req['id']}/test-cases").json()["test_cases"]
    client.post(f"/projects/{project_id}/test-cases/bulk", json={"ids": [item["id"] for item in cases], "approval_status": "approved"})
    env = next(item for item in created_project["environments"] if not item["is_read_only"])
    client.post(f"/projects/{project_id}/test-cases/{cases[0]['id']}/manual-run", json={"environment_id": env["id"], "status": "PASS", "notes": "ok"})
    if len(cases) > 1:
        client.post(f"/projects/{project_id}/test-cases/{cases[1]['id']}/manual-run", json={"environment_id": env["id"], "status": "FAIL", "notes": "Amount wrong"})

    overview = client.get("/dashboard")
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["totals"]["projects"] >= 1
    assert body["totals"]["execution"]["passed"] >= 1
    assert len(body["trend"]) == 30
    assert sum(day["passed"] for day in body["trend"]) >= 1
    row = next(item for item in body["projects"] if item["project_id"] == project_id)
    assert row["coverage"]["approved_requirements"] == 1
    assert row["coverage"]["with_test_cases"] == 1
    assert row["coverage"]["executed"] == 1
    assert "_executions" not in row

    detail = client.get(f"/dashboard/projects/{project_id}").json()
    assert detail["sections"]
    assert any(item["kind"] == "gap" for item in detail["findings"])
    if len(cases) > 1:
        assert detail["failures"][0]["status"] == "FAIL"
        assert detail["coverage"]["all_passed"] == 0


def test_approval_queue_and_business_rule_link(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("access.md", b"# Access\n\nA paid plan starts only after successful payment.\n", "text/markdown")},
    )
    source = imported.json()
    queue = client.get(f"/projects/{project_id}/approvals").json()
    assert queue["pending_requirement_count"] >= 1
    assert queue["smoke"]["approval_status"] == "pending"

    requirement = client.get(f"/projects/{project_id}/requirements").json()[0]
    client.patch(f"/projects/{project_id}/requirements/{requirement['id']}", json={"approval_status": "approved"})
    generated = client.post(f"/projects/{project_id}/requirements/{requirement['id']}/test-cases")
    assert generated.status_code == 200, generated.text
    case = generated.json()["test_cases"][0]
    rules = client.get(f"/projects/{project_id}/business-rules").json()
    assert rules
    assert case["rule_id"] in {item["id"] for item in rules} or any(item["requirement_id"] == requirement["id"] for item in rules)
    analysis = client.get(f"/projects/{project_id}/sources/{source['id']}/analysis").json()
    assert analysis["business_rules"]


def test_ai_invoke_logs_model_usage_and_raw_ref(client, created_project):
    project_id = created_project["id"]
    response = client.post(f"/projects/{project_id}/ai/invoke", json={
        "operation": "rule_extraction", "provider": "manual", "project_id": project_id,
        "input_text": "A registered customer can update a saved shipping address.",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["model"] == "manual"
    assert body["usage"]["input_chars"] > 0
    assert body["raw_ref"]
    assert body["approval_status"] == "pending"
    event = next(item for item in client.get(f"/projects/{project_id}/audit").json() if item["action"] == "ai.invoked")
    assert event["details"]["model"] == "manual"
    assert event["details"]["raw_ref"] == body["raw_ref"]
    requirement = client.get(f"/projects/{project_id}/requirements").json()[0]
    assert requirement["provenance"] == "ai_suggested"
    assert "Customer" in requirement["actors"]


def test_environment_can_save_sqlite_path(client, created_project, tmp_path):
    project_id = created_project["id"]
    qa = next(env for env in created_project["environments"] if env["name"] == "QA")
    database = tmp_path / "qa.db"
    database.write_bytes(b"")
    saved = client.patch(
        f"/projects/{project_id}/environments/{qa['id']}",
        json={"base_url": "http://127.0.0.1:9", "is_allowlisted": True, "sqlite_db_path": str(database)},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["sqlite_db_path"] == str(database)


def test_promote_finding_manual_run_and_bulk_decisions(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("rules.md", b"# Checkout\n\nA customer must confirm the total before payment.\nThe grace period is TBD and not specified.\n", "text/markdown")},
    )
    source = imported.json()
    analysis = client.get(f"/projects/{project_id}/sources/{source['id']}/analysis").json()
    assert analysis["gaps"]
    promoted = client.post(
        f"/projects/{project_id}/sources/{source['id']}/analysis/promote",
        json={"section": "gaps", "index": 0, "rule_text": "Grace period lasts 7 days before suspension.", "resolution_note": "Confirmed by product owner"},
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["analysis"]["gaps"][0]["status"] == "resolved"
    req_id = promoted.json()["requirement"]["id"]

    bulk_req = client.post(f"/projects/{project_id}/requirements/bulk", json={"ids": [req_id], "approval_status": "approved"})
    assert bulk_req.status_code == 200 and bulk_req.json()["updated"] == 1

    generated = client.post(f"/projects/{project_id}/requirements/{req_id}/test-cases")
    case_ids = [item["id"] for item in generated.json()["test_cases"]]
    bulk_cases = client.post(f"/projects/{project_id}/test-cases/bulk", json={"ids": case_ids, "approval_status": "approved"})
    assert bulk_cases.status_code == 200 and bulk_cases.json()["updated"] == len(case_ids)

    qa = next(env for env in created_project["environments"] if env["name"] == "QA")
    prod = next(env for env in created_project["environments"] if env["name"] == "Prod")
    assert client.post(f"/projects/{project_id}/test-cases/{case_ids[0]}/manual-run", json={"environment_id": prod["id"], "status": "PASS", "notes": "blocked"}).status_code == 403
    assert client.post(f"/projects/{project_id}/test-cases/{case_ids[0]}/manual-run", json={"environment_id": qa["id"], "status": "FAIL", "notes": ""}).status_code == 422
    assert client.post(f"/projects/{project_id}/test-cases/{case_ids[0]}/manual-run", json={"environment_id": qa["id"], "status": "PASS", "notes": ""}).status_code == 201

    manual = client.post(f"/projects/{project_id}/test-cases/{case_ids[0]}/manual-run", json={"environment_id": qa["id"], "status": "PASS", "notes": "Verified on QA build 1.4"})
    assert manual.status_code == 201, manual.text
    assert manual.json()["status"] == "PASS"
    assert manual.json()["evidence"][0]["kind"] == "manual_note"

    fetched = client.get(f"/projects/{project_id}/test-cases/{case_ids[0]}").json()
    assert fetched["last_execution_status"] == "PASS"
