"""A reviewable test plan read from a project document: what to test, business rules, dependencies and open questions."""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .analysis_insights import (
    AUTOMATIC, CHANGE_VERB, SECTION_LABELS, STRONG_RULE, Resolver, _body, _module_of, _parse_row, _place,
    _resolve_numbers, _roles, _sentences, _short, _tokens, build_modules, explain_rule,
)
from .traceability import _paragraphs, build_source_analysis, extract_csv_text, extract_source_text

SECTIONS = ("tests", "rules", "dependencies", "questions")
PREFIX = {"tests": "T", "rules": "R", "dependencies": "D", "questions": "Q"}
LIMITS = {"tests": 600, "rules": 300, "dependencies": 200, "questions": 200}

RULE_KINDS = (
    ("Calculation", re.compile(r"\bcalculat\w*|\bcomput\w*|\bformula\s*[:=]|\bmultipl\w*|\bsum of\b|\btotal\s*(?:=|is)|\d\s*%|\bpercent\w*", re.I)),
    ("Limit", re.compile(r"\b(?:maximum|minimum|at most|at least|up to|no more than|not more than|exceed\w*|limit\w*|within)\b[^.]{0,40}\d|\d[^.]{0,30}\b(?:maximum|minimum|limit)\b", re.I)),
    ("Who may do it", re.compile(r"\bonly\b[^.]{0,40}\b(?:can|may|allowed|see|view|access|approve)\b|\b(?:permission|access|allowed to|restricted?)\b|\bown\b", re.I)),
    ("Approval", re.compile(r"\bapprov\w*|\bverif\w*|\bauthori[sz]\w*|\bsign[- ]?off\b", re.I)),
    ("Automatic", AUTOMATIC),
    ("Required", re.compile(r"\bmandatory\b|\brequired\b|\bmust (?:have|be filled|enter|provide|select)\b", re.I)),
)
EXTRA_RULE = re.compile(
    r"\b(?:maximum|minimum|at most|at least|no more than|not more than|cannot exceed|must not exceed)\b[^.]{0,40}\d"
    r"|\bcalculat\w* (?:as|by|from|using|on)\b|\bformula\s*[:=]|\b\w+\s*=\s*\w+[^.]{0,30}[+*/×]"
    r"|\bonly (?:the )?[A-Z][\w ]{1,30} (?:can|may)\b|\bif\b[^.]{3,80}\b(?:then|will|is blocked|is rejected|cannot)\b", re.I)
NEEDS = re.compile(r"\b(?:depends on|dependent on|relies on|requires|prerequisite|must (?:first )?exist|before (?:you )?(?:can|using|creating))\b", re.I)
PROSE_ACTOR = re.compile(r"^(?:The |An? )?((?:[A-Z][a-z]+ ){0,2}[A-Z][a-z]+)\s+(?:then\s+)?(?:creates?|adds?|submits?|approves?|enters?|selects?|"
                         r"opens?|uploads?|reviews?|verifies?|confirms?|records?|assigns?|updates?|can|will|must|should)\b")
NOT_ACTOR = {"system", "it", "this", "that", "each", "every", "order", "record", "application", "app", "page", "screen", "user", "users"}
MENU_SPLIT = re.compile(r"\s*(?:→|->|>|»|/)\s*")
GENERIC = {_t for w in ("open", "view", "create", "add", "new", "all", "list", "detail", "details", "page", "screen", "manage",
                        "management", "data", "record", "records", "check", "set", "update", "review", "setup", "step", "module")
           for _t in _tokens(w)}


class PlanItemIn(BaseModel):
    module: str = Field(default="", max_length=120)
    title: str = Field(min_length=1, max_length=300)
    detail: str = Field(default="", max_length=4000)
    who: str = Field(default="", max_length=300)
    where: str = Field(default="", max_length=300)
    expected: str = Field(default="", max_length=2000)
    kind: str = Field(default="", max_length=60)
    needs: list[str] = Field(default_factory=list, max_length=30)
    affects: list[str] = Field(default_factory=list, max_length=30)
    how_to_test: str = Field(default="", max_length=4000)
    answer: str = Field(default="", max_length=2000)
    screen: str | None = Field(default=None, max_length=500)


class NewItemIn(PlanItemIn):
    section: Literal["tests", "rules", "dependencies", "questions"]


class StatusIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=2000)
    status: Literal["open", "accepted", "rejected"]


class RoleMapIn(BaseModel):
    roles: dict[str, str] = Field(max_length=300)


def document_text(source) -> str:
    path = Path(source.stored_file_path)
    if path.suffix.lower() == ".csv":
        return extract_csv_text(path, source.file_name)
    return extract_source_text(source)


def rule_kind(text: str) -> str:
    if AUTOMATIC.search(text) and not RULE_KINDS[0][1].search(text):
        return "Automatic"
    return next((name for name, pattern in RULE_KINDS if pattern.search(text)), "Condition")


def _item(section: str, number: int, ref: str, line: str, **fields) -> dict:
    item = PlanItemIn(title="x").model_dump()
    for key, value in fields.items():
        limit = {"module": 120, "title": 300, "detail": 4000, "who": 300, "where": 300, "expected": 2000,
                 "kind": 60, "how_to_test": 4000, "answer": 2000}.get(key)
        item[key] = value[:limit] if limit and isinstance(value, str) else value
    item["title"] = item["title"].strip() or "Untitled"
    return {"id": f"{PREFIX[section]}-{number:03d}", "section": section, **item, "source_ref": ref,
            "source_place": _place(ref) if ref else "", "source_line": line[:2000], "status": "open", "edited": False}


def _menu_of(labels: dict) -> str:
    return next((v for k, v in labels.items() if k in ("menu", "where", "menu path", "navigation")), "")


def build_plan(source, analysis=None) -> dict:
    text = document_text(source)
    rows = _paragraphs(text)
    headings = [line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("#")]
    path = Path(source.stored_file_path)
    # CSV and Word tables were not always read before, so read those afresh for the plan.
    if analysis is None or path.suffix.lower() == ".csv" or (path.suffix.lower() == ".docx" and "[Row " in text):
        analysis = build_source_analysis(source, text)
    by_ref: dict[str, str] = {}
    for line, ref in rows:
        by_ref.setdefault(ref, line)
    modules, numbers = build_modules(rows, headings)
    resolver = Resolver(modules, numbers)
    by_name = {m.name: m for m in modules}
    out: dict[str, list[dict]] = {s: [] for s in SECTIONS}

    def add(section: str, ref: str, line: str | None = None, **fields) -> None:
        if len(out[section]) < LIMITS[section]:
            out[section].append(_item(section, len(out[section]) + 1, ref, by_ref.get(ref, "") if line is None else line, **fields))

    def owner(ref: str, title: str = "") -> str:
        head = title.split(":", 1)[0].strip()
        if head in by_name and not by_name[head].is_index:
            return head
        name = _module_of(ref) if ref else "Document"
        module = by_name.get(name)
        if module and module.is_index:
            return resolver.canonical(_parse_row(by_ref.get(ref, ""))[0]) or name
        return name

    # Menu paths: from the module's own header row, or from an overview sheet.
    menus: dict[str, str] = {}
    for module in modules:
        for line, _ref in module.texts:
            main, labels = _parse_row(line)
            menu = _menu_of(labels)
            if not menu:
                continue
            target = resolver.canonical(main) if module.is_index else module.name
            if target and (target not in menus or not module.is_index and not main):
                menus[target] = menu

    structured = [m for m in modules if m.steps and not m.is_index] or [m for m in modules if m.steps]
    for module in structured:
        for step in module.steps:
            main, labels = _parse_row(step.text)
            name = (resolver.canonical(main) or step.name) if module.is_index else module.name
            where = _menu_of(labels) or menus.get(name, "")
            tests = [f"Do this step as {step.who or 'the person named'} and check it ends as '{step.done}'."]
            if re.search(r"approv|verif|submit|check|release|confirm|inspect|review", step.name, re.I):
                tests.append(f"Reject or fail it and check the record does not become '{step.done}'.")
            add("tests", step.ref, module=name, title=step.name, detail=step.detail, who=step.who, where=where,
                expected=step.done, kind="Workflow step", how_to_test="\n".join(tests))
    for module in modules:
        if module.is_index or module.steps:
            continue
        if module.purpose:
            add("tests", module.purpose_ref, module=module.name, title=module.name, detail=module.purpose,
                where=menus.get(module.name, ""), kind="Module", how_to_test=f"Go through {module.name} from start to end.")

    if not out["tests"]:
        _prose_tests(rows, add)

    # Business rules.
    seen_rules: list[set[str]] = []

    def add_rule(ref: str, title: str, detail: str, how: str, line: str | None = None) -> None:
        words = _tokens(detail)
        if any(words and len(words & other) / len(words | other) >= 0.6 for other in seen_rules):
            return
        seen_rules.append(words)
        _main, labels = _parse_row(by_ref.get(ref, ""))
        module = owner(ref, title)
        add("rules", ref, line, module=module, title=title, detail=detail, who=labels.get("who", ""),
            where=_menu_of(labels) or menus.get(module, ""), kind=rule_kind(detail), how_to_test=how)

    for rule in analysis.business_rules:
        if rule.status == "out_of_scope" or (rule.basis == "inferred" and not rule.impact):
            continue
        add_rule(rule.source_refs[0] if rule.source_refs else "", rule.title, rule.description, rule.impact or "")
    for line, ref in rows:
        module = by_name.get(_module_of(ref))
        if module and module.is_index and structured and not structured[0].is_index:
            continue
        main, labels = _parse_row(line)
        parts = [_body(main)] + [v for k, v in labels.items() if k not in ("who", "where", "done when", "menu", "used by")]
        for part in parts:
            for sentence in _sentences(part):
                if len(sentence.split()) < 4 or not (EXTRA_RULE.search(sentence) or STRONG_RULE.search(sentence)):
                    continue
                head = main.split(" — ", 1)[0].strip().casefold()
                if head in SECTION_LABELS and SECTION_LABELS[head] == "before":
                    continue
                body = _resolve_numbers(sentence, numbers) if not re.search(r"\(Modules?\s+\d", sentence) else sentence
                name = owner(ref)
                _reason, how = explain_rule(body, name, ref)
                add_rule(ref, _short(body, 120), body, how)

    # Dependencies.
    dep_modules: set[str] = set()
    for dep in analysis.dependencies:
        if dep.status == "out_of_scope":
            continue
        ref = dep.source_refs[0] if dep.source_refs else ""
        module = owner(ref, dep.title)
        needs, affects = [], []
        match = re.search(r": needs (.+?) first(?:;|$)", dep.title)
        if match:
            needs = [n.strip() for n in match.group(1).split(", ") if n.strip()]
        match = re.search(r"(?:: |; )feeds (.+)$", dep.title)
        if match:
            affects = [n.strip() for n in match.group(1).split(", ") if n.strip()]
        if not needs and not affects:
            match = re.search(r"depends on (.+)$", dep.title)
            needs = [match.group(1)] if match else []
        if dep.basis == "inferred":
            # Keyword guesses such as "email" only count when the sentence itself states a dependency.
            if not NEEDS.search(by_ref.get(ref, "")):
                continue
        needs = [next((n for n in resolver.names if n.startswith(need.rstrip("…"))), need) if need.endswith("…") else need
                 for need in needs]
        if len(needs) == 1 and needs[0] not in resolver.names:
            line = _body(_parse_row(by_ref.get(ref, ""))[0])
            if line and line.startswith(needs[0].rstrip("…")[:30]):
                needs = [_short(line, 120)]
        dep_modules.add(module)
        add("dependencies", ref, module=module, title=dep.title, detail=dep.description, needs=needs[:30],
            affects=affects[:30], kind="Dependency", how_to_test=dep.impact or "")
    for line, ref in rows:
        module = owner(ref)
        if module in dep_modules:
            continue
        main, labels = _parse_row(line)
        labelled = next((v for k, v in labels.items() if any(w in k for w in ("first", "prerequisite", "depends", "dependency"))), "")
        for sentence in ([labelled] if labelled else _sentences(_body(main))):
            if not (labelled or NEEDS.search(sentence)) or len(sentence.split()) < 3:
                continue
            if sentence.casefold().startswith(("none", "nothing", "n/a", "not required")):
                continue
            found = resolver.mentioned(sentence, module)
            hit = NEEDS.search(sentence)
            tail = sentence
            if hit:
                head, rest = sentence[:hit.start()].strip(" .,:"), sentence[hit.end():].strip(" .,:")
                tail = head if hit.group(0).casefold().startswith("must") and head else rest
            needs = found or [_short(tail or sentence, 80)]
            dep_modules.add(module)
            add("dependencies", ref, module=module, title=f"{module}: needs {', '.join(needs)} first", detail=sentence,
                needs=needs[:30], kind="Dependency",
                how_to_test=f"With {', '.join(needs)} in place, {module} works.\nWithout it, {module} is blocked or warns clearly.")
            break
    for line, ref in rows:
        module = owner(ref)
        main, _labels = _parse_row(line)
        for sentence in _sentences(_body(main)):
            if not (AUTOMATIC.search(sentence) and CHANGE_VERB.search(sentence)):
                continue
            affected = resolver.mentioned(sentence, module)
            existing = next((d for d in out["dependencies"] if d["module"] == module), None)
            if affected and existing is None:
                add("dependencies", ref, module=module, title=f"{module}: feeds {', '.join(affected)}", detail=sentence,
                    affects=affected[:30], kind="Dependency",
                    how_to_test=f"Finish a {module} record, then check the change shows once in {', '.join(affected)}.")

    for kind, items in (("Gap", analysis.gaps), ("Question", analysis.questions), ("Assumption", analysis.assumptions)):
        for item in items:
            if item.status == "out_of_scope" or item.title == "First-pass reading":
                continue
            ref = item.source_refs[0] if item.source_refs else ""
            add("questions", ref, None if ref in by_ref else (item.evidence or ""), module=owner(ref, item.title),
                title=item.title, detail=item.description, kind=kind, how_to_test=item.impact or "",
                answer=item.resolution_note or "")

    items = [item for section in SECTIONS for item in out[section]]
    if path.suffix.lower() in (".docx", ".csv"):
        noun = "table" if path.suffix.lower() == ".docx" else "file"
        for item in items:
            item["source_place"] = item["source_place"].replace(" sheet, row ", f" {noun}, row ")
    return {
        "source_id": source.id, "source_name": source.file_name, "source_hash": source.file_hash,
        "created_at": datetime.now(timezone.utc).isoformat(), "summary": analysis.summary[:3000],
        "items": items, "role_map": {}, "roles_confirmed": False,
    }


def _prose_tests(rows: list[tuple[str, str]], add) -> None:
    """Plain documents: each section is a feature, and each instruction in it is something to test."""
    sections: dict[str, list[tuple[str, str]]] = {}
    for line, ref in rows:
        sections.setdefault(_module_of(ref), []).append((line, ref))
    for name, lines in sections.items():
        found = 0
        for line, ref in lines:
            main, labels = _parse_row(line)
            body = _body(main or line)
            if len(body.split()) < 4:
                continue
            who = labels.get("who", "")
            if not who:
                actor = PROSE_ACTOR.match(body)
                if actor and actor.group(1).casefold() not in NOT_ACTOR:
                    who = actor.group(1)
            add("tests", ref, module=name, title=_short(body, 110), detail=body, who=who, where=_menu_of(labels),
                expected=labels.get("done when", ""), kind="Feature",
                how_to_test=f"Carry out this in {name} and check the result matches the document.")
            found += 1
            if found >= 40:
                break


def document_roles(plan: dict) -> list[dict]:
    counts: Counter = Counter()
    spelling: dict[str, str] = {}
    for item in plan["items"]:
        if item["section"] not in ("tests", "rules"):
            continue
        for role in _roles(item["who"]):
            role = role.strip(" .")
            if not role or len(role) > 60:
                continue
            key = role.casefold()
            spelling.setdefault(key, role)
            counts[key] += 1
    return [{"name": spelling[key], "count": count} for key, count in counts.most_common(150)]


def suggest_role(name: str, roles: list[str]) -> str:
    if name.casefold() in {"system", "automatic", "auto", "all users", "everyone", "anyone"}:
        return ""
    words = _tokens(name)
    best, score = "", 0.0
    for role in roles:
        initials = "".join(w[0] for w in re.findall(r"[A-Za-z]+", role)).casefold()
        if len(name) in (2, 3) and name.isupper() and name.casefold() == initials:
            return role
        if role.casefold() == name.casefold():
            return role
        other = _tokens(role)
        if not words or not other:
            continue
        shared = words & other
        value = len(shared) / min(len(words), len(other)) + 0.1 * len(shared) / len(words | other) if shared else 0
        if value > score:
            best, score = role, value
    return best if score >= 0.5 else ""


def _screen_words(screen: dict) -> set[str]:
    parts = [screen.get("title") or "", *(screen.get("menu") or []), screen.get("path", "").replace("/", " ").replace("-", " ")]
    return _tokens(" ".join(parts))


def match_screens(item: dict, screens: list[dict], limit: int = 3) -> list[dict]:
    """The site-map screens whose names best fit a plan item's menu path, module and title."""
    if not screens:
        return []
    where = [p for p in MENU_SPLIT.split(item.get("where") or "") if p.strip()]
    leaf = _tokens(" ".join(where[1:] or where)) - GENERIC
    module = _tokens(item.get("module") or "") - GENERIC
    title = _tokens(item.get("title") or "") - GENERIC
    scored = []
    for screen in screens:
        words = screen["_words"] if "_words" in screen else _screen_words(screen)
        own = _tokens(screen.get("title") or "") or words
        score = 3 * len(leaf & words) + 2 * len(module & words) + 1.5 * len(title & own)
        if score < 2:
            continue
        if screen.get("kind") == "detail":
            score -= 1
        scored.append((score, screen))
    scored.sort(key=lambda pair: -pair[0])
    return [{"path": s["path"], "title": s.get("title") or s["path"], "roles": s.get("roles", [])} for _score, s in scored[:limit]]


def view(plan: dict, roles: list[str], screens: list[dict]) -> dict:
    for screen in screens:
        screen["_words"] = _screen_words(screen)
    by_path = {s["path"]: s for s in screens}
    items = []
    for item in plan["items"]:
        matches = []
        if item["section"] in ("tests", "rules"):
            if item.get("screen"):
                s = by_path.get(item["screen"])
                matches = [{"path": item["screen"], "title": (s or {}).get("title") or item["screen"], "roles": (s or {}).get("roles", [])}]
            elif item.get("screen") is None:
                matches = match_screens(item, screens)
        items.append({**item, "matches": matches})
    mapped = plan.get("role_map") or {}
    doc_roles = [{**r, "role": mapped.get(r["name"], "") if r["name"] in mapped else suggest_role(r["name"], roles)}
                 for r in document_roles(plan)]
    for r in doc_roles:
        if r["role"] and r["role"] not in roles:
            r["role"] = ""
    counts = {s: Counter(i["status"] for i in plan["items"] if i["section"] == s) for s in SECTIONS}
    return {**{k: v for k, v in plan.items() if k != "items"}, "items": items, "document_roles": doc_roles,
            "counts": {s: {"total": sum(c.values()), "open": c["open"], "accepted": c["accepted"], "rejected": c["rejected"]}
                       for s, c in counts.items()},
            "has_site_map": bool(screens)}


def new_item(plan: dict, payload: NewItemIn) -> dict:
    section = payload.section
    numbers = [int(i["id"].split("-")[1]) for i in plan["items"] if i["section"] == section]
    fields = payload.model_dump(exclude={"section"})
    item = _item(section, max(numbers, default=0) + 1, "", "", **fields)
    item.update(source_place="Added by you", edited=True)
    plan["items"].append(item)
    return item
