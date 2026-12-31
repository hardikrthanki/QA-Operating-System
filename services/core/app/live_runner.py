"""Live checks against an allowlisted non-production environment.

A live plan is data, approved by a person on the test case (never written by an AI agent):
a list of screens, each with the text that must show, the text that must not show, and a
check for server errors. Data checks read saved records back through the app's own API (GET
only) and compare fields and saved values with fixed operations. safe_live_runner.cjs performs
only these fixed actions. Write requests are aborted except during sign-in and, in full mode,
inside a step marked writes_data. Product-specific settings and business rules come from the
project's test profile (project_profile.py); a rule check with no defined expectation never passes.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ipaddress import ip_address
from typing import Callable, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from .project_profile import MissingValue, ProfileError, TestProfile, bare_origin, evaluate_formula
from .run_control import run_process

# One step can take about a minute (page load, settling, waiting for text), so give it time to finish cleanly.
STOP_GRACE_SECONDS = 90

REPO_ROOT = Path(__file__).resolve().parents[3]
NODE_MODULES = REPO_ROOT / "apps" / "web" / "node_modules"
BROWSERS_PATH = REPO_ROOT / ".playwright-browsers"
RUNNER = Path(__file__).with_name("safe_live_runner.cjs")
RUN_TIMEOUT_SECONDS = 300
MAX_STEPS = 20
MARKER = "PIOS_LIVE_RESULT "
ROLE_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_ -]{0,39}")


class LivePlanError(ValueError):
    """Raised when a live plan is missing or invalid. The message is safe to show to the user."""


DESTRUCTIVE_TARGET = re.compile(r"\b(delete|remove|suspend|purge|deactivate|archive)\b", re.IGNORECASE)


UPLOAD_DIR = REPO_ROOT / "runtime_data" / "qa_work" / "uploads"
UPLOAD_TYPES = {".csv", ".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".txt"}
UPLOAD_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,120}")
# Only variables set aside for testing can be typed into a page.
SECRET_VALUE = re.compile(r"env:QA_OS_TEST_[A-Z0-9_]{1,50}")
SAVED_REF = re.compile(r"\$\{([a-z][a-z0-9_]{0,39})\}")
FIELD_PATH = re.compile(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+){0,9}")
VALUE_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")


class DataCheck(BaseModel):
    # In api_check, field is a dotted path into the JSON response (items.0.code); in compare, a saved value name.
    # A string value starting with "$" refers to a saved value ("$records_before").
    # matches_rule: value names a rule in the project's test profile; the expected value is that rule's formula.
    field: str = Field(min_length=1, max_length=120)
    op: Literal["equals", "not_equals", "empty", "not_empty", "contains", "increased_by", "unchanged", "matches_rule"]
    value: str | int | float | bool | None = None
    base: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def _shape(self) -> "DataCheck":
        if not FIELD_PATH.fullmatch(self.field):
            raise ValueError(f"Data check field '{self.field}' must be a dotted path such as items.0.code")
        if self.base is not None and not VALUE_NAME.fullmatch(self.base):
            raise ValueError("A saved value name uses lowercase letters, digits and underscores")
        if self.op in {"increased_by", "unchanged"} and not self.base:
            raise ValueError(f"Data check '{self.op}' needs base: the saved value to compare with")
        if self.op == "increased_by" and (isinstance(self.value, bool) or not isinstance(self.value, (int, float))):
            raise ValueError("Data check 'increased_by' needs a number value")
        if self.op == "matches_rule" and not (isinstance(self.value, str) and VALUE_NAME.fullmatch(self.value)):
            raise ValueError("Data check 'matches_rule' needs value: the name of a rule in the project's test profile")
        if self.op in {"equals", "not_equals", "contains"} and self.value is None:
            raise ValueError(f"Data check '{self.op}' needs a value")
        if isinstance(self.value, str) and len(self.value) > 200:
            raise ValueError("A data check value must be 200 characters or fewer")
        return self


class LiveAction(BaseModel):
    type: Literal["click", "fill", "select", "upload", "expect_disabled", "expect_enabled", "press", "wait",
                  "api_check", "capture_text", "compare", "rows_check", "count_rows",
                  "pick", "confirm", "row_click", "expect_message", "expect_visible", "expect_hidden",
                  "remember_page", "reload", "download", "screenshot", "menu_items",
                  # Outcome checks written as "Must ..." lines.
                  "must_save", "must_refuse", "must_save_once", "must_show", "must_list", "must_not_list",
                  "must_be_empty", "must_sort", "must_page", "must_deny", "must_load", "must_fit_phone", "must_name_controls"]
    target: str | None = Field(default=None, max_length=120)
    label: str | None = Field(default=None, max_length=120)
    value: str | None = Field(default=None, max_length=300)
    key: str | None = Field(default=None, max_length=40)
    ms: int | None = Field(default=None, ge=50, le=10000)
    allow_invalid: bool = False
    # api_check: GET this same-site path, store fields as saved values (save: name -> field), then run checks.
    path: str | None = Field(default=None, max_length=300)
    save: dict[str, str] = Field(default_factory=dict, max_length=10)
    checks: list[DataCheck] = Field(default_factory=list, max_length=20)
    # capture_text: the first group of this pattern on screen is stored as save_as (a number when it looks like one).
    pattern: str | None = Field(default=None, max_length=120)
    save_as: str | None = Field(default=None, max_length=40)
    # rows_check: every visible row of the list on screen has value in column label (contains, or equals the whole cell).
    match: Literal["contains", "equals"] | None = None
    # exact: the control's whole name must match. nth: which of several matches (1 is the first).
    exact: bool = False
    nth: int | None = Field(default=None, ge=1, le=50)
    # optional: when the control is missing the action is skipped instead of failing the step.
    optional: bool = False

    @model_validator(mode="after")
    def _data_actions(self) -> "LiveAction":
        if self.type == "pick":
            if not (self.label or "").strip() or not (self.value or "").strip():
                raise ValueError("pick needs label (the dropdown) and value (the option)")
        elif self.type == "row_click":
            if not (self.label or "").strip():
                raise ValueError("row_click needs label (text in the row)")
        elif self.type in {"must_list", "must_not_list"}:
            if not (self.label or "").strip() or not (self.value or "").strip():
                raise ValueError(f"{self.type} needs label (text in the row) and value (what the row shows)")
        elif self.type == "must_show":
            if not (self.value or "").strip():
                raise ValueError("must_show needs value (what the screen shows)")
        elif self.type == "must_sort":
            if not (self.label or "").strip():
                raise ValueError("must_sort needs label (the column)")
        elif self.type in {"confirm", "expect_visible", "expect_hidden", "download", "must_refuse", "must_save_once"}:
            if not (self.target or "").strip():
                raise ValueError(f"{self.type} needs target (the control's name)")
        elif self.type == "expect_message":
            if not (self.value or "").strip():
                raise ValueError("expect_message needs value (the message text)")
        elif self.type == "remember_page":
            if not self.save_as or not VALUE_NAME.fullmatch(self.save_as):
                raise ValueError("remember_page needs save_as (lowercase name)")
        elif self.type == "menu_items":
            if not (self.value or "").strip():
                raise ValueError("menu_items needs value (comma-separated menu items)")
        if self.type == "rows_check":
            if not (self.label or "").strip() or not (self.value or "").strip():
                raise ValueError("rows_check needs label (the column) and value (the text every row must show)")
        elif self.type == "count_rows":
            if not self.save_as or not VALUE_NAME.fullmatch(self.save_as):
                raise ValueError("count_rows needs save_as (lowercase name)")
        elif self.type == "api_check":
            if not self.path or not self.path.startswith("/") or self.path.startswith("//") or "://" in self.path or "\\" in self.path:
                raise ValueError("api_check path must start with / and stay on this site, for example /api/v1/orders")
            if not self.checks and not self.save:
                raise ValueError("api_check needs at least one check or saved value")
            for name, field in self.save.items():
                if not VALUE_NAME.fullmatch(name) or not FIELD_PATH.fullmatch(field):
                    raise ValueError("api_check save maps a lowercase name to a dotted field path, for example records_before: totalCount")
        elif self.type == "capture_text":
            if not self.pattern or not self.save_as or not VALUE_NAME.fullmatch(self.save_as):
                raise ValueError("capture_text needs a pattern and save_as (lowercase name)")
            try:
                compiled = re.compile(self.pattern)
            except re.error as exc:
                raise ValueError(f"capture_text pattern is not valid: {exc}") from exc
            if compiled.groups != 1:
                raise ValueError("capture_text pattern needs exactly one ( ) group, for example (\\d+) orders")
        elif self.type == "compare":
            if not self.checks:
                raise ValueError("compare needs at least one check")
            for check in self.checks:
                if not VALUE_NAME.fullmatch(check.field):
                    raise ValueError("In compare, field is a saved value name (lowercase letters, digits, underscores)")
        return self

    @model_validator(mode="after")
    def _upload_file(self) -> "LiveAction":
        if self.type == "fill" and (self.value or "").startswith("env:"):
            if not SECRET_VALUE.fullmatch(self.value):
                raise ValueError("A secret value must name a test environment variable starting with QA_OS_TEST_, "
                                 "for example env:QA_OS_TEST_LOGIN_PASSWORD")
            return self
        if self.type != "upload":
            return self
        if not self.value:
            raise ValueError("Upload needs a file name from the QA upload folder")
        name = self.value.strip()
        legacy = Path(name)
        if legacy.is_absolute() and legacy.parent.resolve() == UPLOAD_DIR.resolve():
            name = legacy.name
        if not UPLOAD_NAME.fullmatch(name) or ".." in name or Path(name).suffix.lower() not in UPLOAD_TYPES:
            raise ValueError("Upload needs a plain file name of type CSV, PDF, PNG, JPG, XLSX or TXT from the upload folder")
        # The file itself is looked up when the plan runs, in the project's upload folder.
        self.value = name
        return self


class LiveStep(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    path: str = Field(min_length=1, max_length=300)
    test_type: str = Field(default="Functional", min_length=1, max_length=60)
    writes_data: bool = False
    # Negative tests (duplicate code, delete while in use) expect the server to refuse a save with 4xx.
    allow_write_errors: bool = False
    actions: list[LiveAction] = Field(default_factory=list, max_length=25)
    expect_text: list[str] = Field(default_factory=list, max_length=20)
    forbid_text: list[str] = Field(default_factory=list, max_length=20)
    # stay: carry on from the screen the previous step left open instead of loading path again.
    stay: bool = False
    # as_role: switch to this role before the step (UAT Testing rounds only).
    as_role: str | None = Field(default=None, max_length=60)

    @field_validator("path")
    @classmethod
    def _same_site(cls, value: str) -> str:
        value = value.strip()
        if SAVED_REF.fullmatch(value):
            return value
        if not value.startswith("/") or value.startswith("//") or "://" in value or "\\" in value:
            raise ValueError("Path must start with / and stay on this site, for example /organisation/masters/zones")
        return value

    @field_validator("expect_text", "forbid_text")
    @classmethod
    def _texts(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value.strip()]
        if any(len(value) > 200 for value in cleaned):
            raise ValueError("Each text check must be 200 characters or fewer")
        return cleaned


PREFIX_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,23}")


class LivePlan(BaseModel):
    # Sign-in: either a saved credential for a role (login_role) or a demo account shown on the sign-in screen.
    login_role: str | None = Field(default=None, max_length=40)
    demo_account: str | None = Field(default=None, max_length=60)
    mode: Literal["read_only", "full"] = "read_only"
    record_prefix: str = Field(default="QA-TEST", min_length=2, max_length=24)
    # The app's API host when it differs from the screens (https://api.example.com). Must be on the same site.
    api_origin: str | None = Field(default=None, max_length=120)
    # This product's own error messages (for example its "save failed" toast). Any of them on screen fails a step.
    error_texts: list[str] = Field(default_factory=list, max_length=20)
    # Label of the button that opens the demo-account list. Usually comes from the project's test profile.
    demo_sign_in_button: str | None = Field(default=None, max_length=80)
    # Known starting values for this scenario (quantity, price, fees). Available to checks and rules as saved values.
    inputs: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=30)
    steps: list[LiveStep] = Field(min_length=1, max_length=MAX_STEPS)

    @field_validator("inputs")
    @classmethod
    def _inputs(cls, values: dict) -> dict:
        for name, value in values.items():
            if not VALUE_NAME.fullmatch(name):
                raise ValueError(f"Input name '{name}' must use lowercase letters, digits and underscores")
            if isinstance(value, str) and len(value) > 200:
                raise ValueError("An input value must be 200 characters or fewer")
        return values

    @field_validator("demo_sign_in_button")
    @classmethod
    def _button(cls, value: str | None) -> str | None:
        return value.strip() if value and value.strip() else None

    @field_validator("error_texts")
    @classmethod
    def _error_texts(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value.strip()]
        if any(len(value) > 200 for value in cleaned):
            raise ValueError("Each error text must be 200 characters or fewer")
        return cleaned

    @field_validator("api_origin")
    @classmethod
    def _api_origin(cls, value: str | None) -> str | None:
        return bare_origin(value, "API origin") if value and value.strip() else None

    @field_validator("record_prefix")
    @classmethod
    def _prefix(cls, value: str) -> str:
        value = value.strip()
        if not PREFIX_PATTERN.fullmatch(value):
            raise ValueError("Record prefix must start with a letter and use only letters, digits, hyphens or underscores (2-24 chars)")
        if not value.upper().startswith("QA-TEST"):
            raise ValueError("Record prefix must start with QA-TEST so only test records are created or changed")
        return value

    @field_validator("login_role")
    @classmethod
    def _role(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not ROLE_PATTERN.fullmatch(value):
            raise ValueError("Role name may use letters, digits, spaces, hyphens and underscores")
        return value

    @field_validator("demo_account")
    @classmethod
    def _demo(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return value.strip()

    @model_validator(mode="after")
    def _one_sign_in(self) -> "LivePlan":
        if self.login_role and self.demo_account:
            raise ValueError("Choose either a saved credential or a demo account for sign-in, not both")
        for step in self.steps:
            if step.writes_data and self.mode != "full":
                raise ValueError(f"Step '{step.name}' writes data; switch mode to 'full' to run write steps")
            # A confirm button ("Delete record") never names the record, so it is allowed only as the very next
            # click after a destructive click on a prefixed record in the same step.
            armed = False
            for action in step.actions:
                if action.type == "row_click" and action.target and DESTRUCTIVE_TARGET.search(action.target):
                    if self.record_prefix.lower() not in (action.label or "").lower():
                        raise ValueError(f"Refused destructive click '{action.target}': only records with prefix {self.record_prefix} may be modified")
                    armed = True
                    continue
                if action.type not in {"click", "confirm", "must_refuse", "must_save_once"} or not action.target:
                    continue
                if DESTRUCTIVE_TARGET.search(action.target):
                    if self.record_prefix.lower() in action.target.lower():
                        armed = True
                        continue
                    if armed:
                        armed = False
                        continue
                    raise ValueError(f"Refused destructive click '{action.target}': only records with prefix {self.record_prefix} may be modified")
                armed = False
        return self


def parse_plan(raw: object) -> LivePlan:
    try:
        return LivePlan.model_validate(raw)
    except ValidationError as exc:
        raise LivePlanError(exc.errors()[0]["msg"].replace("Value error, ", "")) from exc


def plan_from_details(details: dict) -> LivePlan | None:
    raw = (details or {}).get("live")
    return parse_plan(raw) if raw else None


def _site(host: str) -> str:
    try:
        ip_address(host)
        return host
    except ValueError:
        return ".".join(host.lower().split(".")[-2:])


def same_site(api_origin: str, base_url: str) -> bool:
    """True when both URLs share the scheme and the last two host labels (api.example.com and app.example.com)."""
    api, base = urlparse(api_origin), urlparse(base_url)
    if not api.hostname or not base.hostname or api.scheme != base.scheme:
        return False
    return _site(api.hostname) == _site(base.hostname)


def credential_key(role: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", role.upper())


@dataclass
class LiveOutcome:
    status: str  # PASS | FAIL | BLOCKED | NOT_VERIFIED
    logs: str
    screenshots: list[tuple[str, Path, bool]]  # (label, file, belongs to a failed screen)
    failing_screenshot: Path | None
    # One entry per step: {index, name, path, status, error, checks: [{label, result, expected, actual, detail, ...}]}
    steps: list[dict] = field(default_factory=list)
    # What the request guard saw: {sign_in_writes, allowed_writes, allowed_write_urls, blocked_writes, blocked_unmarked, blocked_offsite}
    network: dict | None = None
    # Round state carried between UAT checks: created record ids, saved values and the data changes made.
    created_ids: list[str] = field(default_factory=list)
    values: dict = field(default_factory=dict)
    changes: list[dict] = field(default_factory=list)


@dataclass
class RoundContext:
    """Extra settings for a check inside a UAT Testing round. Ordinary Live QA runs pass none."""
    role: str | None = None
    # role name -> {"kind": "credential" | "demo" | "session" | "none", "account": str}
    roles: dict[str, dict] = field(default_factory=dict)
    created_ids: list[str] = field(default_factory=list)
    values: dict = field(default_factory=dict)
    # [{"method": "POST", "path": "/api/x", "role": "Sales"}] approved for this check only.
    write_exceptions: list[dict] = field(default_factory=list)
    linked_creates: bool = False
    viewport: tuple[int, int] | None = None
    location: tuple[float, float] | None = None
    upload_dir: Path | None = None
    # Folder holding one storage state per role, so the next check of the same role skips sign-in.
    session_dir: Path | None = None
    saved_session: Path | None = None
    # Address of a browser kept open between checks. Without it, each check starts its own browser.
    browser_ws: str | None = None


def _upload_path(name: str, folder: Path | None) -> Path | None:
    for base in (folder, UPLOAD_DIR):
        if base is None:
            continue
        target = (base / name).resolve()
        if target.parent == base.resolve() and target.is_file():
            return target
    return None


def _blocked(header: list[str], message: str) -> LiveOutcome:
    return LiveOutcome("BLOCKED", "\n".join(header + ["Result: BLOCKED", message]), [], None)


def _parse_result(stdout: str) -> dict | None:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except json.JSONDecodeError:
                return None
    return None


def _as_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", "").strip())
        except ValueError:
            return None
    return None


def _show(value: object) -> str:
    if isinstance(value, float):
        return f"{round(value, 6):g}"
    return json.dumps(value)


def resolve_rule_check(check: dict, profile: TestProfile | None) -> None:
    """Turns a rule check recorded by the runner into Expected / Actual / Result using the profile's formula."""
    name = check.get("rule")
    actual = check.get("actual")
    values = check.pop("values", None) or {}
    check.update(passed=None, result="NEEDS_EXPECTATION", expected=None)
    rule = profile.rule(name) if profile else None
    if rule is None:
        check["detail"] = f"No rule named '{name}' in the project's test profile. Define it, with its source, before this can pass or fail."
        return
    check.update(formula=rule.formula, source=rule.source or None, tolerance=rule.tolerance)
    if not rule.source:
        check["detail"] = f"Rule '{name}' has no source reference, so its expected value is unconfirmed. Add the requirement it comes from."
        return
    used = {key: values.get(key) for key in re.findall(r"[a-z][a-z0-9_]*", rule.formula) if key in values}
    evidence = f"rule {name} = {rule.formula}; source: {rule.source}"
    if used:
        evidence += "; using " + ", ".join(f"{key}={_show(value)}" for key, value in used.items())
    try:
        expected = evaluate_formula(rule.formula, values)
    except MissingValue as missing:
        check["detail"] = f"Value '{missing.name}' needed by rule '{name}' was not given as an input or captured before this check."
        return
    except ProfileError as exc:
        check.update(passed=False, result="FAIL", detail=f"Rule '{name}' could not be evaluated: {exc} ({evidence})")
        return
    if isinstance(expected, bool):
        passed = actual is expected or str(actual).strip().lower() == str(expected).lower()
        expected_text = _show(expected)
    else:
        number = _as_number(actual)
        passed = number is not None and abs(number - expected) <= rule.tolerance + 1e-9
        expected_text = _show(float(expected)) + (f" (±{rule.tolerance:g})" if rule.tolerance else "")
    check.update(passed=passed, result="PASS" if passed else "FAIL", expected=expected,
                 detail=f"expected {expected_text} · actual {_show(actual)} · {evidence}")


def apply_profile(plan: LivePlan, profile: TestProfile | None) -> LivePlan:
    """Fills plan defaults from the project's test profile. Values written on the plan itself win."""
    if profile is None:
        return plan
    return plan.model_copy(update={
        "api_origin": plan.api_origin or profile.api_origin,
        "error_texts": list(dict.fromkeys([*profile.error_texts, *plan.error_texts])),
        "demo_sign_in_button": plan.demo_sign_in_button or profile.demo_sign_in_button,
    })


def run_live_plan(run_dir: Path, base_url: str, environment_name: str, plan: LivePlan, credentials: dict[str, str],
                  profile: TestProfile | None = None, should_stop: Callable[[], bool] = lambda: False,
                  storage_state: Path | None = None, round_context: RoundContext | None = None) -> LiveOutcome:
    plan = apply_profile(plan, profile)
    sandbox_origins = profile.sandbox_origins if profile else []
    mode_label = "read-only (write requests are blocked after sign-in)" if plan.mode == "read_only" else f"full (created records use prefix {plan.record_prefix})"
    header = [f"Live check on {environment_name}", f"Screens: {len(plan.steps)}", f"Mode: {mode_label}", f"Record prefix: {plan.record_prefix}"]
    if not (NODE_MODULES / "playwright").is_dir() or not RUNNER.is_file():
        return _blocked(header, "Playwright is not installed in apps/web.")
    if plan.api_origin:
        if not same_site(plan.api_origin, base_url):
            return _blocked(header, f"API origin {plan.api_origin} is not on the same site as {base_url}, so it cannot be used.")
        header.append(f"API origin: {plan.api_origin}")
    if sandbox_origins and plan.mode == "full":
        header.append("Approved sandbox hosts (writes allowed in write steps): " + ", ".join(sandbox_origins))
    if plan.inputs:
        header.append("Scenario inputs: " + ", ".join(f"{name} = {json.dumps(value)}" for name, value in plan.inputs.items()))
    if plan.demo_account and not plan.demo_sign_in_button:
        return _blocked(header, "Demo sign-in needs the label of the demo sign-in button. Set it in the project's test profile.")

    login_user = login_pass = None
    if plan.login_role:
        key = credential_key(plan.login_role)
        login_user = credentials.get(f"PIOS_USER_{key}")
        login_pass = credentials.get(f"PIOS_PASS_{key}")
        if not login_user or not login_pass:
            return _blocked(header, f"No saved credential for role {plan.login_role}. Add one named {plan.login_role} under Credentials.")

    steps_out = [step.model_dump() for step in plan.steps]
    for step in steps_out:
        for action in step["actions"]:
            if action["type"] == "upload":
                found = _upload_path(action["value"], round_context.upload_dir if round_context else None)
                if found is None:
                    return _blocked(header, f"Upload file {action['value']} was not found in the upload folder.")
                action["value"] = str(found)
        if step.get("as_role") and round_context is None:
            return _blocked(header, "Switching roles inside a flow is available only in UAT Testing.")

    round_plan: dict = {}
    role_secrets: dict[str, dict] = {}
    if round_context is not None:
        used = [round_context.role] if round_context.role else []
        used += [step["as_role"] for step in steps_out if step.get("as_role")]
        roles_out = {}
        for name in dict.fromkeys(used):
            role = round_context.roles.get(name)
            if role is None:
                return _blocked(header, f"Role {name} is not set up for this project.")
            kind, account = role.get("kind"), (role.get("account") or "").strip()
            entry: dict = {"kind": kind, "account": account}
            if kind == "credential":
                key = credential_key(account)
                user, secret = credentials.get(f"PIOS_USER_{key}"), credentials.get(f"PIOS_PASS_{key}")
                if not user or not secret:
                    return _blocked(header, f"No saved credential named {account} for role {name}.")
                role_secrets[name] = {"user": user, "pass": secret}
            elif kind == "demo":
                if not plan.demo_sign_in_button:
                    return _blocked(header, "Demo sign-in needs the label of the demo sign-in button. Set it in the project's test profile.")
            elif kind == "session":
                if not round_context.saved_session or not round_context.saved_session.is_file():
                    return _blocked(header, f"Role {name} uses the saved browser sign-in, which is missing for {environment_name}.")
                entry["session"] = str(round_context.saved_session)
            if round_context.session_dir is not None and kind in {"credential", "demo"}:
                entry["reuse"] = str(round_context.session_dir / f"{hashlib.sha256(name.encode()).hexdigest()[:16]}.json")
            roles_out[name] = entry
        round_plan = {
            "round": True, "role": round_context.role, "roles": roles_out,
            "created_ids": round_context.created_ids[-5000:], "values": round_context.values,
            "write_exceptions": round_context.write_exceptions if plan.mode == "full" else [],
            "linked_creates": round_context.linked_creates and plan.mode == "full",
            "viewport": list(round_context.viewport) if round_context.viewport else None,
            "location": list(round_context.location) if round_context.location else None,
        }

    run_dir.mkdir(parents=True, exist_ok=True)
    shots_dir = run_dir / "screens"
    shots_dir.mkdir(exist_ok=True)
    plan_path = run_dir / "plan.json"
    plan_path.write_text(json.dumps({
        "login_role": plan.login_role,
        "demo_account": plan.demo_account,
        "mode": plan.mode,
        "record_prefix": plan.record_prefix,
        "api_origin": plan.api_origin,
        "error_texts": plan.error_texts,
        "demo_sign_in_button": plan.demo_sign_in_button,
        "sandbox_origins": sandbox_origins if plan.mode == "full" else [],
        "read_requests": profile.read_requests if profile else [],
        "ignored_requests": profile.ignored_requests if profile else [],
        "inputs": plan.inputs,
        "steps": steps_out,
        **round_plan,
    }), encoding="utf-8")

    environment = os.environ.copy()
    environment.update({
        "QA_OS_TARGET_URL": base_url,
        "QA_OS_LIVE_PLAN": str(plan_path),
        "QA_OS_LIVE_OUT_DIR": str(shots_dir),
        "QA_OS_NODE_MODULES": str(NODE_MODULES),
        "PLAYWRIGHT_BROWSERS_PATH": str(BROWSERS_PATH),
        **({"QA_OS_BROWSER_WS": round_context.browser_ws} if round_context and round_context.browser_ws else {}),
        **({"QA_OS_STORAGE_STATE": str(storage_state)} if storage_state and storage_state.is_file() else {}),
        "FORCE_COLOR": "0",
    })
    if login_user and login_pass:
        environment["QA_OS_LOGIN_USER"] = login_user
        environment["QA_OS_LOGIN_PASS"] = login_pass
    else:
        environment.pop("QA_OS_LOGIN_USER", None)
        environment.pop("QA_OS_LOGIN_PASS", None)
    environment.pop("QA_OS_ROLE_SECRETS", None)
    if role_secrets:
        environment["QA_OS_ROLE_SECRETS"] = json.dumps(role_secrets)

    try:
        completed = run_process(["node", str(RUNNER)], run_dir, environment, RUN_TIMEOUT_SECONDS, should_stop,
                                grace=STOP_GRACE_SECONDS)
    except OSError as error:
        return _blocked(header, f"Runner error: {type(error).__name__}")
    if completed.ended == "timeout":
        return _blocked(header, f"The check did not finish within {RUN_TIMEOUT_SECONDS} seconds, so it was ended.")
    if completed.ended == "force_stopped":
        return _blocked(header, f"Stopped by user. The current step did not finish within {STOP_GRACE_SECONDS} seconds, "
                                "so the run was ended mid-step; check the data it was changing.")

    result = _parse_result(completed.stdout)
    if result is None:
        tail = (completed.stderr or "").strip()[-800:]
        return _blocked(header, "The runner produced no result." + (f"\n{tail}" if tail else ""))
    if result.get("fatal"):
        return _blocked(header, f"Runner stopped: {result['fatal']}")

    lines = list(header)
    login = result.get("login") or {}
    if plan.login_role or plan.demo_account:
        who = f"role {plan.login_role}" if plan.login_role else f"demo account {plan.demo_account}"
        lines.append(f"Sign-in ({who}): {login.get('status', 'UNKNOWN')} — {login.get('detail', '')}")
        if login.get("status") != "PASS":
            return _blocked(lines, "Checks were not run because sign-in did not complete.")
    if round_context is not None and round_context.role:
        lines.append(f"Sign-in (role {round_context.role}): {login.get('status', 'UNKNOWN')} — {login.get('detail', '')}")
        if login.get("status") not in {"PASS", "SKIPPED"}:
            return _blocked(lines, "Checks were not run because sign-in did not complete.")
    if result.get("stopped"):
        lines.append(f"{result['stopped']}: steps after the stop request were not run.")
    lines.append(f"Write requests let through (marked {plan.record_prefix} or approved sandbox): {result.get('allowed_writes', 0)}")
    lines.append(f"Write requests blocked: {result.get('blocked_writes', 0)}")
    if result.get("read_posts"):
        lines.append(f"Requests let through as 'only reads data' (approved in the test profile): {result['read_posts']} — "
                     + ", ".join(str(u) for u in result.get("read_post_urls") or []))
    if result.get("ignored_posts"):
        lines.append(f"Requests blocked as 'not needed' (approved in the test profile): {result['ignored_posts']}")
    offsite = result.get("blocked_offsite_urls") or []
    lines.append(f"Requests to other sites blocked: {result.get('blocked_offsite', 0)}")
    if offsite:
        lines.append("Blocked other-site requests: " + ", ".join(str(u) for u in offsite))
    blocked_urls = result.get("blocked_write_urls") or []
    if blocked_urls:
        lines.append("Blocked write endpoints: " + ", ".join(str(u) for u in blocked_urls))
    if plan.mode == "full":
        lines.append(f"Writes blocked because they did not target a {plan.record_prefix} record: {result.get('blocked_unmarked', 0)}")
        unmarked = result.get("blocked_unmarked_urls") or []
        if unmarked:
            lines.append("Blocked unmarked writes: " + ", ".join(str(u) for u in unmarked))

    statuses: list[str] = []
    screenshots: list[tuple[str, Path, bool]] = []
    failing: Path | None = None
    needs_expectation = 0
    for step in result.get("steps", []):
        index = step.get("index")
        name = step.get("name", "")
        checks = step.get("checks", [])
        for check in checks:
            if check.get("rule"):
                resolve_rule_check(check, profile)
            check.setdefault("result", "PASS" if check.get("passed") else "FAIL")
        status = step.get("status", "BLOCKED")
        if status != "BLOCKED":
            if step.get("error") or any(check["result"] == "FAIL" for check in checks):
                status = "FAIL"
            elif any(check["result"] == "NEEDS_EXPECTATION" for check in checks):
                status = "NEEDS_EXPECTATION"
            else:
                status = "PASS"
        step["status"] = status
        needs_expectation += sum(check["result"] == "NEEDS_EXPECTATION" for check in checks)
        statuses.append(status)
        lines.append("")
        lines.append(f"Screen {index}: {name} ({step.get('path', '')}) — {status.replace('_', ' ')}")
        for check in checks:
            lines.append(f"  [{check['result'].replace('_', ' ')}] {check.get('label', '')} — {check.get('detail', '')}")
        if step.get("error"):
            lines.append(f"  Error: {step['error']}")
        for extra in step.get("extra_shots") or []:
            if extra.get("file") and Path(extra["file"]).is_file():
                screenshots.append((f"Screen {index}: {extra.get('label') or name}", Path(extra["file"]), status == "FAIL"))
        shot = step.get("screenshot")
        if shot and Path(shot).is_file():
            screenshots.append((f"Screen {index}: {name}", Path(shot), status == "FAIL"))
            if status == "FAIL" and failing is None:
                failing = Path(shot)

    if len(result.get("steps", [])) < len(plan.steps):
        statuses.append("BLOCKED")
    # A check without a defined expectation never counts as a pass: the run is NOT_VERIFIED until a person defines it.
    if "FAIL" in statuses:
        status = "FAIL"
    elif "BLOCKED" in statuses or not statuses:
        status = "BLOCKED"
    elif "NEEDS_EXPECTATION" in statuses:
        status = "NOT_VERIFIED"
    else:
        status = "PASS"
    changes = result.get("changes") or []
    lines += ["", "Data changes made by this run:" if changes else "Data changes made by this run: none"]
    lines += [f"  Screen {item.get('step')}: {item.get('change', '')}" for item in changes]
    values = result.get("values") or {}
    if values:
        lines.append("Saved values: " + ", ".join(f"{name} = {json.dumps(value)}" for name, value in values.items()))
    lines += ["", f"Browser console errors (reported, not counted as failures): {result.get('console_errors', 0)}"]
    if needs_expectation:
        lines.append(f"Checks that need a defined expectation (not counted as passed): {needs_expectation}")
    lines.append(f"Result: {status}")
    if failing is None and screenshots:
        failing = screenshots[-1][1]
    structured = [{
        "index": step.get("index"), "name": step.get("name", ""), "path": step.get("path", ""),
        "status": step.get("status"), "error": step.get("error"),
        **{key: step[key] for key in ("duration_ms", "load_ms", "wait_ms", "opened_path", "available", "capture", "role")
           if step.get(key) is not None},
        "checks": [{
            "label": check.get("label", ""), "result": check.get("result"),
            "expected": check.get("expected"), "actual": check.get("actual"), "detail": check.get("detail", ""),
            **{key: check[key] for key in ("rule", "formula", "source", "tolerance", "blocked") if check.get(key) is not None},
            **({"previous": check["previous"]} if "previous" in check else {}),
        } for check in step.get("checks", [])],
    } for step in result.get("steps", [])]
    network = {key: result.get(key, 0) for key in ("sign_in_writes", "allowed_writes", "blocked_writes", "blocked_unmarked", "blocked_offsite",
                                                   "read_posts", "ignored_posts")}
    for key in ("allowed_write_urls", "blocked_write_urls", "read_post_urls"):
        network[key] = list(result.get(key) or [])
    return LiveOutcome(status, "\n".join(lines), screenshots, failing, structured, network,
                       [str(item) for item in result.get("created_ids") or []], values, changes)
