from __future__ import annotations

import json
import random
import re
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ProjectSetting, Requirement, TestCase
from .security import SECURITY_CATEGORIES, is_security_type
from .services import applicable_scenario_types
from .traceability import GENERIC_STEPS, _doc_paragraphs, case_details

SAMPLE_SETTING = "quality_sample"
SEVERITY_PENALTY = {"high": 30, "medium": 12, "low": 4}
VAGUE_PHRASES = (
    "as expected", "acceptable", "appropriate", "correctly", "properly", "works fine",
    "no issues", "behaves normally", "is handled", "reasonable",
)
TIME_TARGET = re.compile(r"\d+(?:\.\d+)?\s*(?:ms|milliseconds?|s|secs?|seconds?|minutes?|mins?)\b", re.IGNORECASE)
DESCRIPTIVE = re.compile(r"^\s*(?:this|the following|the purpose of this)\s+(?:document|section|chapter|specification|frd|brd|appendix)\b", re.IGNORECASE)
ISSUE_LABELS = {
    "no_source": "No link to the document",
    "not_testable": "Requirement is not testable",
    "requirement_not_approved": "Requirement is not approved",
    "few_steps": "Too few steps",
    "generic_steps": "Placeholder steps",
    "missing_expected": "Step without an expected result",
    "no_preconditions": "No preconditions",
    "no_test_data": "No test data",
    "vague_expected": "Expected result cannot be measured",
    "no_threshold": "No response-time target",
    "duplicate_steps": "Same steps as another case",
    "open_question": "Depends on an open question or gap",
}


def _issue(code: str, severity: str, message: str) -> dict:
    return {"code": code, "severity": severity, "label": ISSUE_LABELS[code], "message": message}


def _is_generic(text: str) -> bool:
    value = (text or "").strip().casefold()
    return any(marker in value for marker in GENERIC_STEPS)


def _is_vague(text: str) -> bool:
    value = (text or "").casefold()
    return any(phrase in value for phrase in VAGUE_PHRASES) and not re.search(r"\d", value)


def assess_case(case: TestCase, details: dict, requirement: Requirement | None, step_signature_count: int) -> dict:
    steps = details.get("steps") or []
    issues: list[dict] = []
    trace = details.get("trace") or {}
    if not (trace.get("page_ref") or (requirement.page_ref if requirement else None)):
        issues.append(_issue("no_source", "high", "The case does not point to a paragraph or line in the document."))
    if requirement and requirement.approval_status != "approved":
        issues.append(_issue("requirement_not_approved", "high", "Approve or fix the requirement before trusting this case."))
    if requirement and DESCRIPTIVE.search(requirement.rule_text or ""):
        issues.append(_issue("not_testable", "high", "The requirement describes the document, not a behaviour a tester can check. Reject it or rewrite it as a rule."))
    if len(steps) < 3:
        issues.append(_issue("few_steps", "medium", f"Only {len(steps)} step(s); a reviewer cannot repeat the test reliably."))
    if steps and all(_is_generic(step.get("action", "")) for step in steps):
        issues.append(_issue("generic_steps", "high", "Steps are template text, not specific to this requirement."))
    missing = [str(step.get("number", index + 1)) for index, step in enumerate(steps) if not str(step.get("expected") or "").strip()]
    if missing:
        issues.append(_issue("missing_expected", "medium", "Steps without an expected result: " + ", ".join(missing)))
    if not details.get("preconditions"):
        issues.append(_issue("no_preconditions", "medium", "Add the starting state, account, or data needed."))
    if not details.get("test_data"):
        issues.append(_issue("no_test_data", "medium", "Add the exact values the tester should use."))
    final_expected = (steps[-1].get("expected") if steps else None) or case.expected_result or ""
    expected_text = " ".join(str(step.get("expected") or "") for step in steps) + " " + (case.expected_result or "")
    if case.scenario_type == "performance" and not TIME_TARGET.search(expected_text):
        issues.append(_issue("no_threshold", "medium", "Agree a measurable target with the team, for example 'responds in under 2 seconds'."))
    elif _is_vague(final_expected):
        issues.append(_issue("vague_expected", "medium", f"'{final_expected[:120]}' needs a value or visible result a tester can check."))
    if step_signature_count > 1:
        issues.append(_issue("duplicate_steps", "medium", f"{step_signature_count - 1} other case(s) on this requirement use the same steps."))
    related = details.get("related") or {}
    case_paragraphs = _doc_paragraphs(trace.get("page_ref") or (requirement.page_ref if requirement else None))
    open_items = [
        item for key in ("questions", "gaps") for item in related.get(key) or []
        if (item.get("status") or "open") == "open"
        and case_paragraphs & set().union(*(_doc_paragraphs(ref) for ref in item.get("source_refs") or []), set())
    ]
    if open_items:
        title = open_items[0].get("title") or open_items[0].get("question") or "an open item"
        issues.append(_issue("open_question", "low", f"Expected result may change once '{str(title)[:100]}' is answered."))
    score = max(0, 100 - sum(SEVERITY_PENALTY[item["severity"]] for item in issues))
    grade = "good" if score >= 85 else "fair" if score >= 60 else "poor"
    return {"id": case.id, "score": score, "grade": grade, "issues": issues}


def _signature(details: dict) -> str:
    return "|".join(re.sub(r"\s+", " ", str(step.get("action") or "").casefold()).strip() for step in details.get("steps") or [])


def project_quality(db: Session, project_id: str) -> dict:
    requirements = {item.id: item for item in db.scalars(select(Requirement).where(Requirement.project_id == project_id)).all()}
    cases = [case for case in db.scalars(select(TestCase).where(TestCase.project_id == project_id)).all() if case.approval_status != "rejected" and case.requirement_id]
    details_by_id = {case.id: case_details(case) for case in cases}
    signature_counts: dict[tuple[str | None, str], int] = {}
    for case in cases:
        key = (case.requirement_id, _signature(details_by_id[case.id]))
        signature_counts[key] = signature_counts.get(key, 0) + 1

    assessed = []
    issue_counts: dict[str, dict] = {}
    grades = {"good": 0, "fair": 0, "poor": 0}
    for case in cases:
        details = details_by_id[case.id]
        result = assess_case(case, details, requirements.get(case.requirement_id), signature_counts[(case.requirement_id, _signature(details))])
        assessed.append(result)
        grades[result["grade"]] += 1
        for item in result["issues"]:
            bucket = issue_counts.setdefault(item["code"], {"code": item["code"], "label": item["label"], "severity": item["severity"], "count": 0})
            bucket["count"] += 1

    coverage = coverage_matrix(list(requirements.values()), cases)
    return {
        "summary": {
            "cases": len(assessed),
            **grades,
            "average_score": round(sum(item["score"] for item in assessed) / len(assessed)) if assessed else 0,
        },
        "issues": sorted(issue_counts.values(), key=lambda item: (-SEVERITY_PENALTY[item["severity"]], -item["count"])),
        "cases": assessed,
        "coverage": coverage,
        "sample": sample_status(db, project_id, {case.id: case for case in cases}),
    }


def coverage_matrix(requirements: list[Requirement], cases: list[TestCase]) -> dict:
    approved = [item for item in requirements if item.approval_status == "approved"]
    by_requirement: dict[str, dict[str, str]] = {}
    for case in cases:
        if case.requirement_id:
            current = by_requirement.setdefault(case.requirement_id, {})
            if current.get(case.scenario_type) != "approved":
                current[case.scenario_type] = case.approval_status
    types: dict[str, dict] = {}
    gaps = []
    complete = 0
    for requirement in approved:
        applicable = applicable_scenario_types(requirement.rule_text, requirement.page_ref)
        existing = by_requirement.get(requirement.id, {})
        missing = []
        for scenario in applicable:
            bucket = types.setdefault(scenario, {"type": scenario, "applicable": 0, "approved": 0, "pending": 0, "missing": 0})
            bucket["applicable"] += 1
            status = existing.get(scenario)
            if status == "approved":
                bucket["approved"] += 1
            elif status == "pending":
                bucket["pending"] += 1
            else:
                bucket["missing"] += 1
                missing.append(scenario)
        if missing:
            gaps.append({"requirement_id": requirement.id, "rule_text": requirement.rule_text, "page_ref": requirement.page_ref, "missing": missing})
        else:
            complete += 1
    rows = sorted(types.values(), key=lambda item: (is_security_type(item["type"]), -item["applicable"]))
    for row in rows:
        meta = SECURITY_CATEGORIES.get(row["type"])
        row["owasp"] = meta["owasp"] if meta else None
    return {
        "approved_requirements": len(approved),
        "complete": complete,
        "with_gaps": len(gaps),
        "types": rows,
        "gaps": gaps[:200],
    }


def _load_sample(db: Session, project_id: str) -> tuple[ProjectSetting | None, dict | None]:
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == SAMPLE_SETTING))
    if setting is None:
        return None, None
    try:
        return setting, json.loads(setting.value_json or "{}")
    except json.JSONDecodeError:
        return setting, None


def sample_status(db: Session, project_id: str, cases: dict[str, TestCase] | None = None) -> dict | None:
    _setting, sample = _load_sample(db, project_id)
    if not sample:
        return None
    verdicts = sample.get("verdicts") or {}
    reviewed = [value for value in verdicts.values() if value.get("verdict") in {"good", "needs_fix"}]
    good = sum(1 for value in reviewed if value["verdict"] == "good")
    size = len(sample.get("case_ids") or [])
    pass_rate = round(good * 100 / len(reviewed)) if reviewed else None
    if len(reviewed) < size:
        advice = f"Review {size - len(reviewed)} more case(s) to finish the sample."
    elif pass_rate is not None and pass_rate >= 90:
        advice = "The sample passed. The generated cases look reliable enough to bulk-approve after a quick scan."
    else:
        advice = "Too many sampled cases need fixes. Fix the pattern before bulk-approving the rest."
    return {
        "id": sample.get("id"),
        "created_at": sample.get("created_at"),
        "pool": sample.get("pool"),
        "pool_size": sample.get("pool_size"),
        "case_ids": [case_id for case_id in sample.get("case_ids") or [] if cases is None or case_id in cases],
        "verdicts": verdicts,
        "reviewed": len(reviewed),
        "good": good,
        "needs_fix": len(reviewed) - good,
        "pass_rate": pass_rate,
        "advice": advice,
    }


def draw_sample(db: Session, project_id: str, size: int | None = None) -> dict:
    cases = [case for case in db.scalars(select(TestCase).where(TestCase.project_id == project_id)).all() if case.requirement_id]
    pending = [case for case in cases if case.approval_status == "pending"]
    pool_name = "pending" if pending else "approved"
    pool = pending or [case for case in cases if case.approval_status == "approved"]
    if not pool:
        raise ValueError("Generate test cases before drawing a review sample")
    count = size or max(5, round(len(pool) * 0.1))
    count = min(count, 25, len(pool))
    chosen = random.sample(pool, count)
    payload = {
        "id": str(uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "pool": pool_name,
        "pool_size": len(pool),
        "case_ids": [case.id for case in chosen],
        "verdicts": {},
    }
    setting, _sample = _load_sample(db, project_id)
    if setting is None:
        db.add(ProjectSetting(id=str(uuid4()), project_id=project_id, name=SAMPLE_SETTING, value_json=json.dumps(payload)))
    else:
        setting.value_json = json.dumps(payload)
    db.flush()
    return sample_status(db, project_id)


def record_verdict(db: Session, project_id: str, case_id: str, verdict: str, note: str | None) -> dict:
    setting, sample = _load_sample(db, project_id)
    if setting is None or not sample:
        raise LookupError("Draw a review sample first")
    if case_id not in (sample.get("case_ids") or []):
        raise LookupError("This test case is not part of the current sample")
    if verdict == "clear":
        sample.setdefault("verdicts", {}).pop(case_id, None)
    else:
        sample.setdefault("verdicts", {})[case_id] = {
            "verdict": verdict,
            "note": (note or "").strip()[:500],
            "at": datetime.now(timezone.utc).isoformat(),
        }
    setting.value_json = json.dumps(sample)
    db.flush()
    return sample_status(db, project_id)
