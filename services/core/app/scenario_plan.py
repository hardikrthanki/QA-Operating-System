"""Scenario plans: a business flow written in plain language, turned into data that a person reviews and approves.

A plan is data only, never code. It compiles into the same LivePlan that the Live QA runner already executes, and it
compiles only when a person has approved this exact version (see `fingerprint`). Any edit after approval changes the
fingerprint, so the old approval no longer applies.

Expectations come from one of two places:
- `user`: written by the tester in the plan itself.
- `agent_suggested`: proposed by a local model. The model may only suggest an expectation that quotes the tester's own
  words (`source_ref`). Anything else is turned into an open question, so the model cannot invent expected values.

Calculations are checked through the project's test profile rules (`Compare <value> matches_rule <rule>`); a model may
only keep clicks and fields the tester quoted; and plans do not create Execution rows.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .live_runner import MAX_STEPS, VALUE_NAME, LiveStep, LivePlan, LivePlanError, parse_plan


RECORD_NAME = re.compile(r"[A-Za-z0-9 _.-]{1,60}")


def record_code(record: str) -> str:
    """Short code for `{{record_code}}`: lowercase, hyphenated and 13 characters, so it fits code fields (max 20)."""
    digits = re.sub(r"\D", "", record)
    tail = digits[-10:] if len(digits) >= 6 else hashlib.sha256(record.encode("utf-8")).hexdigest()[:10]
    return f"qt-{tail}"


class ScenarioPlanError(ValueError):
    """Raised for a plan that cannot be saved, approved or run. The message is safe to show to the user."""


class PlanStep(LiveStep):
    model_config = ConfigDict(extra="forbid")
    purpose: str = Field(min_length=1, max_length=300)
    modules: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("modules")
    @classmethod
    def _modules(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value.strip()]
        if any(len(value) > 80 for value in cleaned):
            raise ValueError("Each module name must be 80 characters or fewer")
        return cleaned


class Expectation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=40)
    step: str = Field(min_length=1, max_length=120)
    kind: Literal["screen_text", "screen_hidden"]
    text: str = Field(min_length=1, max_length=200)
    statement: str = Field(min_length=1, max_length=300)
    source: Literal["user", "agent_suggested"]
    # Where the expected value comes from: for user expectations a note; for agent suggestions, the exact words
    # the tester wrote that give the value.
    source_ref: str = Field(min_length=1, max_length=300)
    status: Literal["pending_review", "approved"] = "pending_review"

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not VALUE_NAME.fullmatch(value):
            raise ValueError("Expectation id uses lowercase letters, digits and underscores, starting with a letter")
        return value


class ScenarioPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    business_flow: str = Field(min_length=1, max_length=2000)
    mode: Literal["read_only", "full"] = "read_only"
    record_prefix: str = Field(default="QA-TEST", min_length=2, max_length=24)
    login_role: str | None = Field(default=None, max_length=40)
    demo_account: str | None = Field(default=None, max_length=60)
    inputs: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=30)
    test_data: list[str] = Field(default_factory=list, max_length=30)
    steps: list[PlanStep] = Field(min_length=1, max_length=MAX_STEPS)
    expectations: list[Expectation] = Field(default_factory=list, max_length=80)
    clarifications: list[str] = Field(default_factory=list, max_length=30)
    # Shown to the approver before any step that writes data runs.
    data_changes: list[str] = Field(default_factory=list, max_length=20)
    status: Literal["draft", "approved"] = "draft"
    approved_fingerprint: str | None = None

    @field_validator("record_prefix")
    @classmethod
    def _qa_prefix(cls, value: str) -> str:
        # Standing rule: PIOS only creates or changes records that carry the QA-TEST prefix.
        if not value.upper().startswith("QA-TEST"):
            raise ValueError("Record prefix must start with QA-TEST so only test records are created or changed")
        return value

    @field_validator("inputs")
    @classmethod
    def _inputs(cls, values: dict) -> dict:
        for name, value in values.items():
            if not VALUE_NAME.fullmatch(name):
                raise ValueError(f"Input name '{name}' must use lowercase letters, digits and underscores")
            if isinstance(value, str) and len(value) > 200:
                raise ValueError("An input value must be 200 characters or fewer")
        return values

    @field_validator("test_data", "clarifications", "data_changes")
    @classmethod
    def _lines(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value.strip()]
        if any(len(value) > 300 for value in cleaned):
            raise ValueError("Each line must be 300 characters or fewer")
        return cleaned

    @model_validator(mode="after")
    def _consistent(self) -> "ScenarioPlan":
        names = [step.name for step in self.steps]
        if len(set(names)) != len(names):
            raise ValueError("Each step needs a unique name")
        ids = [item.id for item in self.expectations]
        if len(set(ids)) != len(ids):
            raise ValueError("Each expectation needs a unique id")
        for item in self.expectations:
            if item.step not in names:
                raise ValueError(f"Expectation '{item.id}' points at step '{item.step}', which is not in this plan")
        if any(step.writes_data for step in self.steps) and not self.data_changes:
            raise ValueError("A plan with a step that writes data must list what those writes change (data_changes)")
        if any(step.writes_data for step in self.steps) and self.mode != "full":
            raise ValueError("A step that writes data needs mode 'full'")
        # Compile now, so a plan that the runner would refuse (for example a destructive click on an unprefixed record)
        # is rejected at save time rather than at run time.
        try:
            parse_plan(self.live_dict())
        except LivePlanError as exc:
            raise ValueError(str(exc)) from exc
        return self

    def live_dict(self) -> dict:
        steps = []
        for step in self.steps:
            data = step.model_dump(mode="json", exclude={"purpose", "modules"})
            own = [item for item in self.expectations if item.step == step.name]
            data["expect_text"] = [*step.expect_text, *(item.text for item in own if item.kind == "screen_text")]
            data["forbid_text"] = [*step.forbid_text, *(item.text for item in own if item.kind == "screen_hidden")]
            steps.append(data)
        return {
            "login_role": self.login_role,
            "demo_account": self.demo_account,
            "mode": self.mode,
            "record_prefix": self.record_prefix,
            "inputs": self.inputs,
            "steps": steps,
        }

    def fingerprint(self) -> str:
        """Hash of everything a person reviews. Approval status is excluded, so approving does not change it."""
        data = self.model_dump(mode="json", exclude={"status", "approved_fingerprint"})
        for item in data["expectations"]:
            item.pop("status", None)
        # Fields added later are left out while unset, so plans approved before they existed keep their approval.
        for step in data["steps"]:
            for action in step["actions"]:
                if action.get("match") is None:
                    action.pop("match", None)
        return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def open_items(self) -> list[str]:
        """What must be resolved before approval. Pending expectations are not listed here: approving reviews them."""
        items = [f"Open question: {text}" for text in self.clarifications]
        covered = {item.step for item in self.expectations}
        # A step is also covered by its own screen checks or by data checks (API checks and comparisons).
        covered |= {step.name for step in self.steps if step.expect_text or step.forbid_text or any(
            action.type in {"compare", "rows_check"} or (action.type == "api_check" and action.checks) for action in step.actions)}
        items += [f"Step '{step.name}' has no expected result yet" for step in self.steps if step.name not in covered]
        return items

    def pending_count(self) -> int:
        return sum(1 for item in self.expectations if item.status != "approved")

    def approve(self, fingerprint: str, confirm_data_changes: bool) -> None:
        if fingerprint != self.fingerprint():
            raise ScenarioPlanError("This plan changed after you reviewed it. Review the current version, then approve it again.")
        items = self.open_items()
        if items:
            raise ScenarioPlanError("Resolve these before approving: " + "; ".join(items))
        if any(step.writes_data for step in self.steps) and not confirm_data_changes:
            raise ScenarioPlanError("Confirm the data changes listed for this plan. This plan writes data.")
        self.status = "approved"
        self.approved_fingerprint = fingerprint
        for item in self.expectations:
            item.status = "approved"

    def to_live_plan(self, shared_record_name: str | None = None) -> LivePlan:
        if self.status != "approved" or self.approved_fingerprint != self.fingerprint():
            raise ScenarioPlanError("Approve this plan before running it.")
        if self.pending_count():
            raise ScenarioPlanError("Some expected results are still waiting for review.")
        data = self.live_dict()
        if shared_record_name is not None:
            record = shared_record_name.strip()
            if not RECORD_NAME.fullmatch(record) or not record.upper().startswith("QA-TEST"):
                raise ScenarioPlanError("Shared record name must start with QA-TEST and use only letters, digits, spaces, "
                                        "dots, hyphens or underscores (60 characters or fewer).")
            # The name holds no quote or backslash, so it can be placed inside the JSON text safely.
            text = json.dumps(data["steps"]).replace("{{record_name}}", record)
            data["steps"] = json.loads(text.replace("{{record_code}}", record_code(record)))
        try:
            return parse_plan(data)
        except LivePlanError as exc:
            raise ScenarioPlanError(str(exc)) from exc


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def plan_from_model_output(raw: object, description: str) -> ScenarioPlan:
    """Validates a local model's draft and strips everything the tester did not write.

    Kept from the model: step names, paths, purposes, module names and expectations whose `source_ref` and `text`
    both appear in the tester's description. Dropped or turned into open questions: anything else, including
    actions, inputs, login settings, the record prefix and expected text attached to a step (those become questions).
    """
    if not isinstance(raw, dict):
        raise ScenarioPlanError("The local model did not return a plan object. Try again, or write the plan directly.")
    source_text = _normal(description)

    def quoted(value: object) -> bool:
        needle = _normal(str(value or ""))
        return bool(needle) and needle in source_text

    questions = [str(text).strip() for text in raw.get("clarifications") or [] if str(text).strip()]
    steps: list[dict] = []
    for step in raw.get("steps") or []:
        if not isinstance(step, dict):
            continue
        for key in ("expect_text", "forbid_text"):
            for text in step.get(key) or []:
                questions.append(f"Confirm or add as an expected result for '{step.get('name')}': {text}")
        actions: list[dict] = []
        for action in step.get("actions") or []:
            if not isinstance(action, dict):
                continue
            kind = action.get("type")
            value = action.get("value")
            value_ok = value in (None, "", "{{record_name}}") or quoted(value)
            if kind == "click" and quoted(action.get("target")):
                actions.append({"type": "click", "target": str(action["target"])})
            elif kind in {"fill", "select"} and quoted(action.get("label")) and value_ok:
                actions.append({"type": kind, "label": str(action["label"]), "value": str(value or "")})
            elif kind == "wait":
                actions.append({"type": "wait", "ms": 1000})
            else:
                questions.append(f"Add this action yourself if it is right for '{step.get('name')}': "
                                 f"{kind} {action.get('target') or action.get('label') or ''}".strip())
        steps.append({
            **{k: v for k, v in step.items() if k in {"name", "path", "purpose", "modules", "writes_data"}},
            "purpose": step.get("purpose") or step.get("name") or "",
            "actions": actions, "expect_text": [], "forbid_text": [],
        })

    kept: list[dict] = []
    for item in raw.get("expectations") or []:
        if not isinstance(item, dict):
            continue
        if quoted(item.get("source_ref")) and quoted(item.get("text")):
            kept.append({**item, "source": "agent_suggested", "status": "pending_review"})
        else:
            questions.append(f"Needs a value from you: {item.get('statement') or item.get('text') or 'an expected result'}")

    test_data: list[str] = []
    for line in raw.get("test_data") or []:
        if quoted(line):
            test_data.append(str(line))
        else:
            questions.append(f"Needs a value from you (test data): {line}")

    data = {
        "title": raw.get("title") or "Untitled scenario",
        "business_flow": description,
        # A draft that writes data is marked full; nothing runs until a person approves it.
        "mode": "full" if any(s.get("writes_data") for s in steps) else "read_only",
        "record_prefix": "QA-TEST",
        "login_role": None,
        "demo_account": None,
        "inputs": {},
        "test_data": test_data,
        "steps": steps,
        "expectations": kept,
        "clarifications": questions,
        "data_changes": [str(line) for line in raw.get("data_changes") or [] if str(line).strip()],
        "status": "draft",
        "approved_fingerprint": None,
    }
    try:
        return ScenarioPlan.model_validate(data)
    except ValidationError as exc:
        message = exc.errors()[0]["msg"].replace("Value error, ", "")
        raise ScenarioPlanError(f"The draft plan is not valid: {message}. Edit the description or write the plan directly.") from exc


DRAFT_PROMPT = """You turn a QA tester's plain-language business flow into a test plan. Output JSON only.

Rules:
- Use only the steps the tester described. Do not add steps.
- Never invent expected values, amounts, dates, rules or record names. If a value or rule is missing, add a short question to "clarifications" instead.
- An expectation may only state a value the tester wrote. For each one set "source_ref" to the exact words from the tester's text that give that value.
- "actions" may only use {"type": "click", "target": button text}, {"type": "fill", "label": field label, "value": text},
  {"type": "select", "label": field label, "value": option} or {"type": "wait"}, and only with button, field and value
  words the tester wrote. Use "{{record_name}}" as the value for the name of a record the test creates.
- "writes_data" is true only for a step that creates, changes or deletes records. Such a step must be listed in "data_changes".
- Paths start with / and stay on the same website. Do not include URLs, code, selectors or credentials.

Schema:
{"title": str, "mode": "read_only" or "full", "record_prefix": "QA-TEST", "inputs": {}, "test_data": [str],
 "steps": [{"name": str, "path": str, "purpose": str, "modules": [str], "writes_data": bool, "actions": [object],
            "expect_text": [str], "forbid_text": [str]}],
 "expectations": [{"id": str, "step": str, "kind": "screen_text" or "screen_hidden", "text": str, "statement": str,
                   "source": "agent_suggested", "source_ref": str}],
 "clarifications": [str], "data_changes": [str]}

Tester's description:
<<<
{description}
>>>
"""


def draft_prompt(description: str) -> str:
    return DRAFT_PROMPT.replace("{description}", description)


def parse_model_json(text: str) -> object:
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ScenarioPlanError("The local model did not return valid JSON. Try again, or write the plan directly.") from exc


_WRITE_VERBS = re.compile(r"\b(save|create|submit|update|delete|remove|deactivate|approve|reject|confirm)\b", re.I)


def parse_text_flow(text: str, title: str | None = None, login_role: str | None = None) -> ScenarioPlan:
    """Deterministic parser: turns a simple numbered/line-by-line user flow into a draft ScenarioPlan (no LLM needed).

    Supported lines:
      Title: <name>   |   Role: <role>   |   Demo: <account>   |   Input <name> = <value>
      Open /path [as Step Name]
      Click <button or link>   |   Fill <field label> = <value>   |   Select <field label> = <value>   |   Wait <ms>
      Writes: <what this step changes>        (marks the current step as writing data)
      Expect <text>   |   Forbid <text>
      Capture <name> after <label on screen>  |   Capture <name> = <pattern with one (group)>
      API /path save <name> = <field.path>    |   API /path check <field.path> <op> [value]
      Compare <name> <op> [value] [from <saved name>]
    Ops: equals, not_equals, contains, empty, not_empty, increased_by <n> from <name>, unchanged from <name>,
    matches_rule <rule name> (the rule's formula and source come from the project's test profile).
    """
    raw_lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not raw_lines:
        raise ScenarioPlanError("Paste at least one step (for example: Open /zones, Expect Zones).")

    parsed_title = (title or "").strip()
    parsed_role = (login_role or "").strip() or None
    parsed_demo: str | None = None
    steps: list[dict] = []
    expectations: list[dict] = []
    data_changes: list[str] = []
    inputs: dict[str, object] = {}
    questions: list[str] = []

    def ensure_step() -> dict:
        if not steps:
            steps.append({"name": "Step 1", "path": "/", "purpose": "Open screen", "writes_data": False, "actions": []})
        return steps[-1]

    for raw in raw_lines:
        line = re.sub(r"^\d+[\.\)\-:]\s*", "", raw).strip()
        low = line.lower()
        if low.startswith("title:"):
            parsed_title = line.split(":", 1)[1].strip()
            continue
        if low.startswith("role:") or low.startswith("user:"):
            parsed_role = line.split(":", 1)[1].strip() or None
            continue
        if low.startswith("demo:"):
            parsed_demo = line.split(":", 1)[1].strip() or None
            continue

        open_match = re.match(r"^(?:open|go to|visit|navigate to)\s+(/\S*)(?:\s+(?:as|-|:)\s+(.+))?$", line, re.I)
        if open_match:
            path = open_match.group(1).strip()
            name = (open_match.group(2) or "").strip() or f"Step {len(steps) + 1} ({path})"
            steps.append({"name": name[:120], "path": path, "purpose": f"Open {path}", "writes_data": False, "actions": []})
            continue

        click_match = re.match(r"^(?:click|press|tap)\s+(.+)$", line, re.I)
        if click_match:
            step = ensure_step()
            target = click_match.group(1).strip().strip("\"'")
            step["actions"].append({"type": "click", "target": target})
            if _WRITE_VERBS.search(target):
                step["writes_data"] = True
                data_changes.append(f"Step '{step['name']}': clicks '{target}'")
            continue

        fill_match = re.match(r"^(?:fill|type|enter)\s+([^=:]+?)\s*[=:]\s*(.+)$", line, re.I)
        if fill_match:
            step = ensure_step()
            label = fill_match.group(1).strip().strip("\"'")
            value = fill_match.group(2).strip().strip("\"'")
            step["actions"].append({"type": "fill", "label": label, "value": value})
            continue

        select_match = re.match(r"^(?:select|choose)\s+([^=:]+?)\s*[=:]\s*(.+)$", line, re.I)
        if select_match:
            step = ensure_step()
            label = select_match.group(1).strip().strip("\"'")
            value = select_match.group(2).strip().strip("\"'")
            step["actions"].append({"type": "select", "label": label, "value": value})
            continue

        wait_match = re.match(r"^wait\s+(\d+)\s*(?:ms)?$", line, re.I)
        if wait_match:
            step = ensure_step()
            step["actions"].append({"type": "wait", "ms": max(100, min(10000, int(wait_match.group(1))))})
            continue

        writes_match = re.match(r"^writes?:\s*(.+)$", line, re.I)
        if writes_match:
            step = ensure_step()
            step["writes_data"] = True
            data_changes.append(f"Step '{step['name']}': {writes_match.group(1).strip()}")
            continue

        input_match = re.match(r"^input\s+([a-z][a-z0-9_]*)\s*=\s*(.+)$", line, re.I)
        if input_match:
            inputs[input_match.group(1).lower()] = _plain_value(input_match.group(2))
            continue

        capture_after = re.match(r"^capture\s+([a-z][a-z0-9_]*)\s+after\s+(.+)$", line, re.I)
        capture_regex = re.match(r"^capture\s+([a-z][a-z0-9_]*)\s*=\s*(.+)$", line, re.I)
        if capture_after or capture_regex:
            step = ensure_step()
            if capture_after:
                name = capture_after.group(1).lower()
                label = capture_after.group(2).strip().strip("\"'")
                pattern = re.escape(label) + CAPTURE_NUMBER
            else:
                name = capture_regex.group(1).lower()
                pattern = capture_regex.group(2).strip()
            step["actions"].append({"type": "capture_text", "pattern": pattern, "save_as": name})
            continue

        api_match = re.match(r"^api\s+(/\S+)\s+(save|check)\s+(.+)$", line, re.I)
        if api_match:
            step = ensure_step()
            path, verb, rest = api_match.group(1), api_match.group(2).lower(), api_match.group(3).strip()
            if verb == "save":
                saves = {}
                for part in rest.split(","):
                    name, _, field_path = part.partition("=")
                    if not field_path.strip():
                        raise ScenarioPlanError(f"Write 'API {path} save name = field.path' (line: '{raw}').")
                    saves[name.strip().lower()] = field_path.strip()
                step["actions"].append({"type": "api_check", "path": path, "save": saves})
            else:
                step["actions"].append({"type": "api_check", "path": path, "checks": [_parse_check(rest, raw)]})
            continue

        compare_match = re.match(r"^compare\s+(.+)$", line, re.I)
        if compare_match:
            step = ensure_step()
            step["actions"].append({"type": "compare", "checks": [_parse_check(compare_match.group(1).strip(), raw)]})
            continue

        rows_match = re.match(r"^(?:expect|verify|check)\s+every\s+row(?:'s)?\s+(.+?)\s+(contains|is|equals|=)\s+(.+)$", line, re.I)
        if rows_match:
            step = ensure_step()
            step["actions"].append({
                "type": "rows_check", "label": rows_match.group(1).strip().strip("\"'"),
                "value": rows_match.group(3).strip().strip("\"'"),
                "match": "contains" if rows_match.group(2).lower() == "contains" else "equals",
            })
            continue

        count_match = re.match(r"^count\s+(?:rows\s+as\s+)?([a-z][a-z0-9_]*)$", line, re.I)
        if count_match:
            step = ensure_step()
            step["actions"].append({"type": "count_rows", "save_as": count_match.group(1).lower()})
            continue

        expect_match = re.match(r"^(?:expect|see|shows?|verify|check)\s+(.+)$", line, re.I)
        if expect_match:
            step = ensure_step()
            expected_text = expect_match.group(1).strip().strip("\"'")
            expectations.append({
                "id": f"check_{len(expectations) + 1}",
                "step": step["name"],
                "kind": "screen_text",
                "text": expected_text,
                "statement": f"Screen shows '{expected_text}'",
                "source": "user",
                "source_ref": raw[:300],
                "status": "pending_review",
            })
            continue

        forbid_match = re.match(r"^(?:forbid|hide|not show|must not show|no)\s+(.+)$", line, re.I)
        if forbid_match:
            step = ensure_step()
            hidden_text = forbid_match.group(1).strip().strip("\"'")
            expectations.append({
                "id": f"check_{len(expectations) + 1}",
                "step": step["name"],
                "kind": "screen_hidden",
                "text": hidden_text,
                "statement": f"Screen does not show '{hidden_text}'",
                "source": "user",
                "source_ref": raw[:300],
                "status": "pending_review",
            })
            continue

        module_match = re.match(r"^modules?:\s*(.+)$", line, re.I)
        if module_match:
            step = ensure_step()
            step["modules"] = [part.strip() for part in re.split(r",|→|->", module_match.group(1)) if part.strip()][:10]
            continue

        question_match = re.match(r"^question:\s*(.+)$", line, re.I)
        if question_match:
            questions.append(question_match.group(1).strip())
            continue

        raise ScenarioPlanError(f"Could not understand line: '{raw}'. Start lines with Open, Click, Fill, Select, Wait, "
                                "Writes:, Module:, Expect, Forbid, Input, Capture, Count, API, Compare or Question:.")

    if not steps:
        raise ScenarioPlanError("Add at least one 'Open /path' line.")

    any_writes = any(s["writes_data"] for s in steps)
    data = {
        "title": parsed_title or (f"{parsed_role} flow" if parsed_role else "Pasted user flow"),
        "business_flow": text.strip()[:2000],
        "mode": "full" if any_writes else "read_only",
        "record_prefix": "QA-TEST",
        "login_role": parsed_role,
        "demo_account": None if parsed_role else parsed_demo,
        "inputs": inputs,
        "steps": steps,
        "expectations": expectations,
        "clarifications": questions[:30],
        "data_changes": list(dict.fromkeys(data_changes))[:20],
        "status": "draft",
        "approved_fingerprint": None,
    }
    try:
        return ScenarioPlan.model_validate(data)
    except ValidationError as exc:
        raise ScenarioPlanError(exc.errors()[0]["msg"].replace("Value error, ", "")) from exc


CAPTURE_NUMBER = r"\s*(-?[^\d\s-]{0,3}\s?-?[\d,]+(?:\.\d+)?)"
_TEXT_ACTIONS = {"click", "fill", "select", "wait", "api_check", "capture_text", "compare", "rows_check", "count_rows"}


def _check_text(check) -> str:
    if isinstance(check.value, bool):
        raise ScenarioPlanError("A true/false check value cannot be edited as text.")
    text = f"{check.field} {check.op}"
    if check.value is not None:
        text += f" {check.value}"
    if check.base:
        text += f" from {check.base}"
    return text


def plan_to_text(plan: ScenarioPlan) -> str:
    """The step-line form of a plan, so a person can edit it and save it back through parse_text_flow.

    Raises ScenarioPlanError when the plan holds something the line syntax cannot express; such plans are edited as JSON.
    """
    plain = re.compile(r"[^=:\n]+")
    lines = [f"Title: {plan.title}"]
    if plan.login_role:
        lines.append(f"Role: {plan.login_role}")
    elif plan.demo_account:
        lines.append(f"Demo: {plan.demo_account}")
    lines += [f"Input {name} = {value}" for name, value in plan.inputs.items() if not isinstance(value, bool)]
    if any(isinstance(value, bool) for value in plan.inputs.values()) or plan.test_data or plan.record_prefix != "QA-TEST":
        raise ScenarioPlanError("This flow has inputs, test data or a record prefix that cannot be edited as text.")
    loose_changes = [item for item in plan.data_changes if not item.startswith("Step '")]
    for step in plan.steps:
        if step.allow_write_errors or step.test_type != "Functional":
            raise ScenarioPlanError(f"Step '{step.name}' has settings that cannot be edited as text.")
        lines += ["", f"Open {step.path} as {step.name}"]
        if step.modules:
            lines.append(f"Module: {', '.join(step.modules)}")
        if step.writes_data:
            prefix = f"Step '{step.name}': "
            own = [item[len(prefix):] for item in plan.data_changes if item.startswith(prefix)]
            own += loose_changes
            loose_changes = []
            lines += [f"Writes: {item}" for item in own] or ["Writes: changes QA-TEST data"]
        for action in step.actions:
            if action.type not in _TEXT_ACTIONS or action.allow_invalid:
                raise ScenarioPlanError(f"Step '{step.name}' uses a '{action.type}' action that cannot be edited as text.")
            if action.type == "click":
                lines.append(f"Click {action.target}")
            elif action.type in {"fill", "select"}:
                if not plain.fullmatch(action.label or "") or not (action.value or "").strip():
                    raise ScenarioPlanError(f"Step '{step.name}' has a field that cannot be edited as text.")
                lines.append(f"{'Fill' if action.type == 'fill' else 'Select'} {action.label} = {action.value}")
            elif action.type == "wait":
                lines.append(f"Wait {action.ms or 1000}")
            elif action.type == "rows_check":
                lines.append(f"Expect every row {action.label} {'is' if action.match == 'equals' else 'contains'} {action.value}")
            elif action.type == "count_rows":
                lines.append(f"Count {action.save_as}")
            elif action.type == "capture_text":
                prefix = (action.pattern or "")[:-len(CAPTURE_NUMBER)] if (action.pattern or "").endswith(CAPTURE_NUMBER) else None
                label = re.sub(r"\\(.)", r"\1", prefix) if prefix else None
                if label and re.escape(label) == prefix:
                    lines.append(f"Capture {action.save_as} after {label}")
                else:
                    lines.append(f"Capture {action.save_as} = {action.pattern}")
            elif action.type == "api_check":
                if action.save:
                    lines.append(f"API {action.path} save " + ", ".join(f"{name} = {field}" for name, field in action.save.items()))
                lines += [f"API {action.path} check {_check_text(check)}" for check in action.checks]
            else:
                lines += [f"Compare {_check_text(check)}" for check in action.checks]
        lines += [f"Expect {text}" for text in step.expect_text]
        lines += [f"Forbid {text}" for text in step.forbid_text]
        for item in plan.expectations:
            if item.step == step.name:
                lines.append(f"{'Expect' if item.kind == 'screen_text' else 'Forbid'} {item.text}")
    if plan.clarifications:
        lines.append("")
        lines += [f"Question: {text}" for text in plan.clarifications]
    return "\n".join(lines)


CHECK_OPS = ("not_equals", "not_empty", "equals", "contains", "empty", "increased_by", "unchanged", "matches_rule")
_OP_WORDS = [(r"\bincreased by\b", "increased_by"), (r"\bmatches rule\b", "matches_rule"), (r"\bnot equals?\b", "not_equals"),
             (r"\bis not empty\b|\bnot empty\b|\bis filled( in)?\b", "not_empty"), (r"\bis empty\b", "empty"),
             (r"\s!=\s", " not_equals "), (r"\s==?\s", " equals ")]


def _plain_value(text: str) -> str | int | float | None:
    value = text.strip().strip("\"'")
    if value == "":
        return None
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if re.fullmatch(r"-?\d+\.\d+", value):
        return float(value)
    return value


def _parse_check(text: str, raw: str) -> dict:
    """'qty_after increased by 50 from qty_before' -> {field, op, value, base}."""
    normal = f" {text.strip()} "
    for pattern, op in _OP_WORDS:
        normal = re.sub(pattern, f" {op} " if not op.startswith(" ") else op, normal, flags=re.I)
    match = re.match(r"^\s*(\S+)\s+(" + "|".join(CHECK_OPS) + r")\b(.*?)(?:\s+from\s+([a-z][a-z0-9_]*))?\s*$", normal, re.I)
    if not match:
        raise ScenarioPlanError(f"Could not read the check in '{raw}'. Write it as <field> <op> [value], for example "
                                "'totalCount equals 1' or 'qty_after increased_by 50 from qty_before'.")
    check: dict = {"field": match.group(1), "op": match.group(2).lower()}
    value = _plain_value(match.group(3))
    if value is not None:
        check["value"] = value
    if match.group(4):
        check["base"] = match.group(4).lower()
    return check
