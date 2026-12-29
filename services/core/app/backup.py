"""Backups of everything PIOS keeps: the database, project files and evidence, in one verifiable zip.

A backup holds pios.db (copied with SQLite's online backup, so it is consistent while PIOS runs), the
projects folder (sources, evidence, run screenshots and reports), a manifest with a SHA-256 for every
file and row counts, and RESTORE.txt with plain restore steps. Verifying re-checks every hash and
opens the database copy. Restoring is separate from project reset: it first saves a backup of the
current state, moves the current project files aside (never deletes them), then puts the backup in place.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

BACKUP_NAME = re.compile(r"pios-backup-\d{8}-\d{6}(-[a-z0-9-]{1,40})?\.zip")
COUNTED_TABLES = ("projects", "requirements", "test_cases", "executions", "evidence_items", "audit_events")
RESTORE_STEPS = """How to restore this PIOS backup
================================

Easiest: in PIOS open Project settings > Backups and restore, pick this backup, choose Verify, then Restore.
PIOS saves a backup of the current state first and moves the current project files aside.

If PIOS will not start:
1. Stop PIOS (close the start window, or end the process listening on port 8001).
2. Make a copy of the current runtime_data folder somewhere safe.
3. Unzip this file into a new empty folder.
4. Copy pios.db from it over runtime_data\\pios.db.
5. Rename runtime_data\\projects to projects-old, then copy the projects folder from the backup into runtime_data.
6. Start PIOS (scripts\\start.ps1). It upgrades an older database automatically and reports any problem
   on the Setup page and at http://127.0.0.1:8001/health.

Each file's SHA-256 is listed in manifest.json, so you can check nothing changed.
"""


class BackupError(ValueError):
    """Raised for a missing, invalid or damaged backup. The message is safe to show to the user."""


def snapshot_sqlite(source: Path, destination: Path) -> Path:
    """Copies a SQLite database with SQLite's online backup, so a copy taken mid-write is still consistent."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(source))) as src, closing(sqlite3.connect(str(destination))) as dst:
        src.backup(dst)
    return destination


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _counts(db_path: Path) -> dict[str, int]:
    with closing(sqlite3.connect(str(db_path))) as db:
        present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in COUNTED_TABLES if table in present}
        revision = db.execute("SELECT version_num FROM alembic_version").fetchone() if "alembic_version" in present else None
    return {"rows": counts, "revision": revision[0] if revision else None}


def backup_path(backup_dir: Path, name: str) -> Path:
    if not BACKUP_NAME.fullmatch(name):
        raise BackupError("Unknown backup name")
    path = backup_dir / name
    if not path.is_file():
        raise BackupError(f"Backup {name} was not found")
    return path


def _is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _project_files(root: Path) -> list[Path]:
    """Real files only. Automation run folders hold a node_modules junction into apps/web, which must not be copied."""
    found: list[Path] = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        base = Path(folder)
        dirs[:] = sorted(name for name in dirs if not _is_link(base / name))
        found += [base / name for name in sorted(names) if not _is_link(base / name) and (base / name).is_file()]
    return found


def create_backup(db_path: Path, projects_root: Path, backup_dir: Path, app_version: str, label: str = "") -> dict:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    suffix = f"-{label}" if label else ""
    target = backup_dir / f"pios-backup-{stamp}{suffix}.zip"
    backup_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        db_copy = snapshot_sqlite(db_path, Path(temp) / "pios.db")
        info = _counts(db_copy)
        files = [("pios.db", db_copy)]
        if projects_root.is_dir():
            files += [(f"projects/{path.relative_to(projects_root).as_posix()}", path)
                      for path in _project_files(projects_root)]
        manifest = {
            "format": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "pios_version": app_version,
            "database_revision": info["revision"],
            "rows": info["rows"],
            "files": [{"path": name, "size": path.stat().st_size, "sha256": _sha256(path)} for name, path in files],
        }
        partial = target.with_suffix(".partial")
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for name, path in files:
                archive.write(path, name)
            archive.writestr("manifest.json", json.dumps(manifest, indent=2))
            archive.writestr("RESTORE.txt", RESTORE_STEPS)
        partial.replace(target)
    return describe(target)


def _manifest(archive: zipfile.ZipFile) -> dict:
    try:
        return json.loads(archive.read("manifest.json"))
    except (KeyError, json.JSONDecodeError) as exc:
        raise BackupError("The backup has no readable manifest.json") from exc


def describe(path: Path) -> dict:
    try:
        with zipfile.ZipFile(path) as archive:
            manifest = _manifest(archive)
    except (zipfile.BadZipFile, BackupError):
        return {"name": path.name, "size": path.stat().st_size, "readable": False}
    files = manifest.get("files", [])
    return {
        "name": path.name, "size": path.stat().st_size, "readable": True,
        "created_at": manifest.get("created_at"), "pios_version": manifest.get("pios_version"),
        "database_revision": manifest.get("database_revision"), "rows": manifest.get("rows", {}),
        "file_count": len(files), "project_files": sum(1 for item in files if item["path"].startswith("projects/")),
    }


def list_backups(backup_dir: Path) -> list[dict]:
    if not backup_dir.is_dir():
        return []
    paths = [path for path in backup_dir.iterdir() if path.is_file() and BACKUP_NAME.fullmatch(path.name)]
    return [describe(path) for path in sorted(paths, key=lambda item: item.name, reverse=True)]


def verify_backup(path: Path) -> dict:
    """Re-checks every file's hash and opens the database copy. Returns {ok, checked, problems}."""
    problems: list[str] = []
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        return {"ok": False, "checked": 0, "problems": ["The file is not a readable zip archive."]}
    with archive, tempfile.TemporaryDirectory() as temp:
        try:
            manifest = _manifest(archive)
        except BackupError as exc:
            return {"ok": False, "checked": 0, "problems": [str(exc)]}
        names = set(archive.namelist())
        for item in manifest.get("files", []):
            if item["path"] not in names:
                problems.append(f"{item['path']} is listed in the manifest but missing from the backup.")
                continue
            digest = hashlib.sha256()
            with archive.open(item["path"]) as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            if digest.hexdigest() != item["sha256"]:
                problems.append(f"{item['path']} does not match its recorded SHA-256 (the file is damaged or was changed).")
        if "pios.db" in names:
            db_copy = Path(temp) / "pios.db"
            with archive.open("pios.db") as src, db_copy.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            try:
                with closing(sqlite3.connect(str(db_copy))) as db:
                    integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    problems.append(f"The database copy failed SQLite's integrity check: {integrity}")
                elif _counts(db_copy)["rows"] != manifest.get("rows", {}):
                    problems.append("The database row counts differ from the manifest.")
            except sqlite3.DatabaseError as exc:
                problems.append(f"The database copy cannot be opened: {exc}")
        else:
            problems.append("The backup has no pios.db.")
    return {"ok": not problems, "checked": len(manifest.get("files", [])), "problems": problems}


def restore_backup(path: Path, db_path: Path, projects_root: Path, replaced_dir: Path) -> dict:
    """Puts a verified backup in place. The caller must have saved a backup of the current state first
    and stopped database use (engine.dispose()). The current projects folder is moved, not deleted."""
    check = verify_backup(path)
    if not check["ok"]:
        raise BackupError("The backup failed verification, so nothing was restored: " + " ".join(check["problems"][:3]))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory() as temp:
        staging = Path(temp) / "staging"
        staging.mkdir()
        for name in archive.namelist():
            if name in {"manifest.json", "RESTORE.txt"}:
                continue
            target = (staging / name).resolve()
            if not (name == "pios.db" or name.startswith("projects/")) or not target.is_relative_to(staging.resolve()):
                raise BackupError(f"The backup contains an unexpected path ({name}), so nothing was restored.")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
        with closing(sqlite3.connect(str(staging / "pios.db"))) as src, closing(sqlite3.connect(str(db_path))) as dst:
            src.backup(dst)
        moved_to = None
        if projects_root.exists():
            replaced_dir.mkdir(parents=True, exist_ok=True)
            moved_to = replaced_dir / f"projects-{stamp}"
            shutil.move(str(projects_root), str(moved_to))
        restored = staging / "projects"
        if restored.is_dir():
            shutil.move(str(restored), str(projects_root))
        else:
            projects_root.mkdir(parents=True, exist_ok=True)
    return {"restored": path.name, "previous_projects_moved_to": str(moved_to) if moved_to else None, "files": check["checked"]}
