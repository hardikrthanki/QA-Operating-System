"""Usability lens for an end-to-end run: how much effort the recorded run took to finish the task.

"observed" findings come only from evidence recorded in this run (timings, landed pages, field contents before
typing, errors). Ideas without such evidence are labelled "suggestion". Nothing here recommends removing a
confirmation or another safety step to save clicks.
"""
from __future__ import annotations

import re

from .live_runner import LivePlan

SLOW_MS = 3000
VERY_SLOW_MS = 8000
_ENTRY = re.compile(r'^(Fill|Select) "(.+)"$')
_ENTERED = re.compile(r'^(?:entered|selected) "(.*)"$')
_NOT_FOUND = re.compile(r'No (?:button|field|control) (?:named|labelled) "([^"]+)"')
# Re-typing to confirm (password, quantity, order) is a safety pattern, not friction.
_SAFETY_WORDS = re.compile(r"\b(confirm|confirmation|verify|re-?enter|repeat|password|pin|otp)\b", re.I)
_USER_ACTION = re.compile(r'^(Click|Fill|Select) "|^Upload ')

BOUNDARIES = [
    "PIOS measured an automated agent: its actions and the elapsed run time. It cannot tell whether a real person would find a step confusing or slow.",
    "The route comes from the approved flow. Confirm real users take the same path before acting on it.",
    "PIOS never suggests removing a confirmation or safety step to reduce clicks; the goal is safe, successful completion.",
    "Timings are from one run on a test system. Measure again before treating speed as a problem.",
]


def _norm(path: str | None) -> str:
    base = (path or "").split("?", 1)[0].split("#", 1)[0]
    return base.rstrip("/") or "/"


def _secs(ms: int | float) -> str:
    return f"{ms / 1000:.1f} s"


def _finding(kind: str, impact: str, title: str, evidence: str, steps: list[int], improvement: str,
             benefit: str, confidence: str, caution: str | None = None) -> dict:
    return {"kind": kind, "impact": impact, "title": title, "evidence": evidence, "steps": steps,
            "improvement": improvement, "benefit": benefit, "confidence": confidence, "caution": caution}


def review_usability(plan: LivePlan, steps: list[dict]) -> dict:
    ran = [step for step in steps if step.get("duration_ms") is not None]
    names = {step["index"]: step.get("name", "") for step in steps}
    findings: list[dict] = []
    friction: set[int] = set()

    # Repeated entry: a later step had to set a field again because the app did not keep the earlier value.
    first_entry: dict[tuple[str, str], int] = {}
    for step in ran:
        for check in step.get("checks", []):
            label_match = _ENTRY.match(check.get("label", ""))
            value_match = _ENTERED.match(check.get("detail", ""))
            if not label_match or not value_match or not value_match.group(1):
                continue
            label, value = label_match.group(2), value_match.group(1)
            key = (label.lower(), value)
            if key not in first_entry:
                first_entry[key] = step["index"]
                continue
            earlier = first_entry[key]
            previous = check.get("previous")
            if earlier == step["index"] or previous == value or _SAFETY_WORDS.search(label):
                continue
            held = "was empty" if previous in (None, "") else f'held "{previous}"'
            findings.append(_finding(
                "observed", "high", f'Potential friction: "{label}" entered twice',
                f'Step {earlier} ({names[earlier]}) set {label} to "{value}". In step {step["index"]} ({step["name"]}) '
                f"the field {held}, so the agent set it again.",
                [earlier, step["index"]],
                f"Carry {label} from step {earlier} into step {step['index']} and show it clearly before the user submits.",
                "One fewer entry, and less risk of acting on the wrong record.",
                "medium", f"Check this is safe when users work with more than one {label}.",
            ))
            friction.add(step["index"])

    # Backtracking: returning to an earlier screen to do more work there (not just to look at a result).
    for position, step in enumerate(ran):
        acts = sum(1 for check in step.get("checks", []) if _USER_ACTION.match(check.get("label", "")))
        if not acts or position == 0:
            continue
        here = _norm(step.get("opened_path") or step.get("path"))
        before = ran[position - 1]
        if _norm(before.get("opened_path") or before.get("path")) == here:
            continue
        earlier = next((other for other in ran[:position - 1] if _norm(other.get("opened_path") or other.get("path")) == here), None)
        if earlier:
            findings.append(_finding(
                "observed", "medium", f"Potential friction: the path returns to {here}",
                f"Step {step['index']} ({step['name']}) returned to {here}, first used in step {earlier['index']}, "
                f"and acted there after step {before['index']} on another screen.",
                [earlier["index"], step["index"]],
                f"Let the user finish this from step {before['index']}'s screen, or link straight back with their choices kept.",
                "Fewer page changes and less chance of losing context.", "low",
                "The route comes from the approved flow; confirm real users go back this way.",
            ))
            friction.add(step["index"])

    for step in ran:
        index = step["index"]
        opened = step.get("opened_path")
        if opened and _norm(opened) != _norm(step.get("path")):
            findings.append(_finding(
                "observed", "low", f"Opening {step.get('path')} showed {_norm(opened)} instead",
                f"Step {index} ({step['name']}) asked for {step.get('path')} and the app showed {opened}.",
                [index], f"Link to {_norm(opened)} directly, or tell users why they were moved.",
                "Users arrive where they expect.", "medium",
            ))
            friction.add(index)
        load = step.get("load_ms")
        if load is not None and load >= SLOW_MS:
            findings.append(_finding(
                "observed", "high" if load >= VERY_SLOW_MS else "medium", f"Slow screen: {step['name']} took {_secs(load)} to be ready",
                f"Step {index} waited {_secs(load)} for {step.get('path')} to load before anything could be done.",
                [index], "Show progress while it loads, and find what slows it.",
                "Less waiting and fewer repeated clicks while the page loads.", "medium",
                "Timed once on a test system; measure again before acting.",
            ))
            friction.add(index)
        missing = _NOT_FOUND.search(step.get("error") or "")
        if missing:
            findings.append(_finding(
                "observed", "medium", f'Not found by name: "{missing.group(1)}"',
                f'Step {index} ({step["name"]}) could not find "{missing.group(1)}" by its visible name.',
                [index], "Check the on-screen label matches the words users use for it; if the label is right, correct the flow.",
                "Users can find the control by the name they expect.", "low",
            ))
            friction.add(index)
        failed = [check for check in step.get("checks", []) if check.get("result") == "FAIL"
                  and check.get("label", "").startswith(("No server errors", "No save request was refused"))]
        if failed:
            findings.append(_finding(
                "observed", "high", f"The app returned errors in {step['name']}",
                "; ".join(f"{check['label']}: {check.get('detail', '')}" for check in failed),
                [index], "Fix the error, and show users a clear message with what to do next.",
                "Users are not left stuck after an error.", "high",
            ))
            friction.add(index)

    # Suggestion: after a save the flow had to open another screen to see the result.
    for position, step in enumerate(ran[:-1]):
        plan_step = plan.steps[step["index"] - 1] if 0 < step["index"] <= len(plan.steps) else None
        if not plan_step or not plan_step.writes_data or step.get("status") != "PASS":
            continue
        nxt = ran[position + 1]
        if _norm(nxt.get("path")) == _norm(step.get("opened_path") or step.get("path")):
            continue
        findings.append(_finding(
            "suggestion", "medium", "Show a direct link to the result after saving",
            f"After saving in step {step['index']} ({step['name']}), the flow opened {nxt.get('path')} "
            f"in step {nxt['index']} to check the result.",
            [step["index"], nxt["index"]],
            f"After saving, show a confirmation with a link to {nxt.get('path')}.",
            "Users can confirm the effect without searching for it.", "low",
            "This is a design suggestion; the run did not show that users are confused here.",
        ))

    actions = sum(1 for step in ran for check in step.get("checks", []) if _USER_ACTION.match(check.get("label", "")))
    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda item: (item["kind"] != "observed", order[item["impact"]]))
    return {
        "summary": {
            "actions": actions,
            "screens": len({_norm(step.get("opened_path") or step.get("path")) for step in ran}),
            "page_changes": len(ran),
            "duration_ms": sum(step.get("duration_ms", 0) for step in ran),
            "wait_ms": sum(step.get("wait_ms", 0) for step in ran),
            "steps_not_run": len(steps) - len(ran),
            "observed": sum(1 for item in findings if item["kind"] == "observed"),
            "suggestions": sum(1 for item in findings if item["kind"] == "suggestion"),
        },
        "journey": [{
            "index": step["index"], "name": step.get("name", ""), "path": step.get("path", ""),
            "status": step.get("status"), "duration_ms": step.get("duration_ms"),
            "actions": sum(1 for check in step.get("checks", []) if _USER_ACTION.match(check.get("label", ""))),
            "friction": step["index"] in friction,
        } for step in steps],
        "findings": findings,
        "boundaries": BOUNDARIES,
    }
