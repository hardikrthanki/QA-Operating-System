"""Findings inbox: one list of what went wrong or could be better, from every source, each decided once by a person.

Sources: failed or blocked steps in the latest run of each approved flow, usability findings from those runs,
Explorer findings a person confirmed, failed or blocked manual or automated test runs, and imported UAT results. PIOS only gathers and
suggests a decision; nothing becomes a defect, improvement or question until a person decides it.
"""
from __future__ import annotations

from typing import Iterable

DECISIONS = ("defect", "improvement", "question", "not_issue")
SEVERITIES = ("critical", "high", "medium", "low")
SOURCES = ("flow", "usability", "explore", "test_run", "uat")
_IMPROVEMENT_TYPES = {"usability", "accessibility", "responsive", "performance"}


def _short(text: str | None, limit: int = 600) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _check_line(check: dict) -> str:
    expected, actual = check.get("expected"), check.get("actual")
    if expected is not None or actual is not None:
        return f"{check.get('label', '')}: expected {expected!s}, got {actual!s}"
    return f"{check.get('label', '')}: {check.get('detail', '')}".rstrip(": ")


def _screenshot(item: dict, index: int) -> str | None:
    prefix = f"Screen {index}:"
    return next((shot.get("file") for shot in item.get("screenshots") or [] if str(shot.get("label", "")).startswith(prefix)), None)


def latest_flow_results(runs: Iterable[dict], approved: dict[str, str]) -> list[tuple[dict, dict]]:
    """(run, plan result) for the newest visible run of each approved flow; `runs` is newest first."""
    seen: dict[str, tuple[dict, dict]] = {}
    for run in runs:
        if run.get("hidden"):
            continue
        for item in run.get("runs") or [run]:
            plan_id = item.get("plan_id")
            if plan_id in approved and plan_id not in seen:
                seen[plan_id] = (run, item)
    return list(seen.values())


def flow_findings(runs: Iterable[dict], approved: dict[str, str]) -> list[dict]:
    items: list[dict] = []
    for run, result in latest_flow_results(runs, approved):
        plan_id = result["plan_id"]
        title = result.get("plan_title") or approved[plan_id]
        steps = result.get("steps") or []
        base = {"run_id": run.get("run_id"), "plan_id": plan_id, "flow": title, "environment": run.get("environment"),
                "finished_at": run.get("finished_at")}
        for step in steps:
            status = step.get("status")
            if status not in ("FAIL", "BLOCKED"):
                continue
            index = step.get("index")
            failed = [check for check in step.get("checks") or [] if check.get("result") == "FAIL"]
            what = failed[0].get("label") if failed else step.get("error") or ("Could not run" if status == "BLOCKED" else "Failed")
            lines = [_check_line(check) for check in failed]
            if step.get("error"):
                lines.append(f"Error: {step['error']}")
            items.append({
                "key": f"flow:{plan_id}:{index}:{step.get('name', '')}",
                "source": "flow",
                "title": _short(f"{title} — {step.get('name', '')}: {what}", 300),
                "detail": _short("\n".join(lines)),
                "severity": "high" if status == "FAIL" else None,
                "suggested": "defect" if status == "FAIL" else "question",
                "status": status,
                "evidence": {**base, "step": index, "step_name": step.get("name"), "path": step.get("path"),
                             "screenshot": _screenshot(result, index),
                             "steps_to_reproduce": [f"{s.get('index')}. {s.get('name', '')} ({s.get('path', '')})"
                                                    for s in steps if (s.get("index") or 0) <= (index or 0)]},
            })
    return items


def usability_findings(runs: Iterable[dict], approved: dict[str, str]) -> list[dict]:
    items: list[dict] = []
    for run, result in latest_flow_results(runs, approved):
        plan_id = result["plan_id"]
        title = result.get("plan_title") or approved[plan_id]
        for finding in (result.get("usability") or {}).get("findings") or []:
            observed = finding.get("kind") == "observed"
            detail = [finding.get("evidence", ""), f"Suggested change: {finding.get('improvement', '')}",
                      f"Benefit: {finding.get('benefit', '')}"]
            if finding.get("caution"):
                detail.append(f"Caution: {finding['caution']}")
            items.append({
                "key": f"usability:{plan_id}:{finding.get('title', '')}",
                "source": "usability",
                "title": _short(f"{title} — {finding.get('title', '')}", 300),
                "detail": _short("\n".join(line for line in detail if line.strip())),
                "severity": finding.get("impact") if finding.get("impact") in SEVERITIES else None,
                "suggested": "improvement",
                "status": "observed" if observed else "suggestion",
                "evidence": {"run_id": run.get("run_id"), "plan_id": plan_id, "flow": title, "steps": finding.get("steps") or [],
                             "environment": run.get("environment"), "finished_at": run.get("finished_at"),
                             "observed": observed, "confidence": finding.get("confidence")},
            })
    return items


def explore_findings(confirmed: Iterable[dict]) -> list[dict]:
    """Explorer findings a person confirmed on the Explore screen (pending ones stay there)."""
    items: list[dict] = []
    for row in confirmed:
        payload = row.get("payload") or {}
        test_type = str(payload.get("test_type") or "Functional")
        severity = str(payload.get("severity") or "").lower()
        items.append({
            "key": f"explore:{row['id']}",
            "source": "explore",
            "title": _short(str(row.get("title", "")).removeprefix("[EXPLORE] "), 300),
            "detail": _short("\n".join(line for line in (
                f"What was done: {payload['what_i_did']}" if payload.get("what_i_did") else "",
                f"Expected: {payload['expected']}" if payload.get("expected") else "",
                f"Actual: {payload['actual']}" if payload.get("actual") else row.get("detail", ""),
            ) if line)),
            "severity": {"critical": "critical", "major": "high", "high": "high", "minor": "medium", "medium": "medium",
                         "low": "low", "trivial": "low"}.get(severity),
            "suggested": "improvement" if test_type.lower() in _IMPROVEMENT_TYPES else "defect",
            "status": test_type,
            "evidence": {"run_id": payload.get("run_id"), "path": payload.get("path"), "screen": payload.get("screen"),
                         "screenshot": payload.get("screenshot"), "environment": payload.get("environment"),
                         "finding_id": row["id"]},
        })
    return items


def test_run_findings(latest: Iterable[dict]) -> list[dict]:
    """Latest failed or blocked run of each approved test case; runs made by a flow are covered by that flow."""
    items: list[dict] = []
    for row in latest:
        status = row.get("status")
        if status not in ("FAIL", "BLOCKED") or str(row.get("kind", "")).startswith("flow_run:"):
            continue
        tail = "\n".join((row.get("logs") or "").strip().splitlines()[-8:])
        items.append({
            "key": f"test_run:{row['test_case_id']}",
            "source": "test_run",
            "title": _short(f"{row.get('title', 'Test case')}: {'failed' if status == 'FAIL' else 'blocked'}", 300),
            "detail": _short("\n".join(line for line in (
                f"Expected: {row['expected']}" if row.get("expected") else "", tail) if line)),
            "severity": "high" if status == "FAIL" else None,
            "suggested": "defect" if status == "FAIL" else "question",
            "status": status,
            "evidence": {"test_case_id": row["test_case_id"], "execution_id": row.get("execution_id"),
                         "environment": row.get("environment"), "finished_at": row.get("executed_at"),
                         "steps_to_reproduce": row.get("steps") or []},
        })
    return items


_UAT_SUGGESTED = {"bug": "defect", "improvement": "improvement", "observation": "question", "question": "question"}


def uat_findings(round_id: str, results: dict) -> list[dict]:
    """Bugs, improvements, observations and questions from one imported UAT round."""
    from .uat_results import finding_kind

    base = {"run_id": round_id, "environment": results.get("environment") or None, "uat_round": results.get("title")}
    items: list[dict] = []

    def add(key: str, kind: str, title: str, detail: str, severity: str | None, evidence: dict) -> None:
        items.append({"key": f"uat:{round_id}:{key}", "source": "uat", "title": _short(title, 300),
                      "detail": _short(detail, 1200), "severity": severity, "suggested": _UAT_SUGGESTED[kind],
                      "status": kind, "evidence": {**base, **evidence}})

    for case in results["cases"]:
        kind = finding_kind(case)
        if not kind:
            continue
        lines = [f"Expected: {case['expected']}" if case["expected"] else "",
                 f"Actual: {case['actual']}" if case["actual"] else "",
                 f"Suggested action: {case['suggestion']}" if case["suggestion"] else ""]
        severity = case.get("severity") or ("low" if kind == "improvement" else None)
        add(f"case:{case['id']}", kind, f"{case['module']} — {case['title']}", "\n".join(line for line in lines if line), severity,
            {"case_ref": case["ref"], "module": case["module"], "role": case.get("role") or None,
             "screenshot": case["screenshots"][0] if case["screenshots"] else None, "steps_to_reproduce": case["steps"]})
    for kind, field in (("improvement", "improvements"), ("observation", "observations"), ("question", "questions")):
        for number, line in enumerate(results[field], 1):
            add(f"{kind}:{number}", kind, line, line if len(line) > 300 else "", None, {})
    return items


def merge(found: list[dict], decisions: list[dict]) -> dict:
    """Current findings with their decisions, plus decided findings no longer seen (shown from the saved copy)."""
    by_key = {item["key"]: item for item in decisions}
    items = []
    for item in found:
        decision = by_key.pop(item["key"], None)
        items.append({**item, "still_seen": True, "decision": _decision_view(decision)})
    for decision in by_key.values():
        items.append({"key": decision["key"], "source": decision["source"], "title": decision["title"],
                      "detail": decision["detail"], "severity": decision.get("severity"), "suggested": None,
                      "status": None, "evidence": decision.get("evidence") or {}, "still_seen": False,
                      "decision": _decision_view(decision)})
    counts = {"open": sum(1 for item in items if not item["decision"]), **{name: 0 for name in DECISIONS}}
    for item in items:
        if item["decision"]:
            counts[item["decision"]["decision"]] += 1
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3, None: 4}
    items.sort(key=lambda item: (bool(item["decision"]), order.get(item.get("severity"), 4), item["source"], item["title"]))
    return {"items": items, "counts": counts}


def _decision_view(decision: dict | None) -> dict | None:
    if not decision:
        return None
    return {key: decision.get(key) for key in ("decision", "reason", "severity", "decided_at", "actor")}
