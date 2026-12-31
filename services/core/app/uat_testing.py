"""UAT Testing: rounds of approved checks that PIOS runs itself, a person reviews and then publishes to UAT Results.

Each check is a set of step lines in the End-to-End Flows format, run by the Live QA runner. Checks run only after a
person approves their exact content. Results with a clear expected outcome are decided by the runner; the rest wait
for a person to review them.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import secrets
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator

from .live_runner import LivePlan, LivePlanError, parse_plan
from .scenario_plan import CHECK_ACTIONS, ScenarioPlan, ScenarioPlanError, parse_text_flow, plan_to_text, record_code
from . import uat_results

ROLES_SETTING = "uat_roles"
MAX_CHECKS = 2000
CHECK_TYPES = ("Workflow", "Valid entry", "Invalid entry", "Limit check", "Unusual input", "Data accuracy",
               "Access", "Ease of use", "Performance and reliability")


class UatTestError(ValueError):
    pass


def _text(limit: int, least: int = 0):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=least, max_length=limit)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _first_error(exc: ValidationError) -> str:
    first = exc.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    message = first["msg"].replace("Value error, ", "")
    return f"{where}: {message}" if where else message


def validate(model, data):
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise UatTestError(_first_error(exc)) from exc


class Role(_Model):
    name: _text(60, 1)
    kind: Literal["credential", "demo", "session", "none"]
    # credential: the saved login's name. demo: text on the demo account button.
    account: _text(60) = ""

    @model_validator(mode="after")
    def _account(self) -> "Role":
        if self.kind in {"credential", "demo"} and not self.account:
            raise ValueError(f"Choose the {'saved login' if self.kind == 'credential' else 'demo account'} for {self.name}")
        if self.kind in {"session", "none"}:
            self.account = ""
        return self


class RoleList(_Model):
    roles: list[Role] = Field(default_factory=list, max_length=40)

    @field_validator("roles")
    @classmethod
    def _unique(cls, roles: list[Role]) -> list[Role]:
        names = [role.name.lower() for role in roles]
        if len(set(names)) != len(names):
            raise ValueError("Two roles have the same name")
        return roles


class WriteException(_Model):
    """One request without a QA-TEST name that this check may send, for one role."""
    method: Literal["POST", "PUT", "PATCH"] = "POST"
    path: _text(200, 2)
    role: _text(60, 1)
    reason: _text(300, 5)

    @field_validator("path")
    @classmethod
    def _exact(cls, value: str) -> str:
        if not re.fullmatch(r"/[A-Za-z0-9_\-./]+", value) or "//" in value or ".." in value or value.endswith("/"):
            raise ValueError("A write exception needs one exact request path, for example /api/v1/attendance/check-in")
        return value


class CheckIn(_Model):
    title: _text(300, 1)
    module: _text(120, 1)
    role: _text(60) = ""
    type: _text(80) = "Workflow"
    expected: _text(2000) = ""
    steps: _text(12000, 1)
    # review: a person always decides the result, even when the automatic checks pass.
    review: bool = False
    depends_on: _text(40) = ""
    workflow_module: _text(160) = ""
    workflow_step: _text(20) = ""
    linked_creates: bool = False
    write_exceptions: list[WriteException] = Field(default_factory=list, max_length=3)
    # Groups copies of one check made for several roles, for the access matrix.
    group: _text(60) = ""
    access: Literal["", "allowed", "denied"] = ""
    # Set on checks PIOS drafted: which draft this is, and the screens, plan items and access rules it covers.
    source_key: _text(200) = ""
    covers: list[_text(600)] = Field(default_factory=list, max_length=120)


# These only arrange checks and coverage, so they are not part of what a person approves.
ARRANGE_ONLY = {"group", "source_key", "covers"}


class CoverageStep(_Model):
    module: _text(160, 1)
    step: _text(20) = ""
    action: _text(400) = ""
    who: _text(120) = ""
    done_when: _text(400) = ""


class RoundSettings(_Model):
    scope: _text(1000) = ""
    basis: _text(300) = ""
    summary: _text(4000) = ""
    viewport_width: int | None = Field(default=None, ge=320, le=2560)
    viewport_height: int | None = Field(default=None, ge=480, le=1600)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    coverage: list[CoverageStep] = Field(default_factory=list, max_length=2000)
    questions: list[_text(1000)] = Field(default_factory=list, max_length=200)
    improvements: list[_text(1000)] = Field(default_factory=list, max_length=200)
    observations: list[_text(1000)] = Field(default_factory=list, max_length=200)
    remaining: list[_text(1000)] = Field(default_factory=list, max_length=200)
    notes: list[_text(1000)] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def _pairs(self) -> "RoundSettings":
        if (self.viewport_width is None) != (self.viewport_height is None):
            raise ValueError("Give both the screen width and height")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Give both latitude and longitude")
        return self


class ReviewIn(_Model):
    result: Literal["pass", "fail", "improve", "info", "blocked"]
    severity: Literal["critical", "high", "medium", "low"] | None = None
    actual: _text(4000) = ""
    suggestion: _text(2000) = ""


def compile_steps(title: str, steps: str) -> ScenarioPlan:
    for line in steps.splitlines():
        if re.match(r"^\s*(?:\d+[.)\-:]\s*)?(role|user|demo|title)\s*:", line, re.I):
            raise UatTestError("Set the title and role in their own fields. Use 'Switch to <role>' to change role partway.")
    try:
        return parse_text_flow(steps, title=title[:120])
    except ScenarioPlanError as exc:
        raise UatTestError(str(exc)) from exc


def definition(check: CheckIn) -> dict:
    """The stored form of a check, after its steps have been proven to compile."""
    plan = compile_steps(check.title, check.steps)
    writes = any(step.writes_data for step in plan.steps)
    if (check.write_exceptions or check.linked_creates) and not writes:
        raise UatTestError("Write exceptions and linked records apply only to checks with a 'Writes:' step")
    used = {check.role} | {step.as_role for step in plan.steps if step.as_role}
    for item in check.write_exceptions:
        if item.role not in used:
            raise UatTestError(f"The write exception for {item.role} names a role this check does not use")
    data = check.model_dump()
    data["writes_data"] = writes
    data["data_changes"] = list(plan.data_changes)
    data["automatic"] = has_checks(plan)
    data["roles_used"] = [name for name in dict.fromkeys([check.role, *(s.as_role for s in plan.steps)]) if name]
    data["questions"] = list(plan.clarifications)
    return data


def has_checks(plan: ScenarioPlan) -> bool:
    return bool(plan.expectations) or any(
        step.expect_text or step.forbid_text or any(
            action.type in CHECK_ACTIONS or (action.type == "api_check" and action.checks) for action in step.actions)
        for step in plan.steps)


def fingerprint(data: dict, roles: dict[str, dict]) -> str:
    """What a person approves: the check and the sign-in of every role it uses."""
    content = {key: data.get(key) for key in CheckIn.model_fields if key not in ARRANGE_ONLY}
    content["sign_in"] = {name: roles.get(name) for name in data.get("roles_used") or []}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def same_content(old: dict, new: dict) -> bool:
    """Whether two stored checks say the same thing. Checks saved before a field existed count as having its default."""
    return all(old.get(key, field.get_default(call_default_factory=True)) == new.get(key)
               for key, field in CheckIn.model_fields.items())


def approval_problem(data: dict, roles: dict[str, dict]) -> str | None:
    if data.get("questions"):
        return f"Resolve the open question: {data['questions'][0]}"
    missing = [name for name in data.get("roles_used") or [] if name not in roles]
    if missing:
        return f"Set up the role {missing[0]} first"
    if not data.get("role") and data.get("roles_used"):
        return "Choose the role this check starts with"
    if not data.get("automatic") and not data.get("review") and not data.get("expected"):
        return "Add an expected result, or mark the check for review"
    return None


def run_code() -> str:
    """A short code that keeps the names made by one run of a check apart from every other run."""
    return "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(4))


def _placeholders(value, record: str, code: str, digits: str, today: date):
    if isinstance(value, dict):
        return {key: _placeholders(item, record, code, digits, today) for key, item in value.items()}
    if isinstance(value, list):
        return [_placeholders(item, record, code, digits, today) for item in value]
    if not isinstance(value, str) or "{{" not in value:
        return value
    value = value.replace("{{record_name}}", record).replace("{{record_code}}", record_code(record))
    value = value.replace("{{run}}", code).replace("{{run_digits}}", digits).replace("{{spaces}}", "   ")
    return re.sub(r"\{\{today([+-]\d{1,4})?\}\}", lambda m: (today + timedelta(days=int(m.group(1) or 0))).isoformat(), value)


def live_plan(data: dict, record: str, code: str = "") -> LivePlan:
    plan = compile_steps(data["title"], data["steps"])
    body = plan.live_dict()
    digits = "".join(secrets.choice("0123456789") for _ in range(9))
    code = code or run_code()
    for key in ("steps", "inputs"):
        body[key] = _placeholders(body[key], record, code, digits, date.today())
    try:
        return parse_plan(body)
    except LivePlanError as exc:
        raise UatTestError(str(exc)) from exc


def steps_from_plan(plan: ScenarioPlan) -> str:
    try:
        text = plan_to_text(plan)
    except ScenarioPlanError as exc:
        raise UatTestError(f"This flow cannot be copied as step lines: {exc}") from exc
    lines = [line for line in text.splitlines() if not re.match(r"^(Title|Role|Demo):", line)]
    return "\n".join(lines).strip()


TEMPLATES = {
    "workflow": ("Workflow", "Open /orders as Orders\nClick New order\nPick Dealer = {{record_name}}\nWrites: creates a draft order\n"
                 "Click Save\nExpect message saved\nRemember page as order_page"),
    "valid_entry": ("Valid entry", "Open /customers as Customers\nClick Add\nFill Name = {{record_name}}\nWrites: creates a customer\n"
                    "Click Save\nExpect {{record_name}}"),
    "invalid_entry": ("Invalid entry", "Open /customers as Customers\nClick Add\nFill Name = {{record_name}}\nFill Email = not-an-email\n"
                      "Writes: tries to save an invalid customer\nExpect refusal\nClick Save\nExpect message email"),
    "limit": ("Limit check", "Open /orders as Orders\nClick New order\nFill Quantity = 0\nWrites: tries to save a zero quantity\n"
              "Expect refusal\nClick Save\nExpect message quantity"),
    "access": ("Access", "Open / as Home\nExpect menu Orders\nExpect no button Settings"),
    "consistency": ("Data accuracy", "Open /orders as Orders\nCapture orders_total after Total\nOpen /dashboard as Dashboard\n"
                    "Capture dashboard_total after Orders\nCompare dashboard_total equals $orders_total"),
    "handover": ("Workflow", "Open /orders as Create order\nClick New order\nFill Reference = {{record_name}}\nWrites: creates an order\n"
                 "Click Submit\nRemember page as order_page\nSwitch to Manager\nOpen ${order_page} as Approve order\n"
                 "Writes: approves the order\nClick Approve\nConfirm Approve\nExpect Approved"),
    "observe": ("Ease of use", "Open / as Home\nScreenshot Home screen"),
}


def templates() -> list[dict]:
    labels = {"workflow": "Workflow", "valid_entry": "Valid entry", "invalid_entry": "Invalid entry", "limit": "Limit check",
              "access": "Access check", "consistency": "Data consistency", "handover": "Handover between roles",
              "observe": "Look and review"}
    return [{"id": key, "label": labels[key], "type": kind, "steps": steps, "review": key == "observe"}
            for key, (kind, steps) in TEMPLATES.items()]


def _cell(value) -> str:
    return "" if value is None else str(value).strip()


def read_workflow(filename: str, data: bytes) -> list[dict]:
    """Workflow steps from a workbook or CSV with a Step column and an Action column."""
    suffix = Path(filename).suffix.lower()
    sheets: list[tuple[str, list[list[str]]]] = []
    if suffix == ".csv":
        try:
            rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        except (UnicodeDecodeError, csv.Error) as exc:
            raise UatTestError("This CSV file could not be read") from exc
        sheets.append((Path(filename).stem, rows))
    elif suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        try:
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001 - any unreadable workbook is a user error
            raise UatTestError("This workbook could not be read") from exc
        try:
            for sheet in book.worksheets[:80]:
                rows = [[_cell(v) for v in row[:20]] for row in sheet.iter_rows(max_row=3000, values_only=True)]
                sheets.append((sheet.title, rows))
        finally:
            book.close()
    else:
        raise UatTestError("Upload the workflow as an .xlsx or .csv file")

    detailed: list[dict] = []
    overview: list[dict] = []
    for name, rows in sheets:
        title = name
        for row in rows[:5]:
            first = next((v for v in row if v), "")
            found = re.match(r"module\s+(\d+)\s*[:.-]\s*(.+)", first, re.I)
            if found:
                title = f"{found.group(1)}. {found.group(2)}"
                break
        header = None
        for row in rows:
            lowered = [v.lower() for v in row]
            if header is None:
                step_at = next((i for i, v in enumerate(lowered) if re.fullmatch(r"(step|step no\.?|step #|#|no\.?)", v)), None)
                action_at = next((i for i, v in enumerate(lowered) if re.search(r"action|what you need|task|activity|description", v)), None)
                if step_at is not None and action_at is not None:
                    find = lambda rx: next((i for i, v in enumerate(lowered) if re.search(rx, v)), None)  # noqa: E731
                    header = {"step": step_at, "action": action_at, "module": find(r"^module"),
                              "who": find(r"who|role|actor"), "done": find(r"done when|result|status|expected")}
                continue
            get = lambda key: row[header[key]].strip() if header[key] is not None and header[key] < len(row) else ""  # noqa: E731
            number, action = get("step"), get("action")
            if not action or not re.fullmatch(r"\d+(\.\d+)?\.?", number):
                if any(row) and not number.isdigit():
                    header = None
                continue
            number = number.rstrip("0").rstrip(".") if number.endswith(".0") else number.rstrip(".")
            entry = {"module": (get("module") or title)[:160], "step": number[:20], "action": action[:400],
                     "who": get("who")[:120], "done_when": get("done")[:400]}
            (overview if header["module"] is not None else detailed).append(entry)
    found_steps = detailed or overview
    if not found_steps:
        raise UatTestError("No workflow steps were found. The file needs a 'Step' column and an 'Action' column.")
    return found_steps[:2000]


def signals(steps: list[dict]) -> list[str]:
    """Rule-based hints for the reviewer. They never decide a result."""
    out: list[str] = []
    for step in steps:
        capture = step.get("capture") or {}
        name = step.get("name") or "Screen"
        if (step.get("load_ms") or 0) > 8000:
            out.append(f"{name}: the screen took {step['load_ms'] / 1000:.0f} s to load")
        menu = [item.lower() for item in capture.get("menu") or []]
        twice = [item for item, count in Counter(menu).items() if count > 1]
        if twice:
            out.append(f"{name}: menu item shown more than once: {', '.join(twice[:3])}")
        if capture.get("failed_reads"):
            out.append(f"{name}: data requests failed: {', '.join(capture['failed_reads'][:3])}")
        text = capture.get("text") or ""
        odd = re.search(r"\b(undefined|NaN|\[object Object\]|null)\b", text)
        if odd:
            out.append(f"{name}: the screen shows \"{odd.group(1)}\"")
    return list(dict.fromkeys(out))[:12]


def outcome_text(status: str, steps: list[dict], logs: str) -> str:
    failed = [f"{check['label']}: {check.get('detail') or ''}".strip(": ")
              for step in steps for check in step.get("checks") or [] if check.get("result") == "FAIL"]
    if failed:
        return "; ".join(failed)[:4000]
    errors = [step["error"] for step in steps if step.get("error")]
    if errors:
        return errors[0][:4000]
    pending = [check.get("detail") or check["label"] for step in steps for check in step.get("checks") or []
               if check.get("result") == "NEEDS_EXPECTATION"]
    if pending:
        return "; ".join(pending)[:4000]
    if status == "PASS":
        return "All checks passed."
    lines = [line for line in logs.splitlines() if line.strip()]
    return (lines[-1] if lines else status)[:4000]


def initial_review(data: dict, status: str, actual: str) -> dict:
    """Automatic results. Anything unclear waits for a person."""
    if status == "BLOCKED":
        return {"result": "blocked", "severity": None, "actual": actual, "suggestion": "", "by": "runner"}
    if status == "PASS" and data.get("automatic") and not data.get("review"):
        return {"result": "pass", "severity": None, "actual": actual, "suggestion": "", "by": "runner"}
    return {"result": None, "severity": None, "actual": actual, "suggestion": "", "by": None}


def suggestion_prompt(data: dict, run: dict) -> str:
    screens = []
    for step in (run.get("steps") or [])[:6]:
        capture = step.get("capture") or {}
        screens.append({"screen": step.get("name"), "status": step.get("status"), "error": step.get("error"),
                        "checks": [f"{c.get('result')} {c.get('label')}: {c.get('detail')}" for c in (step.get("checks") or [])[:15]],
                        "text": (capture.get("text") or "")[:1200], "messages": capture.get("messages") or []})
    return ("You help a QA tester review one UAT check. Use only the evidence below. Reply with JSON: "
            '{"result": "pass|fail|improve|info|blocked", "severity": "critical|high|medium|low|null", '
            '"actual": "what happened in one or two sentences", "suggestion": "what to change, or empty"}.\n'
            f"Check: {data.get('title')}\nExpected: {data.get('expected')}\nEvidence: {json.dumps(screens, ensure_ascii=False)}")


def parse_suggestion(raw: str) -> dict:
    try:
        body = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise UatTestError("The local model did not return a usable suggestion") from exc
    if not isinstance(body, dict) or body.get("result") not in uat_results.RESULTS:
        raise UatTestError("The local model did not return a usable suggestion")
    severity = body.get("severity") if body.get("severity") in uat_results.SEVERITIES else None
    return {"result": body["result"], "severity": severity, "actual": str(body.get("actual") or "")[:1000],
            "suggestion": str(body.get("suggestion") or "")[:1000]}


def coverage_for(settings: dict, checks: list[dict]) -> list[dict]:
    """Each workflow step's state from the checks linked to it."""
    linked: dict[tuple[str, str], list[dict]] = {}
    for check in checks:
        d = check["definition"]
        steps = {(d["workflow_module"], d.get("workflow_step") or "")} if d.get("workflow_module") else set()
        steps |= {tuple(c[5:].rsplit("|", 1)) for c in d.get("covers") or [] if c.startswith("step:") and "|" in c}
        for step in steps:
            linked.setdefault(step, []).append(check)
    out = []
    for step in settings.get("coverage") or []:
        mine = linked.get((step["module"], step.get("step") or ""), [])
        ran = [c for c in mine if c["run_status"] in {"done"} and (c["review"].get("result") or "") != "blocked"]
        state = "not_run" if not ran else "done" if len(ran) == len(mine) else "partial"
        failed = sum(1 for c in ran if c["review"].get("result") == "fail")
        note = f"{len(ran)} of {len(mine)} checks run" + (f", {failed} failed" if failed else "") if mine else "No checks linked"
        out.append({"module": step["module"], "step": step.get("step") or "", "action": step.get("action") or "",
                    "state": state, "note": note})
    return out


def access_matrix(checks: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for check in checks:
        d = check["definition"]
        if not d.get("group"):
            continue
        row = groups.setdefault(d["group"], {"group": d["group"], "title": d["title"], "module": d["module"], "roles": {}})
        row["roles"][d.get("role") or ""] = {"access": d.get("access") or "", "result": check["review"].get("result"),
                                             "run_status": check["run_status"], "check_id": check["id"]}
    return list(groups.values())


def publishable(round_id: str, title: str, environment: str, settings: dict, state: dict, checks: list[dict],
                tested_on: str) -> tuple[dict, list[tuple[str, str]]]:
    """The UAT Results file for a reviewed round, and (source, target) screenshot names to copy."""
    cases, copies = [], []
    for check in checks:
        review = check["review"]
        if not review.get("result"):
            continue
        d = check["definition"]
        shots = []
        for number, shot in enumerate((check["run"].get("screenshots") or [])[:10], 1):
            target = f"{check['ref']}-{number}.png"
            copies.append((shot["file"], target))
            shots.append(target)
        cases.append({
            "id": check["ref"], "ref": check["ref"], "module": d["module"], "title": d["title"],
            "result": review["result"], "severity": review.get("severity") if review["result"] in {"fail", "improve"} else None,
            "type": d.get("type") or "", "role": d.get("role") or "", "expected": d.get("expected") or "",
            "actual": review.get("actual") or "", "suggestion": review.get("suggestion") or "",
            "steps": [line.strip()[:1000] for line in d["steps"].splitlines() if line.strip()][:100],
            "screenshots": shots,
        })
    if not cases:
        raise UatTestError("Run and review at least one check before publishing")
    urgent = [f"{c['ref']} {c['title']}: {c['actual']}"[:1000] for c in cases
              if c["result"] == "fail" and c["severity"] in {"critical", "high"}][:30]
    counts = Counter(c["result"] for c in cases)
    summary = settings.get("summary") or (
        f"{len(cases)} checks: {counts['pass']} passed, {counts['fail']} failed, {counts['improve']} can improve, "
        f"{counts['info']} observations, {counts['blocked']} blocked.")
    records = [{"module": (r.get("module") or "")[:120], "name": r["name"][:200]} for r in state.get("records") or []][:2000]
    body = {
        "format": "pios-uat-results", "version": 1, "round_key": f"pios-{round_id}", "title": title,
        "tested_on": tested_on, "environment": environment[:200], "scope": settings.get("scope") or "",
        "basis": settings.get("basis") or "", "summary": summary, "urgent": urgent, "cases": cases,
        "coverage": coverage_for(settings, checks), "records": records,
        **{key: [line for line in settings.get(key) or [] if line] for key in
           ("improvements", "observations", "questions", "remaining", "notes")},
    }
    return uat_results._parse(json.dumps(body).encode()), copies


def compare(current: list[dict], previous: list[dict]) -> dict:
    """Changes between two rounds, matching checks by module, role and title."""
    key = lambda c: (c["module"].lower(), (c.get("role") or "").lower(), c["title"].lower())  # noqa: E731
    before = {key(c): c for c in previous}
    after = {key(c): c for c in current}
    out: dict[str, list] = {"fixed": [], "new_failures": [], "still_failing": [], "added": [], "removed": []}
    for k, c in after.items():
        old = before.get(k)
        line = {"ref": c.get("ref"), "title": c["title"], "module": c["module"], "role": c.get("role") or "",
                "before": old["result"] if old else None, "after": c["result"]}
        if old is None:
            out["added"].append(line)
        elif old["result"] == "fail" and c["result"] == "pass":
            out["fixed"].append(line)
        elif old["result"] != "fail" and c["result"] == "fail":
            out["new_failures"].append(line)
        elif old["result"] == "fail" and c["result"] == "fail":
            out["still_failing"].append(line)
    out["removed"] = [{"ref": c.get("ref"), "title": c["title"], "module": c["module"], "role": c.get("role") or "",
                       "before": c["result"], "after": None} for k, c in before.items() if k not in after]
    return out


def build_report(kind: str, project: str, results: dict, image) -> bytes:
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    summary = uat_results.summarize(results)
    cases = results["cases"]
    heading = "UAT validation report" if kind == "validation" else "Developer action required"
    doc.add_heading(f"{project}: {heading}", 0)
    doc.add_paragraph(" · ".join(x for x in (results["title"], results.get("tested_on"), results.get("environment")) if x))

    def table(head: list[str], rows: list[list]) -> None:
        t = doc.add_table(rows=1, cols=len(head))
        t.style = "Light Grid Accent 1"
        for i, h in enumerate(head):
            t.rows[0].cells[i].text = h
        for row in rows:
            cells = t.add_row().cells
            for i, value in enumerate(row):
                cells[i].text = str(value)

    def detail(case: dict, shots: bool) -> None:
        doc.add_heading(f"{case['ref']} {case['title']}", 3)
        doc.add_paragraph(" · ".join(x for x in (case["module"], case.get("role"), case.get("type"),
                                                 (case.get("severity") or "").capitalize()) if x))
        for label, key in (("Expected", "expected"), ("Actual", "actual"), ("Action required", "suggestion")):
            if case.get(key):
                p = doc.add_paragraph()
                p.add_run(f"{label}: ").bold = True
                p.add_run(case[key])
        if shots:
            for name in case.get("screenshots", [])[-1:]:
                path = image(name)
                if path:
                    try:
                        doc.add_picture(str(path), width=Inches(6))
                    except Exception:  # noqa: BLE001 - a bad image should not stop the report
                        pass

    order = {name: i for i, name in enumerate(uat_results.SEVERITIES)}
    fails = sorted((c for c in cases if c["result"] == "fail"), key=lambda c: order.get(c.get("severity"), 9))
    improves = [c for c in cases if c["result"] == "improve"]
    if kind == "validation":
        doc.add_heading("Summary", 1)
        doc.add_paragraph(results.get("summary") or "")
        r = summary["results"]
        table(["Checks", "Passed", "Failed", "Can improve", "Observations", "Blocked"],
              [[summary["total"], r["pass"], r["fail"], r["improve"], r["info"], r["blocked"]]])
        if len(summary["roles"]) > 1:
            doc.add_heading("By role", 1)
            table(["Role", "Checks", "Passed", "Failed", "Can improve", "Blocked"],
                  [[x["role"], x["total"], x["pass"], x["fail"], x["improve"], x["blocked"]] for x in summary["roles"]])
        doc.add_heading("By module", 1)
        table(["Module", "Checks", "Passed", "Failed", "Can improve", "Blocked"],
              [[x["module"], x["total"], x["pass"], x["fail"], x["improve"], x["blocked"]] for x in summary["modules"]])
        if results.get("coverage"):
            doc.add_heading("Workflow coverage", 1)
            labels = {"done": "Done", "partial": "Partly checked", "not_run": "Not run"}
            table(["Module", "Step", "Status", "Note"],
                  [[s["module"], f"{s['step']}. {s['action']}".strip(". "), labels[s["state"]], s.get("note") or ""]
                   for s in results["coverage"]])
        doc.add_heading("Failed checks", 1)
        for case in fails:
            detail(case, True)
        if not fails:
            doc.add_paragraph("No checks failed.")
        doc.add_heading("All checks", 1)
        table(["ID", "Check", "Role", "Module", "Result"],
              [[c["ref"], c["title"], c.get("role") or "", c["module"], c["result"].capitalize()] for c in cases])
    else:
        doc.add_heading(f"Bugs ({len(fails)})", 1)
        table(["ID", "Priority", "Check", "Role", "Module"],
              [[c["ref"], (c.get("severity") or "Unrated").capitalize(), c["title"], c.get("role") or "", c["module"]] for c in fails])
        for case in fails:
            detail(case, True)
        doc.add_heading(f"Improvements ({len(improves)})", 1)
        for case in improves:
            detail(case, False)
        for title, key in (("Improvements across the application", "improvements"), ("Questions", "questions"),
                           ("Observations", "observations")):
            if results.get(key):
                doc.add_heading(title, 1)
                for line in results[key]:
                    doc.add_paragraph(line, style="List Number")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
