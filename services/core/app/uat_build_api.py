"""Routes that draft checks for a UAT Testing round, keep its access rules and show what has been covered."""
from __future__ import annotations

import json
from collections import Counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import uat_coverage, uat_generate, uat_plan
from . import uat_testing as ut
from .db import get_db
from .models import UatTestCheck, UatTestRound
from .uat_discovery import _LOCK, FOLDER, is_mapping, read_json, role_states, site_screens, write_json


class BuildIn(BaseModel):
    kinds: list[Literal["screens", "flows", "logic", "access"]] = Field(min_length=1, max_length=4)
    depth: Literal["essential", "full"] = "essential"
    preview: bool = False


class AccessIn(BaseModel):
    # screen or action key -> role -> allowed, denied or "" to clear.
    rules: dict[str, dict[str, Literal["", "allowed", "denied"]]] = Field(max_length=5000)


def register(router: APIRouter, core, *, get_round, roles_of, round_dir, upload_dir, checks_of, check_view, editable, add_checks, audit, touch) -> None:
    def folder_of(rnd: UatTestRound):
        return round_dir(rnd.project_id, rnd.id) / FOLDER

    def plan_of(db: Session, rnd: UatTestRound) -> dict | None:
        folder = folder_of(rnd)
        plan = read_json(folder / "plan.json")
        return uat_plan.view(plan, list(roles_of(db, rnd.project_id)), site_screens(folder, read_json(folder / "site-map.json"))) if plan else None

    def rules_of(rnd: UatTestRound) -> dict:
        return (read_json(folder_of(rnd) / "access.json") or {}).get("rules") or {}

    def views_of(db: Session, rnd: UatTestRound) -> list[dict]:
        roles = roles_of(db, rnd.project_id)
        return [check_view(c, roles, full=True) for c in checks_of(db, rnd.id)]

    def builder(db: Session, rnd: UatTestRound, depth: str = "essential", covered=frozenset(), views: list[dict] = ()) -> uat_generate.Builder:
        known = roles_of(db, rnd.project_id)
        states = {role: state for role, state in role_states(folder_of(rnd)).items() if role in known}
        seen: dict[str, list[str]] = {}
        texts: dict[str, str] = {}
        for view in views:
            for step in view["run"].get("steps") or [] if view["run_status"] == "done" else []:
                capture = step.get("capture") or {}
                path = capture.get("path")
                if path and step.get("status") == "PASS":
                    names = seen.setdefault(uat_coverage.key_of(path), [])
                    names += [b for b in capture.get("buttons") or [] if b not in names]
                    texts.setdefault(path, capture.get("text") or "")
        uploads = upload_dir(rnd.project_id)
        settings = json.loads(rnd.settings_json or "{}")
        return uat_generate.Builder(
            states, plan_of(db, rnd), profile=core._load_profile(db, rnd.project_id), rules=rules_of(rnd),
            uploads=sorted(p.name for p in uploads.iterdir() if p.is_file()) if uploads.is_dir() else [],
            seen=seen, texts=texts, coverage=settings.get("coverage") or [], depth=depth, covered=covered)

    @router.post("/rounds/{round_id}/build")
    def build(project_id: str, round_id: str, payload: BuildIn, db: Session = Depends(get_db)):
        """Drafts checks. Drafts PIOS made earlier are refreshed; anything approved, edited or already run is kept."""
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        if is_mapping(rnd.id):
            raise HTTPException(status_code=409, detail="Wait for the site map to finish first")
        views = views_of(db, rnd)
        rows: dict[str, UatTestCheck] = {c.id: c for c in checks_of(db, rnd.id)}
        fresh = [v for v in views if v["definition"].get("generated") in payload.kinds and v["approval_status"] == "draft" and v["run_status"] != "done"]
        fresh_ids = {v["id"] for v in fresh}
        kept = [v for v in views if v["id"] not in fresh_ids]
        covered = {c for v in kept for c in v["definition"].get("covers") or []}
        made = builder(db, rnd, payload.depth, covered, views)
        if not made.screens:
            raise HTTPException(status_code=409, detail="Map the website first. PIOS drafts checks from the screens it finds.")
        if "flows" in payload.kinds and made.plan is None and payload.kinds == ["flows"]:
            raise HTTPException(status_code=409, detail="Read a document on the Test plan tab first. Flows come from its workflow steps.")
        made.build(payload.kinds)

        kept_keys = {v["definition"].get("source_key"): v["ref"] for v in kept if v["definition"].get("source_key")}
        wanted = [d for d in made.out if d["raw"]["source_key"] not in kept_keys]
        by_key = {v["definition"]["source_key"]: v for v in fresh}
        # Other checks may depend on a draft, so those drafts stay in place.
        needed = {v["definition"].get("depends_on") for v in kept} - {""}
        refs = dict(kept_keys)
        same, stale = 0, []
        new = []
        for draft in wanted:
            raw = draft["raw"]
            old = by_key.pop(raw["source_key"], None)
            depends = refs.get(draft["needs"], "") if draft["needs"] else ""
            if old and (old["ref"] in needed or ut.same_content(old["definition"], ut.definition(ut.validate(ut.CheckIn, {**raw, "depends_on": depends})))):
                refs[raw["source_key"]] = old["ref"]
                same += 1
                continue
            if old:
                stale.append(old)
            new.append(draft)
        stale += [v for v in by_key.values() if v["ref"] not in needed]
        room = ut.MAX_CHECKS - (len(views) - len(stale))
        dropped = max(0, len(new) - room)
        new = new[:max(0, room)]
        summary = {
            "total": len(new), "kept": len(wanted) - len(new) - dropped + sum(d["raw"]["source_key"] in kept_keys for d in made.out),
            "removed": len(stale), "did_not_fit": dropped,
            "saves_data": sum(d["writes"] for d in new), "questions": sum(d["asks"] for d in new),
            "kinds": {k: sum(d["kind"] == k for d in new) for k in payload.kinds},
            "types": dict(Counter(d["raw"]["type"] for d in new)),
            "modules": [{"module": m, "count": n} for m, n in Counter(d["raw"]["module"] for d in new).most_common()],
            "sample": [{"title": d["raw"]["title"], "module": d["raw"]["module"], "role": d["raw"]["role"], "kind": d["kind"], "steps": d["raw"]["steps"]} for d in new[:300]],
            "skipped": made.skipped,
        }
        if payload.preview:
            return summary
        # Only drafts nobody has touched are replaced. Kept checks never depend on them.
        for view in stale:
            db.delete(rows[view["id"]])
        db.flush()
        kinds = {d["raw"]["source_key"]: d["kind"] for d in new}
        number = max((int(v["ref"].split("-")[-1]) for v in views if v not in stale and v["ref"].split("-")[-1].isdigit()), default=0)
        items = []
        for at, draft in enumerate(new, 1):
            raw = dict(draft["raw"])
            if draft["needs"] in refs:
                raw["depends_on"] = refs[draft["needs"]]
            refs[raw["source_key"]] = f"UAT-{number + at:03d}"
            items.append(raw)
        added = add_checks(db, rnd, items) if items else []
        for row in added:
            d = json.loads(row.definition_json)
            # Marks an untouched draft. Editing a check drops this mark, so the edit is never overwritten.
            row.definition_json = json.dumps({**d, "generated": kinds[d["source_key"]]}, ensure_ascii=False)
        audit(db, project_id, "checks_drafted", rnd.id, {"kinds": payload.kinds, "depth": payload.depth, "added": len(added), "removed": len(stale)})
        db.commit()
        return summary

    # ---------- access rules ----------
    def access_view(db: Session, rnd: UatTestRound) -> dict:
        made = builder(db, rnd)
        rules = rules_of(rnd)
        results = uat_coverage.access_results(views_of(db, rnd), rules)
        rows = []
        for row in made.access_items():
            chosen = rules.get(row["key"], {})
            rows.append({**{k: row[k] for k in ("key", "kind", "label", "screen", "path", "module", "source")},
                         "roles": {role: {"seen": row["seen"][role], "says": row["says"].get(role, ""), "rule": chosen.get(role, ""),
                                          **({"check": results[(role, row["key"])]} if (role, row["key"]) in results else {})} for role in made.states}})
        return {"roles": list(made.states), "rows": rows}

    @router.get("/rounds/{round_id}/access")
    def read_access(project_id: str, round_id: str, db: Session = Depends(get_db)):
        return access_view(db, get_round(db, project_id, round_id))

    @router.put("/rounds/{round_id}/access")
    def save_access(project_id: str, round_id: str, payload: AccessIn, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        editable(rnd)
        known = {row["key"] for row in builder(db, rnd).access_items()}
        roles = set(roles_of(db, project_id))
        with _LOCK:
            rules = rules_of(rnd)
            for key, choice in payload.rules.items():
                if key not in known or not set(choice) <= roles:
                    raise HTTPException(status_code=422, detail="This screen, action or role is not on the site map any more. Reload the page.")
                merged = {**rules.get(key, {}), **choice}
                rules[key] = {role: value for role, value in merged.items() if value}
            write_json(folder_of(rnd) / "access.json", {"rules": {k: v for k, v in rules.items() if v}})
        touch(rnd)
        audit(db, project_id, "access_rules_saved", rnd.id, {"items": len(payload.rules)})
        db.commit()
        return access_view(db, rnd)

    # ---------- coverage and changes ----------
    @router.get("/rounds/{round_id}/site-coverage")
    def read_coverage(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        views = views_of(db, rnd)
        states = role_states(folder_of(rnd))
        return {"site": uat_coverage.site_coverage(states, views) if states else None,
                "plan": uat_coverage.plan_coverage(read_json(folder_of(rnd) / "plan.json"), views), "types": uat_coverage.type_coverage(views)}

    @router.get("/rounds/{round_id}/site-map/changes")
    def read_changes(project_id: str, round_id: str, db: Session = Depends(get_db)):
        rnd = get_round(db, project_id, round_id)
        before = role_states(folder_of(rnd), previous=True)
        if not before or is_mapping(rnd.id):
            return {"changes": None}
        return {"changes": uat_coverage.map_changes(before, role_states(folder_of(rnd)), views_of(db, rnd))}
