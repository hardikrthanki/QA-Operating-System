from __future__ import annotations

import json
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .audit import record_event
from .classify import classify_requirement, requirement_section
from .models import Execution, Requirement, SourceRegistry, TestCase
from .services import applicable_scenario_types, case_content, create_test_cases
from .traceability import (
    GENERIC_STEPS,
    case_details,
    enrich_case,
    ensure_analysis,
    extract_source_text,
    load_analysis,
    repair_requirement_refs,
    validate_project,
)


def normalize_rule(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().casefold())


def reject_duplicate_requirements(requirements: list[Requirement]) -> int:
    """Flag later copies of an approved rule as duplicates. Their approval is left for a person to change."""
    seen: dict[tuple[str, str], str] = {}
    flagged = 0
    for item in sorted(requirements, key=lambda row: (row.created_at, row.id)):
        if item.approval_status == "rejected":
            continue
        if classify_requirement(item.rule_text, item.page_ref)[0] == "label":
            continue
        key = (normalize_rule(item.rule_text), requirement_section(item.page_ref))
        if key in seen:
            if item.category != "duplicate":
                item.category = "duplicate"
                flagged += 1
            continue
        if item.approval_status == "approved":
            seen[key] = item.id
    return flagged


def rewrite_test_cases(db: Session, project_id: str) -> dict:
    """Rewrite generated cases of approved requirements in the current style and send them back for review.

    Cases that already have a recorded result are kept as they are, so their evidence still matches what was run.
    """
    run_ids = set(db.scalars(select(Execution.test_case_id).where(Execution.project_id == project_id)).all())
    requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.approval_status == "approved")).all()
    rewritten = kept = withdrawn = added = 0
    for requirement in requirements:
        applicable = applicable_scenario_types(requirement.rule_text, requirement.page_ref)
        cases = db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.requirement_id == requirement.id)).all()
        live_types = {case.scenario_type for case in cases if case.approval_status != "rejected"}
        for case in cases:
            if case.eligibility == "AUTO":
                continue
            if case.approval_status == "rejected":
                # A withdrawn case whose type applies again comes back for review rather than as a second copy.
                if case.scenario_type not in applicable or case.scenario_type in live_types or case.id in run_ids:
                    continue
                live_types.add(case.scenario_type)
            elif case.id in run_ids:
                kept += 1
                continue
            if case.scenario_type not in applicable:
                case.approval_status = "rejected"
                withdrawn += 1
                continue
            title, steps, expected = case_content(case.scenario_type, requirement.rule_text, requirement.page_ref)
            case.title, case.steps_json, case.expected_result = title, json.dumps(steps), expected
            case.approval_status = "pending"
            enrich_case(db, case, force=True)
            rewritten += 1
        db.flush()
        new_cases, _ = create_test_cases(db, project_id, requirement)
        for case in new_cases:
            enrich_case(db, case, force=True)
        added += len(new_cases)
    result = {"rewritten": rewritten, "added": added, "withdrawn": withdrawn, "kept_with_results": kept}
    record_event(db, project_id=project_id, action="test_cases.rewritten", entity_type="project", entity_id=project_id, details=result)
    return result


def prune_inapplicable_cases(db: Session, project_id: str) -> int:
    """Withdraw unreviewed cases that no longer apply. A person's approval is only undone when they rejected the requirement."""
    rejected = 0
    cases = db.scalars(select(TestCase).where(TestCase.project_id == project_id)).all()
    for case in cases:
        if case.requirement_id is None or case.eligibility == "AUTO" or case.approval_status == "rejected":
            continue
        requirement = db.get(Requirement, case.requirement_id)
        if requirement is None or requirement.approval_status == "rejected":
            case.approval_status = "rejected"
            rejected += 1
            continue
        if case.approval_status != "pending":
            continue
        if (
            classify_requirement(requirement.rule_text, requirement.page_ref)[0] == "label"
            or case.scenario_type not in applicable_scenario_types(requirement.rule_text, requirement.page_ref)
        ):
            case.approval_status = "rejected"
            rejected += 1
    return rejected


def qa_status(db: Session, project_id: str) -> dict:
    source = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == project_id).order_by(SourceRegistry.imported_at.desc())).first()
    requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id)).all()
    analysis = load_analysis(db, project_id, source.id) if source else None
    review = []
    labels_pending = 0
    clear_pending = 0
    approved_labels = []
    for item in requirements:
        decision, reason = classify_requirement(item.rule_text, item.page_ref)
        if item.approval_status == "pending":
            if decision == "unclear":
                review.append({"id": item.id, "rule_text": item.rule_text, "page_ref": item.page_ref, "reason": reason})
            elif decision == "label":
                labels_pending += 1
            else:
                clear_pending += 1
        elif item.approval_status == "approved" and decision == "label":
            approved_labels.append({"id": item.id, "rule_text": item.rule_text, "page_ref": item.page_ref, "reason": reason})
    questions = []
    if analysis:
        questions = [{"title": item.title, "description": item.description, "source_refs": item.source_refs} for item in analysis.questions if item.status == "open"]
    scenario_total = db.scalar(select(func.count()).select_from(TestCase).where(TestCase.project_id == project_id, TestCase.requirement_id.is_not(None))) or 0
    scenario_approved = db.scalar(select(func.count()).select_from(TestCase).where(TestCase.project_id == project_id, TestCase.requirement_id.is_not(None), TestCase.approval_status == "approved")) or 0
    pending_cases = db.scalar(select(func.count()).select_from(TestCase).where(TestCase.project_id == project_id, TestCase.requirement_id.is_not(None), TestCase.approval_status == "pending")) or 0
    smoke = db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.requirement_id.is_(None), TestCase.eligibility == "AUTO")).first()
    gaps = [{"title": item.title, "description": item.description, "source_refs": item.source_refs} for item in analysis.gaps if item.status == "open"] if analysis else []
    covered = set(db.scalars(select(TestCase.requirement_id).where(TestCase.project_id == project_id, TestCase.requirement_id.is_not(None), TestCase.approval_status != "rejected")).all())
    approved_without_cases = sum(
        1 for item in requirements
        if item.approval_status == "approved" and item.category != "duplicate" and item.id not in covered
        and classify_requirement(item.rule_text, item.page_ref)[0] != "label"
    )
    return {
        "approved_without_cases": approved_without_cases,
        "scenario_total": scenario_total,
        "scenario_approved": scenario_approved,
        "source_file": source.file_name if source else None,
        "analysis_status": analysis.status if analysis else None,
        "questions": questions,
        "review": review[:30],
        "review_count": len(review),
        "clear_pending": clear_pending,
        "labels_pending": labels_pending,
        "approved_labels": approved_labels[:20],
        "approved_label_count": len(approved_labels),
        "pending_scenarios": pending_cases,
        "ready_to_run": bool(source) and bool(approved_without_cases),
        "can_run": bool(source),
        "gaps": gaps,
        "gap_count": len(gaps),
        "smoke": None if smoke is None else {"id": smoke.id, "title": smoke.title, "approval_status": smoke.approval_status, "status": smoke.status},
    }


def run_qa(db: Session, project_id: str) -> dict:
    source = db.scalars(select(SourceRegistry).where(SourceRegistry.project_id == project_id).order_by(SourceRegistry.imported_at.desc())).first()
    if source is None:
        return {"ran": False, "message": "Upload a specification before running QA.", "status": qa_status(db, project_id)}
    extracted = extract_source_text(source)
    ensure_analysis(db, project_id, source, extracted)
    requirements = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.source_id == source.id)).all()
    repair_requirement_refs(requirements, extracted)
    from .services import repair_requirement_actors
    repair_requirement_actors(requirements)

    clear_suggested = 0
    labels_flagged = 0
    left_for_review = 0
    for item in requirements:
        if item.approval_status != "pending":
            continue
        decision, _reason = classify_requirement(item.rule_text, item.page_ref)
        if decision == "label":
            item.category = "not_a_requirement"
            labels_flagged += 1
        elif decision == "clear":
            item.category = "functional"
            item.confidence = 0.8
            clear_suggested += 1
        else:
            item.category = "needs_review"
            left_for_review += 1
    db.flush()
    duplicates_flagged = reject_duplicate_requirements(requirements)
    db.flush()

    created_total = 0
    skipped_total = 0
    approved_requirements = [
        item for item in requirements
        if item.approval_status == "approved"
        and item.category != "duplicate"
        and classify_requirement(item.rule_text, item.page_ref)[0] != "label"
    ]
    for requirement in approved_requirements:
        created, skipped = create_test_cases(db, project_id, requirement)
        for case in created:
            enrich_case(db, case, force=True)
        created_total += len(created)
        skipped_total += skipped
    db.flush()
    prune_inapplicable_cases(db, project_id)
    analysis = load_analysis(db, project_id, source.id)
    if analysis:
        from .traceability import sync_business_rules
        sync_business_rules(db, project_id, analysis)
    for case in db.scalars(select(TestCase).where(TestCase.project_id == project_id, TestCase.requirement_id.is_not(None), TestCase.approval_status != "rejected")).all():
        enrich_case(db, case, force=False)

    ready_cases = 0
    held_cases = 0
    cases = db.scalars(select(TestCase).where(TestCase.project_id == project_id)).all()
    for case in cases:
        if case.requirement_id is None or case.eligibility == "AUTO" or case.approval_status != "pending":
            continue
        requirement = db.get(Requirement, case.requirement_id)
        if requirement is not None and requirement.approval_status == "approved" and _case_is_ready(case, requirement):
            ready_cases += 1
        else:
            held_cases += 1

    record_event(
        db,
        project_id=project_id,
        action="qa.pipeline.ran",
        entity_type="project",
        entity_id=project_id,
        details={
            "clear_suggested": clear_suggested,
            "labels_flagged": labels_flagged,
            "left_for_review": left_for_review,
            "scenarios_created": created_total,
            "scenarios_ready": ready_cases,
            "duplicates_flagged": duplicates_flagged,
        },
    )
    db.commit()
    status = qa_status(db, project_id)
    validation = validate_project(db, project_id)
    return {
        "ran": True,
        "message": "QA run finished. Nothing was approved for you: every item is waiting for your decision, sorted so the clear ones are quick to approve.",
        "requirements": {
            "clear_suggested": clear_suggested,
            "labels_flagged": labels_flagged,
            "left_for_review": left_for_review,
            "duplicates_flagged": duplicates_flagged,
        },
        "scenarios": {
            "created": created_total,
            "duplicates_skipped": skipped_total,
            "ready": ready_cases,
            "left_for_review": held_cases,
        },
        "status": status,
        "validation": {
            "ready_for_export": validation["ready_for_export"],
            "issues": validation["issues"],
            "requirements": validation["requirements"],
            "scenarios": validation["scenarios"],
        },
    }


def _case_is_ready(case: TestCase, requirement: Requirement) -> bool:
    if not requirement.page_ref or not case.expected_result.strip():
        return False
    details = case_details(case)
    steps = details.get("steps") or []
    if len(steps) < 3:
        return False
    actions = [str(step.get("action") or "") for step in steps]
    if actions and all(any(marker in action.strip().casefold() for marker in GENERIC_STEPS) for action in actions):
        return False
    trace = details.get("trace") or {}
    if trace.get("requirement_id") and trace.get("requirement_id") != requirement.id:
        return False
    if trace.get("page_ref") and trace.get("page_ref") != requirement.page_ref:
        return False
    try:
        json.loads(case.steps_json or "[]")
    except json.JSONDecodeError:
        return False
    return True
