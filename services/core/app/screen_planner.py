"""Turns what the explorer saw on a screen into a test plan.

For each screen it works out which module the screen belongs to, which other modules it needs (from the
document's dependency analysis and from the form's field labels), which modules a change here affects,
and which kinds of testing apply. Anything the explorer can check without saving data is marked as
checked automatically; the rest is listed for Live QA with QA-TEST records.
"""
from __future__ import annotations

import re

# Words that point at a module. The first match in this order wins, so more specific entries come first.
ENTITY_HINTS: list[tuple[str, str]] = [
    (r"dealer credit|credit limit", "Dealer Credit"),
    (r"sales return|\breturns?\b", "Sales Returns"),
    (r"sales target|\btargets?\b", "Sales Targets"),
    (r"incentive", "Employee Incentives"),
    (r"da ?/? ?ta|expense|mileage", "DA TA Expenses"),
    (r"\bbeats?\b|\btours?\b|\broutes?\b", "Beats and Tours"),
    (r"field force|\bvisits?\b|check-?in", "Field Force and Visits"),
    (r"payroll|salary|attendance|\bleaves?\b", "HR and Payroll"),
    (r"vehicle|\bassets?\b", "Assets and Vehicles"),
    (r"licen[cs]e|compliance", "Compliance Licences"),
    (r"ticket|complaint", "Tickets and Complaints"),
    (r"sample|marketing", "Samples Marketing"),
    (r"scheme", "Schemes"),
    (r"procure|purchase|vendor|supplier", "Procurement"),
    (r"production|quality|\bqc\b", "Production and Quality"),
    (r"warehouse|godown|\bstock|inventory|\bbatch", "Inventory and Stock"),
    (r"collection|payment|receipt", "Collections"),
    (r"\borders?\b|dispatch|invoice", "Orders and Dispatch"),
    (r"customer|farmer", "Customers"),
    (r"dealer|distributor|retailer", "Dealers"),
    (r"product|\bsku|pric(e|ing)|\buom\b|\bunits?\b|categor|brand|\bhsn\b|\bgst\b|\btax", "Products and Pricing"),
    (r"workflow|approval|number(ing)? series|\bprefix", "Workflow and Numbers"),
    (r"\busers?\b|\broles?\b|permission", "Users and Roles"),
    (r"organi[sz]ation|branch|department|designation|employee|territor|reporting manager|\bteams?\b|go-?live", "Organisation"),
    (r"countr|\bstates?\b|district|taluka|tehsil|village|\bcity|pin ?code|\bregions?\b|\bzones?\b|\bgeo|location", "Geo Locations"),
    (r"dashboard", "Dashboard"),
]

LINK_TITLE = re.compile(r"^(?P<module>[^:]+):\s*(?:needs (?P<needs>.+?) first)?(?:;?\s*feeds (?P<feeds>.+))?$")


def parse_module_links(titles: list[str]) -> dict[str, dict[str, list[str]]]:
    """Read dependency titles such as "Dealers: needs Organisation, Products and Pricing first; feeds Schemes"."""
    links: dict[str, dict[str, list[str]]] = {}
    for title in titles:
        match = LINK_TITLE.match(title.strip())
        if not match or not (match.group("needs") or match.group("feeds")):
            continue
        split = lambda text: [part.strip() for part in (text or "").split(",") if part.strip() and "…" not in part]
        entry = links.setdefault(match.group("module").strip(), {"needs": [], "feeds": []})
        entry["needs"] += [m for m in split(match.group("needs")) if m not in entry["needs"]]
        entry["feeds"] += [m for m in split(match.group("feeds")) if m not in entry["feeds"]]
    return links


def module_for(text: str, links: dict) -> str | None:
    lowered = (text or "").lower()
    for name in sorted(links, key=len, reverse=True):
        if name.lower() in lowered:
            return name
    for pattern, module in ENTITY_HINTS:
        if re.search(pattern, lowered):
            return module
    return None


def affected_modules(module: str | None, links: dict) -> list[str]:
    if not module:
        return []
    affected = list(links.get(module, {}).get("feeds", []))
    for other, entry in links.items():
        if module in entry.get("needs", []) and other not in affected and other != module:
            affected.append(other)
    return affected


def _screen_module(screen: dict, links: dict) -> str | None:
    """Most specific clue first: parent folders such as /organisation/masters/zones often name a different module.
    The discovery trail is only used when it names a menu, because "Screen /organisation → link Files" says nothing about Files."""
    segments = [part for part in re.split(r"[/?#]+", (screen.get("path") or "").split("?")[0]) if part and not part.isdigit()]
    via = screen.get("via") or ""
    clues = [segments[-1] if segments else "", screen.get("heading") or "", " ".join(reversed(segments)), via if via.startswith("Menu") else ""]
    for clue in clues:
        found = module_for(re.sub(r"[_-]+", " ", clue), links)
        if found:
            return found
    return None


def plan_for_screen(screen: dict, links: dict, checks: set[str]) -> dict:
    profile = screen.get("profile") or {}
    form = screen.get("form") or {}
    fields = form.get("fields") or []
    module = _screen_module(screen, links)
    needs = list(links.get(module, {}).get("needs", [])) if module else []
    field_links: list[dict] = []
    for item in fields:
        linked = module_for(item.get("label", ""), {})
        if linked and linked != module:
            options = item.get("options")
            field_links.append({"field": item.get("label", ""), "module": linked, "choices": None if options is None else len(options)})
            if linked not in needs:
                needs.append(linked)
    affected = affected_modules(module, links)

    auto, live = "Checked automatically", "Needs Live QA (saves a QA-TEST record)"
    plan: list[dict] = [{"type": "Functional", "why": "Every screen must open without errors", "status": auto}]
    if profile.get("has_search"):
        plan.append({"type": "Search", "why": "The screen has a search box", "status": auto})
    if profile.get("filters"):
        plan.append({"type": "Filter", "why": f"{profile['filters']} filter or drop-down control(s)", "status": "Needs Live QA (compare filtered rows)"})
    if profile.get("has_pagination"):
        plan.append({"type": "Pagination", "why": "The list is split into pages", "status": "Needs Live QA (next/previous page, page size)"})
    if fields:
        required = [f["label"] for f in fields if f.get("required")]
        plan.append({"type": "Data validation", "why": f"Form with {len(fields)} field(s)" + (f"; required: {', '.join(required[:6])}" if required else ""), "status": auto if "validation" in checks else live})
        plan.append({"type": "Negative / boundary", "why": "Wrong formats, long text and script text in fields", "status": auto if "validation" in checks else live})
    if profile.get("has_new"):
        plan.append({"type": "Create / edit (CRUD)", "why": "The screen has a New/Add button", "status": live})
        plan.append({"type": "Duplicate check", "why": "Saving the same name or code twice should be refused", "status": live})
    if profile.get("has_status_toggle"):
        plan.append({"type": "State transition", "why": "Records can be activated/deactivated", "status": live})
    if profile.get("has_import"):
        plan.append({"type": "File import", "why": "The screen has an import/upload button", "status": "Needs Live QA (valid, wrong-format and empty files)"})
    if profile.get("has_export"):
        plan.append({"type": "Export", "why": "The screen has an export/download button", "status": "Needs Live QA (the explorer never downloads)"})
    if needs or field_links:
        plan.append({"type": "Integration / dependency", "why": "Needs " + ", ".join(needs), "status": "Partly automatic (empty drop-downs are flagged); Live QA confirms the linked records"})
    if affected:
        plan.append({"type": "Cross-module impact", "why": "A change here affects " + ", ".join(affected), "status": "Needs Live QA (create a QA-TEST record, then check it in each affected module)"})
    for name, label, why in [
        ("security", "Security", "Secrets in the address, signed-out access" + (", script text in fields" if fields else "")),
        ("performance", "Performance", "Time until the screen is ready and slow data requests"),
        ("accessibility", "Accessibility", "WCAG 2 A/AA rules (labels, contrast, names)"),
        ("responsive", "Responsive", "Phone-width layout without sideways scrolling"),
        ("usability", "Usability", "Titles, label spelling, menu name matches the heading"),
    ]:
        if name in checks:
            plan.append({"type": label, "why": why, "status": auto})
    return {"module": module, "needs": needs, "field_links": field_links, "affected": affected, "test_types": plan}


def default_test_type(row: dict) -> str:
    if row.get("test_type"):
        return str(row["test_type"])
    text = f"{row.get('action', '')} {row.get('title', '')}".lower()
    if "label" in text and ("typo" in text or "spell" in text):
        return "Usability"
    if "empty form" in text or "save the empty" in text:
        return "Data validation"
    if "search" in text:
        return "Search"
    if "server" in text or "data request" in text:
        return "Integration"
    return "Functional"
