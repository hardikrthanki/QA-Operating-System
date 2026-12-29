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

from . import case_writer
from .audit import record_event
from .config import PROJECTS_ROOT, RUNTIME_ROOT
from .models import (
    Environment, Organization, Project, ProjectSetting, Requirement, TestCase, User,
)
from .paths import ensure_project_directories
from .schemas import ProjectCreate, ProjectUpdate
from .security import catalog_entry, security_categories


DEFAULT_ENVIRONMENTS = ("Local", "Dev", "QA", "UAT", "Staging", "Prod")
PRODUCTION_NAMES = {"prod", "production", "live"}


def normalize_profile(profile: dict) -> dict:
    # Keep profiles to safe, descriptive fields. This allowlist prevents a
    # password, token, connection string, header, or arbitrary secret blob from
    # being persisted in SQLite under an innocuous key.
    allowed = {"repository_provider", "application_type", "automation_framework", "api_testing", "database_type", "environment_names", "capabilities", "testing_path"}
    unknown = set(profile) - allowed
    if unknown:
        field = sorted(unknown)[0]
        raise ValueError(f"profile.{field} is not a supported profile field; save secrets in Credential Manager")
    if profile.get("repository_provider") not in {None, "Local", "GitHub", "Azure Repos"}:
        raise ValueError("repository_provider must be Local, GitHub, or Azure Repos")
    if profile.get("application_type") not in {None, "Web", "Mobile", "Both"}:
        raise ValueError("application_type must be Web, Mobile, or Both")
    if profile.get("testing_path") not in {None, "document", "existing_app"}:
        raise ValueError("testing_path must be document or existing_app")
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
        **({"testing_path": profile["testing_path"]} if profile.get("testing_path") else {}),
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


def _has_word(blob: str, *words: str) -> bool:
    return any(re.search(rf"\b{re.escape(word)}\b", blob) for word in words)


def _verify_phrase(rule_text: str) -> str:
    return case_writer.lc(case_writer.statement(rule_text)) or "the documented rule"


MAX_TYPES_PER_REQUIREMENT = 6


def applicable_scenario_types(rule_text: str, page_ref: str | None = None) -> list[str]:
    """Testing types the sentence itself calls for, most important first. Each extra type needs a clear word in the rule."""
    rule = (rule_text or "").casefold()
    if case_writer.is_fragment(rule_text or ""):
        return ["positive"]
    shape = case_writer.parse(rule_text or "")
    types = ["positive"]
    stated = bool(shape.cond or shape.actor)
    if case_writer.write("negative", rule_text or "", page_ref) is not None:
        types.append("negative")
    if shape.limits or shape.minimums or shape.durations or shape.day_marks or re.search(r"\d", rule_text or "") or _has_word(rule, "limit", "maximum", "minimum", "exactly"):
        types.append("boundary")
    # When the whole rule is about a message or a log entry, the positive case already is that check.
    if shape.channel and stated:
        types.append("notification")
    if shape.logs and stated:
        types.append("audit_logging")
    if _has_word(rule, "duplicate", "duplicates", "concurrent", "simultaneous", "simultaneously", "twice", "double") or "multiple sessions" in rule:
        types.append("concurrency")
    if ((shape.timepoint and shape.cond) or case_writer.PERIOD.search(rule_text or "")) and case_writer.write("edge_case", rule_text or "", page_ref):
        types.append("edge_case")
    if _has_word(rule, "retry", "retries", "repeat", "repeated", "again", "reactivate", "renew"):
        types.append("logic")
    access = _has_word(rule, "admin", "admins", "administrator", "administrators", "permission", "permissions", "role", "roles", "unauthorized", "unauthorised", "refund", "personal") or "card details" in rule
    credentials = _has_word(rule, "password", "login", "sign", "authentication")
    if access and (shape.actor or shape.act):
        types.append("security")
    if access or credentials:
        types.extend(security_categories(rule_text, page_ref))
    if "response time" in rule or _has_word(rule, "performance", "seconds", "milliseconds", "immediately", "instantly", "quickly", "fast", "real-time") or re.search(r"\bwithin \d+ (?:ms|seconds?|minutes?)\b", rule):
        types.append("performance")
    if _has_word(rule, "screen", "page", "form", "button", "display", "displayed", "shown", "message", "label", "visible", "prominently"):
        types.append("usability")
    if _has_word(rule, "mobile", "responsive", "tablet", "viewport"):
        types.append("responsive")
    if _has_word(rule, "accessible", "accessibility", "keyboard", "contrast", "wcag") or "screen reader" in rule:
        types.append("accessibility")
    if _has_word(rule, "navigate", "navigation", "redirect", "redirected", "menu"):
        types.append("navigation")
    if _has_word(rule, "outage", "timeout", "downtime", "offline") or re.search(r"\b(?:service|provider|gateway|stripe|server|system) (?:is |becomes )?unavailable\b", rule):
        types.append("non_functional")
    seen: list[str] = []
    for item in types:
        if item not in seen:
            seen.append(item)
    return seen[:MAX_TYPES_PER_REQUIREMENT]


def case_content(scenario: str, rule_text: str, page_ref: str | None = None) -> tuple[str, list[str], str]:
    """Title, steps and expected result for one testing type of one rule."""
    original = rule_text.strip().rstrip(".")
    phrase = _verify_phrase(original)
    catalog = {
        "positive": (f"Verify {phrase}", ["Open the relevant screen", "Provide valid inputs and perform the action", "Confirm the resulting state"], f"{original}."),
        "negative": (f"Verify invalid or missing input is rejected for: {phrase}", ["Open the relevant screen", "Submit invalid, missing, or disallowed input", "Confirm the error message and unchanged state"], "Invalid attempt is blocked, a clear error message is shown, and no invalid state is saved."),
        "boundary": (f"Verify boundary and limit behavior for: {phrase}", ["Prepare the minimum, exact limit, and over-limit values", "Submit each boundary value", "Confirm acceptance at limits and rejection beyond limits"], "Exact documented limits are enforced without data loss."),
        "logic": (f"Verify repeated action and state transition for: {phrase}", ["Complete the action once and note the resulting state", "Repeat the same action or transition", "Compare the resulting state and records"], "State transitions remain consistent and duplicate effects are prevented."),
        "business_rule": (f"Verify business rule enforcement for: {phrase}", ["Set up an account meeting and not meeting the rule conditions", "Execute the action under each condition", "Confirm access, eligibility, and resulting state"], f"Business rule is enforced exactly as documented: {original}."),
        "notification": (f"Verify notification or reminder for: {phrase}", ["Trigger the condition or timeline that sends the notification", "Check email and in-app notifications", "Confirm message content and timing"], "Notification is delivered at the documented trigger with accurate details."),
        "audit_logging": (f"Verify audit log records: {phrase}", ["Perform or trigger the documented event", "Open the audit log or activity history", "Confirm the event, actor, and timestamp are recorded"], "The event is recorded accurately in audit logs."),
        "concurrency": (f"Verify concurrent requests do not cause duplicates for: {phrase}", ["Trigger the action from two sessions or rapid repeated clicks", "Wait for both requests to finish", "Inspect resulting records, invoices, or state"], "Only one valid outcome is created with no duplicate records or charges."),
        "edge_case": (f"Verify edge-case timing and recovery for: {phrase}", ["Set up the boundary timing or recovery state", "Perform the action right before or after the transition", "Confirm system state and data integrity"], "Edge-case transition completes cleanly without corrupting state or data."),
        "performance": (f"Verify response time for: {phrase}", ["Start the documented action and record elapsed time", "Wait for the UI and backend response to complete"], "Action completes within an acceptable response time without timeout."),
        "security": (f"Verify access control and data protection for: {phrase}", ["Attempt the action while signed out or with an unauthorized role", "Retry as an authorized user and inspect exposed data"], "Unauthorized access is blocked and sensitive data is protected."),
        "usability": (f"Verify screen clarity and usability for: {phrase}", ["Open the screen and read labels and instructions", "Complete the action using only on-screen guidance"], "Required steps, feedback, and outcome are clear to the user."),
        "responsive": (f"Verify responsive layout for: {phrase}", ["Complete the action on a desktop viewport", "Repeat on a mobile viewport"], "Controls and results remain usable on desktop and mobile layouts."),
        "accessibility": (f"Verify keyboard and accessibility support for: {phrase}", ["Navigate and complete the flow using keyboard only", "Check focus order, labels, and contrast"], "Action can be completed with keyboard navigation and accessible labels."),
        "navigation": (f"Verify navigation and state persistence for: {phrase}", ["Navigate to the screen and start or complete the action", "Go back and reopen the same screen"], "Navigation works cleanly and required state is preserved."),
        "non_functional": (f"Verify failure handling and recovery for: {phrase}", ["Trigger the documented failure or retry path", "Confirm graceful handling and recovery"], "System handles failure gracefully and recovers as documented."),
    }
    title, steps, expected = catalog.get(scenario) or catalog_entry(scenario, phrase)
    written = case_writer.write(scenario, original, page_ref)
    if written:
        title = written["title"]
        steps = [action for action, _ in written["steps"]]
        expected = written["steps"][-1][1]
    return title, steps, expected


def create_test_cases(db: Session, project_id: str, requirement: Requirement) -> tuple[list[TestCase], int]:
    candidates = [
        (scenario, *case_content(scenario, requirement.rule_text, requirement.page_ref), "MANUAL")
        for scenario in applicable_scenario_types(requirement.rule_text, requirement.page_ref)
    ]
    created: list[TestCase] = []
    skipped = 0
    for scenario, title, steps, expected, eligibility in candidates:
        if db.scalar(select(TestCase.id).where(TestCase.project_id == project_id, TestCase.requirement_id == requirement.id, TestCase.scenario_type == scenario)):
            skipped += 1
            continue
        fingerprint = hashlib.sha256((requirement.id + "|" + scenario + "|" + title.casefold() + "|" + "|".join(steps).casefold()).encode()).hexdigest()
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


ACTOR_WORDS = (
    ("customer", "Customer"), ("customers", "Customer"), ("user", "User"), ("users", "User"),
    ("subscriber", "Subscriber"), ("subscribers", "Subscriber"), ("admin", "Admin"),
    ("administrator", "Admin"), ("stripe", "Stripe"), ("system", "System"),
    ("application", "Application"), ("portal", "Portal"), ("broker", "Broker"),
)


def extract_actors(rule_text: str) -> list[str]:
    blob = (rule_text or "").casefold()
    found: list[str] = []
    for word, label in ACTOR_WORDS:
        if re.search(rf"\b{re.escape(word)}\b", blob) and label not in found:
            found.append(label)
    return found


def repair_requirement_actors(requirements: list[Requirement]) -> int:
    updated = 0
    for item in requirements:
        current = json.loads(item.actors_json or "[]")
        if current:
            continue
        actors = extract_actors(item.rule_text)
        if actors:
            item.actors_json = json.dumps(actors)
            updated += 1
    return updated


def requirement_candidates(text: str) -> list[tuple[str, str | None]]:
    result: list[tuple[str, str | None]] = []
    section: str | None = None
    citation = re.compile(r"\s*\[(Paragraph|Row|Line)\s+(\d+)(?:\s*·\s*([^\]]+))?\]\s*$")
    for index, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            section = line.lstrip("# ")[:100]
            continue
        line = line.lstrip("*-• \t").strip()
        page_ref = f"Line {index}" + (f" · {section}" if section else "")
        cited = citation.search(line)
        if cited:
            heading = (cited.group(3) or section or "").strip()
            kind = "Row" if cited.group(1) == "Row" else "Paragraph"
            page_ref = f"{kind} {cited.group(2)}" + (f" · {heading}" if heading else "")
            line = citation.sub("", line).strip()
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", line):
            item = sentence.strip()
            words = item.split()
            label_like = len(words) < 6 and (":" in item or item.istitle() or item.isupper())
            if len(item) >= 18 and len(words) >= 4 and not label_like:
                result.append((item[:4000], page_ref))
    return result[:2000]
