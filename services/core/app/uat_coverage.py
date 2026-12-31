"""How much of the website, the document and the access rules the checks of a round have covered, and what changed on the site."""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import parse_qsl

from .uat_generate import is_open, merge_screens

ID_PART = re.compile(r"^(\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{16,}|[A-Za-z]{1,8}[-_]?\d{3,}[\w-]*"
                     r"|(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{20,})$", re.I)
PAGING = re.compile(r"page|offset|limit|size|token|id$", re.I)
USED = re.compile(r'^(?:Click|Confirm|Download from|Double-clicking) "(.+?)"|^Row ".*?": (.+)$|^"(.+?)" does not save$|^"(.+?)" is (?:not )?available$')
FILLED = re.compile(r'^(?:Fill|Pick|Select) "(.+?)"')


def key_of(route: str) -> str:
    """The same screen key the site mapper uses, so /orders/101 and /orders/205 are one screen."""
    path = re.split(r"[?#]", route)[0]
    tail = route[len(path):]
    parts = lambda text: "/".join(":id" if ID_PART.match(p) else p for p in text.split("/"))  # noqa: E731
    kept = ""
    if tail.startswith("?"):
        kept = "&".join(f"{k}={v}" for k, v in parse_qsl(tail[1:].split("#")[0], keep_blank_values=True) if not PAGING.search(k) and not ID_PART.match(v))
    hashed = parts(tail[tail.index("#/"):]) if "#/" in tail else ""
    return parts(path.rstrip("/") or "/") + (f"?{kept}" if kept else "") + hashed


def _done(check: dict) -> bool:
    return check["run_status"] == "done" and check["review"].get("result") != "blocked"


def _state(tested: bool, planned: bool) -> str:
    return "tested" if tested else "waiting" if planned else "none"


def what_ran(checks: list[dict]) -> dict:
    """Screens opened and controls used by finished checks, read from their evidence."""
    screens: dict[str, set[str]] = {}
    actions: set[tuple[str, str]] = set()
    fields: set[tuple[str, str]] = set()
    for check in checks:
        # A check that a page is refused says nothing about how that page works.
        if not _done(check) or check["definition"].get("access") == "denied":
            continue
        for step in check["run"].get("steps") or []:
            if step.get("status") == "BLOCKED":
                continue
            # The screen the step started on: later clicks may have moved on to another address.
            key = key_of(step.get("opened_path") or step.get("path") or "/")
            screens.setdefault(key, set()).add(check["ref"])
            for item in step.get("checks") or []:
                label = item.get("label") or ""
                used = USED.match(label)
                if used:
                    actions.add((key, next(g for g in used.groups() if g).casefold()))
                filled = FILLED.match(label)
                if filled:
                    fields.add((key, filled.group(1).casefold()))
    return {"screens": screens, "actions": actions, "fields": fields}


def site_coverage(states: dict[str, dict], checks: list[dict]) -> dict:
    merged = merge_screens(states)
    ran = what_ran(checks)
    planned = {c.removeprefix("screen:") for check in checks for c in check["definition"].get("covers") or [] if c.startswith("screen:")}
    modules: dict[str, dict] = {}
    rows = []
    for screen in merged.values():
        views = [own for own in screen["roles"].values() if is_open(own)]
        key = screen["key"]
        opened = key in ran["screens"]
        actions, tabs, fields = set(), set(), set()
        for own in views:
            actions |= {a["label"] for a in own.get("actions") or [] if not a.get("disabled")} | set(own.get("row_actions") or [])
            tabs |= {t["name"] for t in own.get("tabs") or [] if not t.get("selected")}
            fields |= {f["label"] for f in own.get("fields") or []}
            for form in own.get("forms") or []:
                fields |= {f["label"] for f in form.get("fields") or [] if not f.get("disabled") and not f.get("read_only")}
        # A form that opens on its own page is filled on that address.
        places = {key} | {key_of(f["path"]) for own in views for f in own.get("forms") or [] if f.get("path")}
        used = {label for at, label in ran["actions"] if at in places}
        typed = {label for at, label in ran["fields"] if at in places}
        hit = lambda names, seen: sorted(n for n in names if n.casefold() in seen)  # noqa: E731
        row = {"key": key, "path": screen["path"], "title": screen["title"], "module": screen["module"], "kind": screen["kind"],
               "state": _state(opened, key in planned) if views else "closed", "checks": sorted(ran["screens"].get(key, set()))[:20],
               "actions": len(actions), "actions_tested": len(hit(actions, used)), "tabs": len(tabs), "tabs_tested": len(hit(tabs, used)),
               "fields": len(fields), "fields_tested": len(hit(fields, typed)),
               "left": sorted((actions - set(hit(actions, used))) | (tabs - set(hit(tabs, used))))[:40]}
        rows.append(row)
        total = modules.setdefault(screen["module"], Counter())
        if views:
            total.update({"screens": 1, "screens_tested": int(opened), "screens_waiting": int(row["state"] == "waiting"),
                          **{k: row[k] for k in ("actions", "actions_tested", "tabs", "tabs_tested", "fields", "fields_tested")}})
        else:
            total.update({"closed": 1})
    keys = ("screens", "screens_tested", "screens_waiting", "actions", "actions_tested", "tabs", "tabs_tested", "fields", "fields_tested", "closed")
    problems = [{"role": role, **p} for role, state in states.items() for p in (state.get("problems") or [])[:100]]
    return {"modules": [{"module": name, **{k: total.get(k, 0) for k in keys}} for name, total in modules.items()], "screens": rows,
            "not_reached": problems[:300]}


def type_coverage(checks: list[dict]) -> dict:
    """How many checks of each type every module has, and how many of them ran."""
    types: list[str] = []
    rows: dict[str, dict[str, list[int]]] = {}
    for check in checks:
        kind, module = check["definition"].get("type") or "Other", check["definition"]["module"]
        if kind not in types:
            types.append(kind)
        cell = rows.setdefault(module, {}).setdefault(kind, [0, 0])
        cell[0] += 1
        cell[1] += int(_done(check))
    return {"types": types, "modules": [{"module": module, "cells": cells} for module, cells in rows.items()]}


def plan_coverage(plan: dict | None, checks: list[dict]) -> list[dict]:
    linked: dict[str, list[dict]] = {}
    for check in checks:
        for cover in check["definition"].get("covers") or []:
            if cover.startswith("plan:"):
                linked.setdefault(cover[5:], []).append(check)
    out = []
    for item in (plan or {}).get("items") or []:
        if item["section"] == "questions" or item["status"] == "rejected":
            continue
        mine = linked.get(item["id"], [])
        asks = [c["ref"] for c in mine if c["definition"].get("questions")]
        out.append({"id": item["id"], "section": item["section"], "module": item["module"], "title": item["title"],
                    "state": "question" if asks and not any(_done(c) for c in mine) else _state(any(_done(c) for c in mine), bool(mine)),
                    "failed": any(c["review"].get("result") == "fail" for c in mine), "checks": [c["ref"] for c in mine][:20]})
    return out


def access_results(checks: list[dict], rules: dict[str, dict[str, str]]) -> dict[tuple[str, str], dict]:
    """The result for each role and access rule, taken from the step that tested it."""
    out: dict[tuple[str, str], dict] = {}
    for check in checks:
        d = check["definition"]
        for cover in d.get("covers") or []:
            kind, _, rest = cover.partition(":")
            role, _, key = rest.partition("|")
            if kind == "nav":
                # Opening a screen also proves an "allowed" rule for it.
                key = f"screen:{key}"
                if rules.get(key, {}).get(role) != "allowed":
                    continue
            elif kind != "access":
                continue
            result = "waiting"
            if check["run_status"] == "done":
                target = key.split(":", 1)[1]
                label = target.rsplit("#", 1)[1] if key.startswith("action:") and "#" in target else ""
                screen = target.rsplit("#", 1)[0] if label else target
                found = None
                for step in check["run"].get("steps") or []:
                    if key_of(step.get("path") or "/") != screen:
                        continue
                    if label:
                        found = next((c.get("result") for c in step.get("checks") or [] if (c.get("label") or "").startswith(f'"{label}" is ')), None)
                    else:
                        found = {"PASS": "PASS", "FAIL": "FAIL"}.get(step.get("status"), "NEEDS_EXPECTATION")
                    if found:
                        break
                # A person's decision on the whole check wins over a step that failed for another reason.
                verdict = check["review"].get("result")
                result = "blocked" if verdict == "blocked" else "pass" if found == "PASS" or (found and verdict in ("pass", "info")) \
                    else "fail" if found == "FAIL" and verdict == "fail" else "review"
            out[(role, key)] = {"result": result, "ref": check["ref"], "check_id": check["id"]}
    return out


def _shape(s: dict) -> dict[str, set[str]]:
    fields = lambda items: {f"{f['label']} ({f['type']}{', required' if f.get('required') else ''})" for f in items or []}  # noqa: E731
    return {
        "actions": {a["label"] for a in s.get("actions") or []} | set(s.get("row_actions") or []),
        "tabs": {t["name"] for t in s.get("tabs") or []},
        "columns": {c for part in s.get("lists") or [] for c in part.get("columns") or []},
        "fields": fields(s.get("fields")) | {f"{form['opener']}: {name}" for form in s.get("forms") or [] for name in fields(form.get("fields"))},
    }


def map_changes(before: dict[str, dict], after: dict[str, dict], checks: list[dict]) -> list[dict]:
    """New, changed and missing screens between two site maps, for roles mapped both times."""
    using: dict[str, list[str]] = {}
    for check in checks:
        for cover in check["definition"].get("covers") or []:
            if cover.startswith("screen:"):
                using.setdefault(cover[7:], []).append(check["ref"])
    out = []
    for role, state in after.items():
        if role not in before:
            continue
        old = {s["key"]: s for s in before[role].get("screens") or [] if not s.get("duplicate")}
        new = {s["key"]: s for s in state.get("screens") or [] if not s.get("duplicate")}
        entry = lambda s, change, details: {"role": role, "change": change, "key": s["key"], "path": s.get("landed") or s["path"],  # noqa: E731
                                            "title": s.get("title") or s["path"], "details": details, "checks": using.get(s["key"], [])[:30]}
        for key, s in new.items():
            if key not in old:
                out.append(entry(s, "new", []))
                continue
            details = []
            for name, now in _shape(s).items():
                was = _shape(old[key])[name]
                if now - was:
                    details.append(f"New {name}: {', '.join(sorted(now - was)[:12])}")
                if was - now:
                    details.append(f"Missing {name}: {', '.join(sorted(was - now)[:12])}")
            for flag, text in (("error", "now shows an error"), ("denied", "is now refused for this role")):
                if s.get(flag) and not old[key].get(flag):
                    details.append(f"The screen {text}")
                elif old[key].get(flag) and not s.get(flag):
                    details.append("The screen opens again")
            if details:
                out.append(entry(s, "changed", details))
        # A map that did not finish cannot show that a screen is gone.
        if state.get("ended") == "finished":
            out += [entry(s, "missing", []) for key, s in old.items() if key not in new]
    return out
