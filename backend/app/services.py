from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import record_event
from .config import PROJECTS_ROOT, RUNTIME_ROOT
from .models import (
    Environment, Organization, Project, ProjectSetting, Requirement, TestCase, User,
)
from .paths import ensure_project_directories
from .schemas import ProjectCreate, ProjectUpdate


DEFAULT_ENVIRONMENTS = ("Local", "Dev", "QA", "UAT", "Staging", "Prod")
PRODUCTION_NAMES = {"prod", "production", "live"}


def normalize_profile(profile: dict) -> dict:
    # Keep profiles to safe, descriptive fields. This allowlist prevents a
    # password, token, connection string, header, or arbitrary secret blob from
    # being persisted in SQLite under an innocuous key.
    allowed = {"repository_provider", "application_type", "automation_framework", "api_testing", "database_type", "environment_names", "capabilities"}
    unknown = set(profile) - allowed
    if unknown:
        field = sorted(unknown)[0]
        raise ValueError(f"profile.{field} is not a supported profile field; save secrets in Credential Manager")
    if profile.get("repository_provider") not in {None, "Local", "GitHub", "Azure Repos"}:
        raise ValueError("repository_provider must be Local, GitHub, or Azure Repos")
    if profile.get("application_type") not in {None, "Web", "Mobile", "Both"}:
        raise ValueError("application_type must be Web, Mobile, or Both")
    for field in ("automation_framework", "database_type"):
        value = profile.get(field)
        if value is not None and (not isinstance(value, str) or len(value) > 120):
            raise ValueError(f"{field} must be text no longer than 120 characters")
    api = profile.get("api_testing", {})
    if not isinstance(api, dict) or set(api) - {"enabled", "framework", "base_url", "collection_path", "auth_type"}:
        raise ValueError("api_testing supports only enabled, framework, base_url, collection_path, and auth_type")
    if "enabled" in api and not isinstance(api["enabled"], bool):
        raise ValueError("api_testing.enabled must be true or false")
    if api.get("base_url"):
        parsed = urlparse(api["base_url"])
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("api_testing.base_url must be an http(s) URL without embedded credentials")
    env_names = profile.get("environment_names", [])
    if not isinstance(env_names, list) or any(not isinstance(value, str) or len(value) > 64 for value in env_names):
        raise ValueError("environment_names must be a list of labels up to 64 characters each")
    capabilities = profile.get("capabilities", {})
    supported_capabilities = {"requirements", "source_analysis", "api_testing", "web_testing", "mobile_testing", "database_validation", "evidence_reporting"}
    if not isinstance(capabilities, dict) or set(capabilities) - supported_capabilities or any(not isinstance(value, bool) for value in capabilities.values()):
        raise ValueError("capabilities must contain only supported capability names with true/false values")
    return {
        "repository_provider": profile.get("repository_provider", "Local"),
        "application_type": profile.get("application_type", "Web"),
        "automation_framework": profile.get("automation_framework", ""),
        "api_testing": {"enabled": False, "framework": "", "base_url": "", "collection_path": "", "auth_type": "None", **api},
        "database_type": profile.get("database_type", "SQLite"),
        "environment_names": env_names or list(DEFAULT_ENVIRONMENTS),
        "capabilities": {
            "requirements": True, "source_analysis": False, "api_testing": False,
            "web_testing": True, "mobile_testing": False, "database_validation": False,
            "evidence_reporting": True, **capabilities,
        },
    }


def git_identity(repo_path: str | None) -> tuple[str | None, str | None]:
    if not repo_path:
        return None, None
    path = Path(repo_path).expanduser()
    if not path.exists() or not path.is_dir():
        raise ValueError("Repository path must point to an existing folder")
    try:
        branch = subprocess.run(
            ["git", "-C", str(path), "branch", "--show-current"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        commit = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        return (branch.stdout.strip() or None, commit.stdout.strip() or None) if commit.returncode == 0 else (None, None)
    except (OSError, subprocess.TimeoutExpired):
        return None, None


def local_identity(db: Session) -> tuple[Organization, User]:
    org = db.scalar(select(Organization).limit(1))
    if org is None:
        org = Organization(id=str(uuid4()), name="Personal Workspace")
        db.add(org)
        db.flush()
    user = db.scalar(select(User).where(User.org_id == org.id).limit(1))
    if user is None:
        user = User(id=str(uuid4()), org_id=org.id, display_name="Local User", auth_mode="local")
        db.add(user)
        db.flush()
    return org, user


def create_project(db: Session, payload: ProjectCreate) -> Project:
    org, user = local_identity(db)
    profile = normalize_profile(payload.profile)
    branch, commit = git_identity(payload.repo_path)
    project_id = str(uuid4())
    storage = ensure_project_directories(RUNTIME_ROOT, project_id)
    project = Project(
        id=project_id, org_id=org.id, created_by=user.id, name=payload.name.strip(),
        description=payload.description.strip(), profile_json=json.dumps(profile, ensure_ascii=False),
        repo_path=payload.repo_path, local_storage_path=str(storage),
        git_branch=branch, git_commit=commit, status="Active",
    )
    db.add(project)
    db.flush()
    for name in DEFAULT_ENVIRONMENTS:
        db.add(Environment(
            id=str(uuid4()), project_id=project_id, name=name,
            is_read_only=name.lower() in PRODUCTION_NAMES,
            is_allowlisted=False,
        ))
    smoke_title = "Safe web smoke check: page loads with a title"
    db.add(TestCase(
        id=str(uuid4()), project_id=project_id, title=smoke_title,
        scenario_type="positive", steps_json=json.dumps(["Open the allowlisted environment", "Verify the HTTP response and page title", "Capture a screenshot"]),
        expected_result="The page responds successfully, has a title, and a screenshot is captured.",
        eligibility="AUTO", status="Generated", approval_status="pending",
        dedupe_hash=hashlib.sha256((project_id + "|" + smoke_title).encode()).hexdigest(),
    ))
    record_event(db, project_id=project_id, action="project.created", entity_type="project", entity_id=project_id)
    db.commit()
    db.refresh(project)
    return project


def update_project(db: Session, project: Project, payload: ProjectUpdate) -> Project:
    updates = payload.model_dump(exclude_unset=True)
    if "profile" in updates:
        profile = updates.pop("profile")
        if profile is not None:
            updates["profile_json"] = json.dumps(normalize_profile(profile), ensure_ascii=False)
    if "repo_path" in updates:
        branch, commit = git_identity(updates["repo_path"])
        project.git_branch, project.git_commit = branch, commit
    for key, value in updates.items():
        setattr(project, key, value.strip() if isinstance(value, str) else value)
    record_event(db, project_id=project.id, action="project.updated", entity_type="project", entity_id=project.id)
    db.commit()
    db.refresh(project)
    return project


def project_dict(project: Project) -> dict:
    return {
        "id": project.id, "name": project.name, "description": project.description,
        "profile": json.loads(project.profile_json or "{}"), "repo_path": project.repo_path,
        "local_storage_path": project.local_storage_path, "git_branch": project.git_branch,
        "git_commit": project.git_commit, "status": project.status,
        "created_at": project.created_at, "environments": project.environments,
    }


def create_test_cases(db: Session, project_id: str, requirement: Requirement) -> tuple[list[TestCase], int]:
    original = requirement.rule_text.strip().rstrip(".")
    candidates = [
        ("positive", f"{original} — valid input", ["Open the application", "Provide valid information", "Submit the action"], "The requested action completes and the stated rule is satisfied.", "MANUAL"),
        ("negative", f"{original} — invalid input", ["Open the application", "Provide invalid or missing information", "Submit the action"], "The application prevents an invalid state and shows a clear explanation.", "MANUAL"),
        ("boundary", f"{original} — boundary values", ["Open the application", "Use the minimum and maximum allowed values", "Submit each boundary value"], "Boundary values follow the documented rule without data loss.", "MANUAL"),
        ("logic", f"{original} — repeated action", ["Complete the action once", "Repeat the same action", "Review the resulting state"], "The resulting state remains consistent and duplicate effects are prevented where required.", "MANUAL"),
    ]
    created: list[TestCase] = []
    skipped = 0
    for scenario, title, steps, expected, eligibility in candidates:
        fingerprint = hashlib.sha256((scenario + "|" + title.casefold() + "|" + "|".join(steps).casefold()).encode()).hexdigest()
        if db.scalar(select(TestCase.id).where(TestCase.project_id == project_id, TestCase.dedupe_hash == fingerprint)):
            skipped += 1
            continue
        case = TestCase(
            id=str(uuid4()), project_id=project_id, requirement_id=requirement.id,
            title=title, scenario_type=scenario, steps_json=json.dumps(steps),
            expected_result=expected, eligibility=eligibility, status="Generated",
            approval_status="pending", dedupe_hash=fingerprint,
        )
        db.add(case)
        created.append(case)
    record_event(db, project_id=project_id, action="test_cases.generated", entity_type="requirement", entity_id=requirement.id, details={"created": len(created), "duplicates_skipped": skipped})
    db.commit()
    return created, skipped


def requirement_candidates(text: str) -> list[tuple[str, str | None]]:
    result: list[tuple[str, str | None]] = []
    section: str | None = None
    for index, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            section = line.lstrip("# ")[:100]
            continue
        line = line.lstrip("*-• \t").strip()
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", line):
            item = sentence.strip()
            if len(item) >= 18 and len(item.split()) >= 4:
                result.append((item[:4000], f"Line {index}" + (f" · {section}" if section else "")))
    return result[:200]
