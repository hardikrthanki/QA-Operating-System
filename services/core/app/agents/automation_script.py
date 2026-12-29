from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from ..models import Requirement, TestCase


HELPER_FILE = "pios-helpers.ts"

HELPER_SOURCE = """import { expect, type Page } from '@playwright/test';

// Credentials are injected by the PIOS runner from Windows Credential Manager.
// Never write them into a script.
export async function loginAs(page: Page, role: string) {
  const key = role.toUpperCase().replace(/[^A-Z0-9]+/g, '_');
  const user = process.env[`PIOS_USER_${key}`] ?? process.env.PIOS_USER;
  const secret = process.env[`PIOS_PASS_${key}`] ?? process.env.PIOS_PASS;
  if (!user || !secret) throw new Error(`Set PIOS_USER_${key} and PIOS_PASS_${key} for role "${role}"`);
  await page.goto('/');
  await page.getByLabel(/user ?name|email|login|mobile/i).first().fill(user);
  await page.getByLabel(/password/i).first().fill(secret);
  await page.getByRole('button', { name: /log ?in|sign ?in|continue/i }).first().click();
  await expect(page.getByLabel(/password/i)).toHaveCount(0);
}

function pattern(labels: string[]) {
  const parts = labels.flatMap(label => label.split(/\\s*\\/\\s*/)).map(part => part.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&'));
  return new RegExp(parts.join('|'), 'i');
}

// Clicks a menu path such as: Admin, Masters, Zones / States / Districts.
export async function openMenu(page: Page, ...path: string[]) {
  for (const label of path) {
    const name = pattern([label]);
    await page.getByRole('link', { name }).or(page.getByRole('menuitem', { name })).or(page.getByRole('tab', { name })).or(page.getByRole('button', { name })).first().click();
  }
}

// Clicks the first button or link whose name matches any of the labels.
export async function clickAction(page: Page, ...labels: string[]) {
  const name = pattern(labels);
  await page.getByRole('button', { name }).or(page.getByRole('link', { name })).first().click();
}
"""

FLOW_LINE = re.compile(r"^\s*\d+\.\s*(?P<action>.+?)\s+—\s+by\s+(?P<who>.+?)\s+—\s+ends as\s+'(?P<end>[^']+)'", re.M)
NAV_SPLIT = re.compile(r"\s*(?:→|->)\s*")
QUOTED = re.compile(r"'([^']{3,80})'")
NUMBER = re.compile(r"\b\d+(?:\.\d+)?\b")
DENIED = re.compile(r"\b(cannot|can't|blocked|denied|not allowed|rejected|unauthori[sz]ed|forbidden|prevented)\b", re.I)


def js(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _section(ref: str) -> str:
    return ref.split("·", 1)[1].strip() if "·" in ref else ""


def _first_role(who: str) -> str:
    return _clean(re.split(r"\s*/\s*|\s*,\s*|\s+or\s+", who)[0]) or "QA User"


@dataclass
class FlowStep:
    action: str
    who: str
    end: str


@dataclass
class ScriptPlan:
    role: str
    menu: list[str]
    flow: list[FlowStep] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)


def module_flow(details: dict, section: str) -> list[FlowStep]:
    if not section:
        return []
    key = section.casefold()
    for items in (details.get("related") or {}).values():
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").casefold()
            refs = " ".join(str(r) for r in item.get("source_refs") or []).casefold()
            if "how it works" in title and (title.startswith(key) or key in refs):
                return [
                    FlowStep(_clean(m.group("action")), _clean(m.group("who")), _clean(m.group("end")))
                    for m in FLOW_LINE.finditer(str(item.get("description") or ""))
                ]
    return []


def _menu_from_action(action: str) -> list[str] | None:
    match = re.match(r"^(?:open|go to|navigate to)\s+(.+?)\.?$", action, re.I)
    if not match:
        return None
    parts = [p.strip() for p in NAV_SPLIT.split(match.group(1)) if p.strip()]
    if len(parts) == 1:
        label = re.split(r"\s+-\s+|:", parts[0])[0].strip()
        label = re.sub(r"^(the|a|an|your)\s+", "", label, flags=re.I)
        parts = [" / ".join(p.strip() for p in re.split(r"\s+or\s+", label) if p.strip())]
    return parts


def action_code(action: str) -> list[str]:
    text = _clean(action).rstrip(".")
    menu = _menu_from_action(text)
    if menu:
        return [f"await openMenu(page, {', '.join(js(p) for p in menu)});"]
    if re.search(r"invalid|missing data|empty", text, re.I):
        return [
            "await clickAction(page, 'Add', 'Create', 'New');",
            "await clickAction(page, 'Save', 'Submit');",
        ]
    verb = re.match(r"^(add|create|upload|register|new)\b", text, re.I)
    if verb:
        labels = list(dict.fromkeys([verb.group(1).capitalize(), "Add", "Create", "New"]))
        return [
            f"await clickAction(page, {', '.join(js(label) for label in labels)});",
            f"// Fill the form: {text}",
            "await clickAction(page, 'Save', 'Submit');",
        ]
    verb = re.match(r"^(approve|reject|submit|save|release|dispatch|deliver|close|activate|assign|verify|cancel|map|link)\b", text, re.I)
    if verb:
        return [f"await clickAction(page, {js(verb.group(1).capitalize())});"]
    target = re.match(r"^(?:click|select|choose|tap)\s+(?:on\s+)?(?:the\s+|any\s+)?(.+)$", text, re.I)
    if target:
        return [f"await clickAction(page, {js(_clean(target.group(1))[:60])});"]
    edit = re.match(r"^try to (edit|delete|change|remove|open|approve)\b", text, re.I)
    if edit:
        return [f"// {text}", f"await clickAction(page, {js(edit.group(1).capitalize())});"]
    return [f"// Manual locator needed: {text}"]


def _status_expect(status: str) -> str:
    return f"await expect(page.getByText({js(status)}).first()).toBeVisible();"


def _denied_expect() -> str:
    return "await expect(page.getByRole('alert').or(page.getByText(/required|invalid|must|cannot|not allowed|denied|permission/i)).first()).toBeVisible();"


def plan_for(case: TestCase, req: Requirement | None, ref: str) -> ScriptPlan:
    details = json.loads(case.details_json or "{}")
    section = _section(ref)
    flow = module_flow(details, section)
    role = str(details.get("role") or "")
    if not role and flow:
        role = _first_role(flow[0].who)
    if not role and req is not None:
        actors = json.loads(req.actors_json or "[]")
        role = str(actors[0]) if actors else ""
    menu = next((m for m in (_menu_from_action(s.action) for s in flow) if m), None) or ([section] if section else [])
    statuses = QUOTED.findall(case.expected_result or "")
    return ScriptPlan(role=_clean(role) or "QA User", menu=menu, flow=flow, statuses=statuses)


def summary_for(case: TestCase, plan: ScriptPlan) -> str:
    parts = [f"Logs in as {plan.role}"]
    if plan.menu:
        parts.append(f"opens {' → '.join(plan.menu)}")
    if plan.flow and case.scenario_type in {"positive", "role_based"}:
        parts.append("runs the document steps and checks " + " → ".join(f"'{s.end}'" for s in plan.flow))
    elif case.scenario_type == "negative":
        parts.append("submits without required data and expects a validation message")
    return ", ".join(parts) + "."


def build_script(case: TestCase, req: Requirement | None, ref: str) -> tuple[str, str]:
    plan = plan_for(case, req, ref)
    details = json.loads(case.details_json or "{}")
    steps = details.get("steps") or [{"action": s, "expected": ""} for s in json.loads(case.steps_json or "[]")]
    kind = case.scenario_type
    body: list[str] = [f"await loginAs(page, {js(plan.role)});"]
    has_expect = False

    def step(title: str, lines: list[str]) -> None:
        body.append(f"await test.step({js(title[:140])}, async () => {{")
        body.extend(f"  {line}" for line in lines)
        body.append("});")

    if kind in {"positive", "role_based"} and plan.flow:
        current = plan.role
        for i, flow_step in enumerate(plan.flow, 1):
            lines: list[str] = []
            who = _first_role(flow_step.who)
            if who.casefold() != current.casefold():
                lines.append(f"await loginAs(page, {js(who)});")
                current = who
            if "optional" in flow_step.action.casefold():
                lines.append("// Optional in the document.")
            lines.extend(action_code(flow_step.action))
            lines.append(_status_expect(flow_step.end))
            has_expect = True
            step(f"{i}. {flow_step.action} ({flow_step.who})", lines)
    elif kind == "negative":
        add_step = next((s for s in plan.flow if re.match(r"^(add|create|upload|register|new)\b", s.action, re.I)), None)
        lines = [f"await openMenu(page, {', '.join(js(p) for p in plan.menu)});"] if plan.menu else []
        lines += ["await clickAction(page, 'Add', 'Create', 'New');", "await clickAction(page, 'Save', 'Submit');", _denied_expect()]
        if add_step:
            lines.append(f"await expect(page.getByText({js(add_step.end)})).toHaveCount(0);")
        has_expect = True
        step("Submit without the required data", lines)
    elif kind == "boundary" and req is not None and NUMBER.search(req.rule_text):
        limit = NUMBER.search(req.rule_text).group(0)  # type: ignore[union-attr]
        lines = [f"await openMenu(page, {', '.join(js(p) for p in plan.menu)});"] if plan.menu else []
        lines += [
            f"const limit = {limit};",
            "for (const value of [limit - 1, limit, limit + 1]) {",
            "  await test.step(`value ${value}`, async () => {",
            "    await page.getByRole('spinbutton').first().fill(String(value));",
            "    await clickAction(page, 'Save', 'Submit');",
            "    if (value > limit) await expect(page.getByRole('alert').or(page.getByText(/limit|maximum|exceed|not allowed/i)).first()).toBeVisible();",
            "  });",
            "}",
        ]
        has_expect = True
        step(f"Values around the limit {limit} from the rule", lines)
    else:
        if plan.menu and not any(_menu_from_action(str(s.get("action") or "")) for s in steps):
            body.append(f"await openMenu(page, {', '.join(js(p) for p in plan.menu)});")
        for item in steps:
            action = str(item.get("action") or "")
            expected = str(item.get("expected") or "")
            lines = action_code(action)
            for status in QUOTED.findall(expected):
                lines.append(_status_expect(status))
                has_expect = True
            if DENIED.search(expected):
                lines.append(_denied_expect())
                has_expect = True
            step(f"Step {item.get('number', '')}: {_clean(action)}".replace("Step : ", ""), lines)

    for status in plan.statuses:
        body.append(_status_expect(status))
        has_expect = True
    if not has_expect:
        body.append("await expect(page).not.toHaveURL(/login|error/i);")

    rule = _clean(req.rule_text) if req is not None else ""
    header = [
        "import { test, expect } from '@playwright/test';",
        "import { clickAction, loginAs, openMenu } from './pios-helpers';",
        "",
        "// PIOS Automation Agent draft. Review before use; it never runs automatically.",
        f"// Source: {ref}",
    ]
    if rule:
        header.append(f"// Document rule: {rule[:300]}")
    header.append(f"// Expected: {_clean(case.expected_result)[:300]}")
    header.append("// Base URL comes from playwright.config (allowlisted QA/UAT only). Never production.")
    script = "\n".join(header) + "\n\n" + (
        f"test.describe({js(_section(ref) or 'PIOS')}, () => {{\n"
        f"  test({js(_clean(case.title)[:150])}, async ({{ page }}) => {{\n"
        + "\n".join(f"    {line}" for line in body)
        + "\n  });\n});\n"
    )
    return script, summary_for(case, plan)
