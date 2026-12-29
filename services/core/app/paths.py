from __future__ import annotations

import hashlib
import os
import shutil
import stat
from pathlib import Path
from uuid import uuid4


def project_storage_root(runtime_root: Path, project_id: str) -> Path:
    root = (runtime_root / "projects" / project_id).resolve()
    projects = (runtime_root / "projects").resolve()
    if root.parent != projects:
        raise ValueError("Invalid project storage path")
    return root


def ensure_project_directories(runtime_root: Path, project_id: str) -> Path:
    root = project_storage_root(runtime_root, project_id)
    for name in ("specs", "scripts", "evidence"):
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def safe_filename(name: str) -> str:
    base = Path(name.replace("\\", "/")).name
    cleaned = "".join(c for c in base if c.isalnum() or c in " ._-").strip(" .")
    return cleaned[:180] or "upload"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_immutable(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        path.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
    except OSError:
        path.chmod(stat.S_IREAD)
    return sha256_bytes(data)


def merge_directory_without_overwrite(source: Path, destination: Path) -> list[str]:
    if not source.is_dir():
        raise ValueError("The reconnect source must be a folder")
    destination.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    # Reconnect accepts only the platform-owned data folders. In particular it
    # does not sweep arbitrary repository contents, .env files, or databases.
    blocked_parts = {".env", "secrets", "credentials", "private"}
    blocked_suffixes = {".db", ".sqlite", ".sqlite3", ".pem", ".pfx", ".key"}
    for folder in ("specs", "scripts", "evidence"):
        old_folder = source / folder
        if not old_folder.is_dir():
            continue
        for item in old_folder.rglob("*"):
            relative = item.relative_to(source)
            if item.is_symlink() or any(part.lower() in blocked_parts for part in relative.parts):
                continue
            if item.is_dir():
                (destination / relative).mkdir(parents=True, exist_ok=True)
                continue
            if item.suffix.lower() in blocked_suffixes or item.name.lower() == ".env" or "secret" in item.name.lower() or "token" in item.name.lower():
                continue
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                target = target.with_name(f"{target.stem}.recovered-{uuid4().hex[:8]}{target.suffix}")
            shutil.copy2(item, target)
            copied.append(str(target))
    return copied

