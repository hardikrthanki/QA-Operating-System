import io
import json
import zipfile

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16


def _results(key="admin"):
    return {
        "format": "pios-uat-results", "version": 1, "round_key": key, "title": "Admin round",
        "environment": "UAT", "tested_on": "29 Dec 2026",
        "cases": [
            {"id": "a1", "module": "Orders", "title": "Create order", "result": "pass"},
            {"id": "a2", "module": "Orders", "title": "Cancel order", "result": "fail", "severity": "high",
             "expected": "Cancelled", "actual": "Error", "steps": ["Open Orders"], "screenshots": ["a2.png"]},
            {"id": "a3", "module": "HR", "title": "Search staff", "result": "pass", "suggestion": "Add a hint"},
            {"id": "a4", "module": "HR", "title": "Leave list", "result": "info"},
        ],
        "coverage": [{"module": "Orders", "step": "1", "action": "Create", "state": "done"},
                     {"module": "Orders", "step": "2", "action": "Cancel", "state": "partial"}],
        "improvements": ["Show names"], "questions": ["Is this intended?"],
    }


def _zip(results, shots=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("results.json", json.dumps(results))
        for name, data in ({"a2.png": PNG} if shots is None else shots).items():
            archive.writestr(f"screenshots/{name}", data)
    return buffer.getvalue()


def _upload(client, project_id, data, name="uat.zip"):
    return client.post(f"/projects/{project_id}/uat", files={"file": (name, data, "application/octet-stream")})


def test_import_counts_results_and_feeds_findings(client, created_project):
    pid = created_project["id"]
    response = _upload(client, pid, _zip(_results()))
    assert response.status_code == 201, response.text
    row = response.json()
    assert row["total"] == 4 and row["results"]["pass"] == 2 and row["bugs"]["high"] == 1
    assert row["coverage"] == {"total": 2, "done": 1, "partial": 1, "not_run": 0}
    assert row["findings"] == {"bugs": 1, "improvements": 2, "observations": 1, "questions": 1}
    assert [item["id"] for item in client.get(f"/projects/{pid}/uat").json()] == [row["id"]]
    assert _upload(client, pid, _zip(_results())).status_code == 409

    inbox = client.get(f"/projects/{pid}/findings").json()
    key = f"uat:{row['id']}:case:a2"
    finding = next(item for item in inbox["items"] if item["key"] == key)
    assert finding["suggested"] == "defect" and finding["decision"] is None and inbox["counts"]["open"] == 5
    shot = client.get(f"/projects/{pid}/uat/{row['id']}/screenshots/a2.png")
    assert shot.status_code == 200 and shot.content == PNG
    assert client.get(f"/projects/{pid}/uat/{row['id']}/screenshots/none.png").status_code == 404

    client.put(f"/projects/{pid}/findings/decision", json={"key": key, "decision": "defect", "severity": "high"})
    detail = client.get(f"/projects/{pid}/uat/{row['id']}").json()
    assert detail["decisions"] == {"case:a2": "defect"}
    assert detail["results"]["cases"][0]["ref"] == "TC-001"
    assert client.get(f"/projects/{pid}/reports/defect/csv").status_code == 200


def test_bad_uat_files_are_refused(client, created_project):
    pid = created_project["id"]
    assert _upload(client, pid, b"nope").status_code == 422
    assert _upload(client, pid, _zip(_results(), {})).status_code == 422
    assert _upload(client, pid, _zip(_results(), {"a2.png": b"text"})).status_code == 422
    assert _upload(client, pid, json.dumps(_results()).encode(), "uat.json").status_code == 422
    bad = _results()
    bad["cases"][1]["screenshots"] = ["../a2.png"]
    assert _upload(client, pid, _zip(bad)).status_code == 422
    twice = _results()
    twice["cases"][0]["id"] = "a2"
    assert _upload(client, pid, _zip(twice)).status_code == 422
    assert client.get(f"/projects/{pid}/uat").json() == []


def test_plain_json_and_project_isolation(client, created_project):
    pid = created_project["id"]
    results = _results("plain")
    results["cases"][1]["screenshots"] = []
    row = _upload(client, pid, json.dumps(results).encode(), "uat.json").json()
    other = client.post("/projects", json={"name": "Other", "description": ""}).json()
    assert client.get(f"/projects/{other['id']}/uat/{row['id']}").status_code == 404
