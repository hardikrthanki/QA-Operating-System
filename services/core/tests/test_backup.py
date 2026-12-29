from __future__ import annotations

import json
import os
import subprocess
import zipfile
from pathlib import Path

from app.backup import verify_backup
from app.config import PROJECTS_ROOT
from test_agents import _make_project


def _link(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        os.symlink(target, link, target_is_directory=True)


def _damage(source, target, member):
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            dst.writestr(item, data + b"tampered" if item.filename == member else data)


def test_backup_is_created_verified_and_damage_is_detected(client, tmp_path):
    project_id = _make_project(client, "Backup Source")
    evidence = PROJECTS_ROOT / project_id / "evidence" / "run.log"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("Result: PASS", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "huge.bin").write_bytes(b"x" * 10)
    _link(PROJECTS_ROOT / project_id / "automation-run" / "node_modules", outside)
    created = client.post("/backups")
    assert created.status_code == 201, created.text
    info = created.json()
    assert info["verification"] == {"ok": True, "checked": info["file_count"], "problems": []}
    assert info["rows"]["projects"] >= 1 and info["database_revision"]
    assert any(item["name"] == info["name"] for item in client.get("/backups").json()["backups"])

    backup_dir = client.get("/backups").json()["backup_dir"]
    original = f"{backup_dir}/{info['name']}"
    with zipfile.ZipFile(original) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read("manifest.json"))
        assert "RESTORE.txt" in names and "pios.db" in names
        assert f"projects/{project_id}/evidence/run.log" in names
        assert not any("node_modules" in name for name in names)
        assert all(len(item["sha256"]) == 64 for item in manifest["files"])

    damaged = tmp_path / "damaged.zip"
    member = next(name for name in names if name.startswith("projects/"))
    _damage(original, damaged, member)
    result = verify_backup(damaged)
    assert result["ok"] is False and f"{member} does not match its recorded SHA-256" in result["problems"][0]
    not_zip = tmp_path / "not-a-zip.zip"
    not_zip.write_bytes(b"not a zip")
    assert verify_backup(not_zip) == {"ok": False, "checked": 0, "problems": ["The file is not a readable zip archive."]}

    assert client.post("/backups/../../etc/verify").status_code == 404
    assert client.post("/backups/pios-backup-20000101-000000.zip/verify").status_code == 404


def test_restore_needs_confirmation_and_no_active_run(client):
    import app.main as main_module

    name = client.post("/backups").json()["name"]
    refused = client.post(f"/backups/{name}/restore", json={"confirm": "yes"})
    assert refused.status_code == 422 and "Type RESTORE" in refused.json()["detail"]
    main_module.RUNS.start("some-project", "live")
    try:
        busy = client.post(f"/backups/{name}/restore", json={"confirm": "RESTORE"})
        assert busy.status_code == 409 and "Stop it before restoring" in busy.json()["detail"]
    finally:
        main_module.RUNS.finish("some-project", "live", "stopped")


def test_restore_brings_back_the_backup_and_keeps_a_safety_copy(client):
    kept = _make_project(client, "Kept Project")
    name = client.post("/backups").json()["name"]
    later = _make_project(client, "Made After Backup")

    restored = client.post(f"/backups/{name}/restore", json={"confirm": "RESTORE"})
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["restored"] == name and body["schema_problems"] == []
    assert body["safety_backup"].endswith("-before-restore.zip")
    assert body["previous_projects_moved_to"]

    ids = {project["id"] for project in client.get("/projects").json()}
    assert kept in ids and later not in ids
    assert client.get("/health").status_code == 200

    backups = {item["name"]: item for item in client.get("/backups").json()["backups"]}
    safety = backups[body["safety_backup"]]
    assert safety["rows"]["projects"] == backups[name]["rows"]["projects"] + 1
    backup_dir = client.get("/backups").json()["backup_dir"]
    assert verify_backup(Path(backup_dir) / body["safety_backup"])["ok"]
