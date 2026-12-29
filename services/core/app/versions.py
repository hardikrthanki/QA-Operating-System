from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import record_event
from .models import ProjectSetting, Requirement, SourceRegistry, TestCase
from .services import create_test_cases, extract_actors
from .traceability import _normalize_text, enrich_case

CHANGE_THRESHOLD = 0.6
STOP_WORDS = {"the", "and", "for", "with", "that", "this", "are", "was", "will", "must", "shall", "can", "not", "from", "into", "when", "then"}


def diff_setting_name(source_id: str) -> str:
    return f"source_diff:{source_id}"


def _words(value: str) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9]+", value.casefold()) if (len(word) >= 3 or word.isdigit()) and word not in STOP_WORDS}


def _similarity(left: str, right: str) -> float:
    a, b = _words(left), _words(right)
    if not a or not b or len(a & b) / len(a | b) < 0.35:
        return 0.0
    return SequenceMatcher(None, _normalize_text(left), _normalize_text(right)).ratio()


def _req_view(item: Requirement) -> dict:
    return {"requirement_id": item.id, "rule_text": item.rule_text, "page_ref": item.page_ref, "approval_status": item.approval_status}


def _cases_for(db: Session, requirement_id: str) -> list[TestCase]:
    return [case for case in db.scalars(select(TestCase).where(TestCase.requirement_id == requirement_id)).all() if case.approval_status != "rejected"]


def _impact(db: Session, requirement: Requirement) -> dict:
    cases = _cases_for(db, requirement.id)
    return {
        "affected_cases": [case.id for case in cases],
        "affected_approved": sum(1 for case in cases if case.approval_status == "approved"),
    }


def previous_source(db: Session, project_id: str, exclude_id: str) -> SourceRegistry | None:
    return db.scalars(
        select(SourceRegistry)
        .where(SourceRegistry.project_id == project_id, SourceRegistry.id != exclude_id)
        .order_by(SourceRegistry.imported_at.desc())
    ).first()


def _new_requirement(project_id: str, source_id: str, rule_text: str, page_ref: str | None, category: str = "functional") -> Requirement:
    return Requirement(
        id=str(uuid4()), project_id=project_id, source_id=source_id, page_ref=page_ref, rule_text=rule_text,
        actors_json=json.dumps(extract_actors(rule_text)), category=category,
        provenance="imported", confidence=None, approval_status="pending",
    )


def import_new_version(db: Session, project_id: str, previous: SourceRegistry, source: SourceRegistry, candidates: list[tuple[str, str | None]]) -> dict:
    old_items = db.scalars(select(Requirement).where(Requirement.project_id == project_id, Requirement.source_id == previous.id)).all()
    carried = [item for item in old_items if item.provenance == "ai_suggested"]
    comparable = [item for item in old_items if item.provenance != "ai_suggested"]
    by_text: dict[str, list[Requirement]] = {}
    for item in sorted(comparable, key=lambda value: value.approval_status == "rejected"):
        by_text.setdefault(_normalize_text(item.rule_text), []).append(item)

    matched_old: set[str] = set()
    unchanged = 0
    pending_new: list[tuple[int, str, str | None]] = []
    for index, (rule_text, page_ref) in enumerate(candidates):
        bucket = by_text.get(_normalize_text(rule_text)) or []
        if bucket:
            item = bucket.pop(0)
            matched_old.add(item.id)
            item.source_id = source.id
            item.page_ref = page_ref
            unchanged += 1
        else:
            pending_new.append((index, rule_text, page_ref))

    open_old = [item for item in comparable if item.id not in matched_old and item.approval_status != "rejected"]
    pairs = []
    for index, rule_text, page_ref in pending_new:
        for item in open_old:
            score = _similarity(rule_text, item.rule_text)
            if score >= CHANGE_THRESHOLD:
                pairs.append((score, index, item))
    pairs.sort(key=lambda value: -value[0])
    paired_new: dict[int, tuple[float, Requirement]] = {}
    for score, index, item in pairs:
        if index in paired_new or item.id in matched_old:
            continue
        paired_new[index] = (score, item)
        matched_old.add(item.id)

    items: list[dict] = []
    for index, rule_text, page_ref in pending_new:
        pair = paired_new.get(index)
        new_item = _new_requirement(project_id, source.id, rule_text, page_ref, "changed" if pair else "functional")
        db.add(new_item)
        db.flush()
        if pair:
            score, old = pair
            items.append({"id": str(uuid4()), "kind": "changed", "status": "open", "similarity": round(score, 2), "old": _req_view(old), "new": _req_view(new_item), **_impact(db, old)})
        else:
            items.append({"id": str(uuid4()), "kind": "added", "status": "info", "new": _req_view(new_item), "affected_cases": [], "affected_approved": 0})

    for item in comparable:
        if item.id in matched_old or item.approval_status == "rejected":
            continue
        items.append({"id": str(uuid4()), "kind": "removed", "status": "open", "old": _req_view(item), **_impact(db, item)})

    for item in carried:
        item.source_id = source.id

    diff = {
        "source_id": source.id,
        "previous_source_id": previous.id,
        "previous_file_name": previous.file_name,
        "compared_at": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "unchanged": unchanged,
            "changed": sum(1 for item in items if item["kind"] == "changed"),
            "added": sum(1 for item in items if item["kind"] == "added"),
            "removed": sum(1 for item in items if item["kind"] == "removed"),
            "carried": len(carried),
        },
        "items": items,
    }
    db.add(ProjectSetting(id=str(uuid4()), project_id=project_id, name=diff_setting_name(source.id), value_json=json.dumps(diff, ensure_ascii=False)))
    record_event(db, project_id=project_id, action="source.version.compared", entity_type="source", entity_id=source.id, details={"previous_source_id": previous.id, **diff["counts"]})
    return diff


def _load(db: Session, project_id: str, source_id: str) -> tuple[ProjectSetting | None, dict | None]:
    setting = db.scalar(select(ProjectSetting).where(ProjectSetting.project_id == project_id, ProjectSetting.name == diff_setting_name(source_id)))
    if setting is None:
        return None, None
    return setting, json.loads(setting.value_json or "{}")


def _refresh_counts(db: Session, diff: dict) -> dict:
    for item in diff.get("items") or []:
        for side in ("old", "new"):
            view = item.get(side)
            if view:
                current = db.get(Requirement, view["requirement_id"])
                view["approval_status"] = current.approval_status if current else "deleted"
    diff["open"] = sum(1 for item in diff.get("items") or [] if item.get("status") == "open")
    return diff


def load_diff(db: Session, project_id: str, source_id: str) -> dict | None:
    _setting, diff = _load(db, project_id, source_id)
    return _refresh_counts(db, diff) if diff else None


def _reject(db: Session, requirement: Requirement) -> int:
    requirement.approval_status = "rejected"
    count = 0
    for case in db.scalars(select(TestCase).where(TestCase.requirement_id == requirement.id)).all():
        if case.approval_status != "rejected":
            case.approval_status = "rejected"
            count += 1
    return count


ACTIONS = {"changed": {"use_new", "keep_old"}, "removed": {"retire", "keep"}}


def resolve_item(db: Session, project_id: str, source_id: str, item_id: str, action: str) -> dict:
    setting, diff = _load(db, project_id, source_id)
    if setting is None or not diff:
        raise LookupError("No version comparison exists for this document")
    item = next((value for value in diff.get("items") or [] if value.get("id") == item_id), None)
    if item is None:
        raise LookupError("Change not found")
    if action not in ACTIONS.get(item["kind"], set()):
        raise ValueError(f"'{action}' is not a valid action for a {item['kind']} requirement")
    if item.get("status") != "open":
        raise ValueError("This change has already been resolved")
    old = db.get(Requirement, item["old"]["requirement_id"]) if item.get("old") else None
    new = db.get(Requirement, item["new"]["requirement_id"]) if item.get("new") else None
    result: dict = {"cases_rejected": 0, "cases_created": 0}
    if action == "use_new":
        if old:
            result["cases_rejected"] = _reject(db, old)
        if new:
            new.approval_status = "approved"
            new.provenance = "confirmed"
            db.flush()
            created, _skipped = create_test_cases(db, project_id, new)
            for case in created:
                enrich_case(db, case, force=True)
            result["cases_created"] = len(created)
    elif action == "keep_old":
        if new:
            _reject(db, new)
        if old:
            old.source_id = source_id
            if new and new.page_ref:
                old.page_ref = new.page_ref
    elif action == "retire":
        if old:
            result["cases_rejected"] = _reject(db, old)
    elif action == "keep" and old:
        old.source_id = source_id
    item.update({"status": "resolved", "action": action, "resolved_at": datetime.now(timezone.utc).isoformat(), **result})
    setting.value_json = json.dumps(diff, ensure_ascii=False)
    record_event(db, project_id=project_id, action="source.version.resolved", entity_type="source", entity_id=source_id, details={"kind": item["kind"], "action": action, **result})
    db.commit()
    return _refresh_counts(db, diff)
