from __future__ import annotations

from pathlib import Path

import keyring


def test_create_list_details_edit_and_archive_project(client, tmp_path: Path):
    create = client.post("/projects", json={"name": "Local App", "description": "First profile"})
    assert create.status_code == 201, create.text
    project = create.json()
    assert Path(project["local_storage_path"]).is_dir()
    assert all((Path(project["local_storage_path"]) / name).is_dir() for name in ("specs", "scripts", "evidence"))
    assert project["repo_path"] is None
    assert len(project["environments"]) == 6
    prod = next(item for item in project["environments"] if item["name"] == "Prod")
    assert prod["is_read_only"] is True and prod["is_allowlisted"] is False

    listed = client.get("/projects")
    assert any(item["id"] == project["id"] for item in listed.json())
    detail = client.get(f"/projects/{project['id']}")
    assert detail.status_code == 200
    update = client.patch(f"/projects/{project['id']}", json={"name": "Renamed App", "description": "Updated"})
    assert update.status_code == 200
    assert update.json()["name"] == "Renamed App"
    archived = client.post(f"/projects/{project['id']}/archive")
    assert archived.status_code == 200
    assert archived.json()["status"] == "Archived"

    repo = tmp_path / "repository"
    repo.mkdir()
    linked = client.post("/projects", json={"name": "Linked App", "repo_path": str(repo)})
    assert linked.status_code == 201
    assert linked.json()["repo_path"] == str(repo)
    assert linked.json()["git_branch"] is None  # Existing non-Git folders are safe optional sources.


def test_health_reports_live_database(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["database"] == "ok"


def test_docx_and_markdown_uploads_preserve_provenance_and_deduplicate(client, created_project):
    from io import BytesIO
    from docx import Document

    project_id = created_project["id"]
    markdown = b"# Password reset\n\nA registered customer can request a reset link by email.\n"
    imported = client.post(f"/projects/{project_id}/sources", files={"file": ("reset.md", markdown, "text/markdown")})
    assert imported.status_code == 201, imported.text
    assert imported.json()["candidate_count"] == 1
    requirement = client.get(f"/projects/{project_id}/requirements").json()[0]
    assert requirement["approval_status"] == "pending"
    assert "Line 3" in requirement["page_ref"]
    duplicate = client.post(f"/projects/{project_id}/sources", files={"file": ("reset.md", markdown, "text/markdown")})
    assert duplicate.status_code == 201
    assert duplicate.json()["id"] == imported.json()["id"]

    document = Document()
    document.add_heading("Account profile", level=1)
    document.add_paragraph("A signed-in customer can update a saved contact email address.")
    stream = BytesIO()
    document.save(stream)
    docx_import = client.post(f"/projects/{project_id}/sources", files={"file": ("profile.docx", stream.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert docx_import.status_code == 201, docx_import.text
    docx_requirement = next(item for item in client.get(f"/projects/{project_id}/requirements").json() if item["source_id"] == docx_import.json()["id"])
    assert "Account profile" in docx_requirement["page_ref"]


def test_source_analysis_is_validated_source_scoped_and_persistent(client, created_project):
    project_id = created_project["id"]
    imported = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("subscription.md", b"# Subscription\n\nBilling starts after successful payment.\n", "text/markdown")},
    )
    assert imported.status_code == 201, imported.text
    source = imported.json()
    url = f"/projects/{project_id}/sources/{source['id']}/analysis"

    generated = client.get(url).json()
    assert generated is not None
    assert generated["status"] == "draft"
    assert generated["source_id"] == source["id"]
    payload = {
        "source_id": source["id"],
        "source_hash": source["file_hash"],
        "source_file_name": source["file_name"],
        "analyzed_at": "2026-12-18T10:00:00Z",
        "status": "draft",
        "summary": "The subscription becomes active only after successful payment.",
        "flows": [{"title": "Purchase", "description": "Customer confirms and pays.", "source_refs": ["Subscription · ¶3"], "basis": "explicit"}],
        "business_rules": [{"title": "Activate on payment", "description": "Activation follows successful payment.", "source_refs": ["Subscription · ¶3"], "basis": "explicit"}],
        "dependencies": [],
        "risks": [],
        "questions": [],
        "assumptions": [],
        "analysis_note": "Draft analysis for review.",
    }

    saved = client.put(url, json=payload)
    assert saved.status_code == 200, saved.text
    assert saved.json()["business_rules"][0]["title"] == "Activate on payment"
    assert client.get(url).json() == saved.json()
    assert any(event["action"] == "source.analysis.saved" for event in client.get(f"/projects/{project_id}/audit").json())

    changed_hash = {**payload, "source_hash": "0" * 64}
    assert client.put(url, json=changed_hash).status_code == 409
    wrong_name = {**payload, "source_file_name": "other.md"}
    assert client.put(url, json=wrong_name).status_code == 422

    other_project = client.post("/projects", json={"name": "Other Workspace"}).json()
    assert client.get(f"/projects/{other_project['id']}/sources/{source['id']}/analysis").status_code == 404


def test_reconnect_recovers_without_losing_existing_files(client, created_project, tmp_path: Path):
    project = created_project
    old = tmp_path / "moved-project-data"
    (old / "specs").mkdir(parents=True)
    (old / "scripts").mkdir()
    (old / "specs" / "requirements.md").write_text("Recovered source", encoding="utf-8")
    (old / "scripts" / "generated.cjs").write_text("// recovered", encoding="utf-8")
    (old / "specs" / "token.json").write_text('{"token":"must not copy"}', encoding="utf-8")
    target = Path(project["local_storage_path"])
    (target / "specs" / "requirements.md").write_text("Existing source", encoding="utf-8")

    response = client.post(f"/projects/{project['id']}/reconnect", json={"local_storage_path": str(old)})

    assert response.status_code == 200, response.text
    assert response.json()["files_recovered"] == 2
    assert (target / "specs" / "requirements.md").read_text(encoding="utf-8") == "Existing source"
    assert list((target / "specs").glob("requirements.recovered-*.md"))
    assert (target / "scripts" / "generated.cjs").exists()
    assert not (target / "specs" / "token.json").exists()


def test_testing_path_is_kept_switchable_and_validated(client, created_project):
    project_id = created_project["id"]
    assert "testing_path" not in client.get(f"/projects/{project_id}").json()["profile"]
    for path in ("existing_app", "document"):
        saved = client.patch(f"/projects/{project_id}", json={"profile": {"testing_path": path}})
        assert saved.status_code == 200 and saved.json()["profile"]["testing_path"] == path
    assert client.patch(f"/projects/{project_id}", json={"profile": {"testing_path": "other"}}).status_code == 422


def test_profile_secrets_rejected_and_credential_manager_never_returns_secret(client, created_project, monkeypatch):
    project = created_project
    rejected = client.patch(f"/projects/{project['id']}", json={"profile": {"api_key": "do-not-store"}})
    assert rejected.status_code == 422

    secrets: dict[tuple[str, str], str] = {}
    class FakeKeyring:
        priority = 1
    monkeypatch.setattr(keyring, "get_keyring", lambda: FakeKeyring())
    monkeypatch.setattr(keyring, "set_password", lambda service, name, value: secrets.__setitem__((service, name), value))
    monkeypatch.setattr(keyring, "get_password", lambda service, name: secrets.get((service, name)))
    secret = "local-test-secret-never-in-sqlite"
    saved = client.post(f"/projects/{project['id']}/credentials", json={"credential_name": "QA account", "username": "qa-user", "secret": secret})
    assert saved.status_code == 201, saved.text
    assert secret not in saved.text
    status = client.get(f"/projects/{project['id']}/credentials")
    assert status.status_code == 200
    assert status.json()["credential_names"] == ["QA account"]
    db_path = Path(client.get("/health").json()["runtime_root"]) / "pios.db"
    assert secret.encode() not in db_path.read_bytes()
    for log in (db_path.parent / "logs").glob("*.log"):
        assert secret not in log.read_text(encoding="utf-8", errors="ignore")


def test_application_data_and_approved_project_survive_app_restart(client, created_project):
    project = created_project
    from app.main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as restarted:
        response = restarted.get(f"/projects/{project['id']}")
        assert response.status_code == 200
        assert response.json()["name"] == project["name"]


def test_multiple_separate_documents_do_not_trigger_version_diff(client):
    project_id = client.post("/projects", json={"name": "Multi Doc Project"}).json()["id"]
    doc1 = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("billing.md", b"# Billing\n\nUsers must pay invoices within 30 days.\n", "text/markdown")},
        data={"mode": "new_document"},
    )
    assert doc1.status_code == 201, doc1.text
    doc2 = client.post(
        f"/projects/{project_id}/sources",
        files={"file": ("shipping.md", b"# Shipping\n\nOrders must ship within 2 business days.\n", "text/markdown")},
        data={"mode": "new_document"},
    )
    assert doc2.status_code == 201, doc2.text
    sources = client.get(f"/projects/{project_id}/sources").json()
    assert len(sources) == 2
    impact = client.get(f"/projects/{project_id}/sources/{doc2.json()['id']}/impact").json()
    assert impact is None

