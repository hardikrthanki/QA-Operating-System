"""Drafts UAT checks from the site map, the test plan and the confirmed access rules.

Nothing here runs or approves a check. Each draft uses only screens, buttons and fields the site map recorded. Expected
results come from three places: what a form declares (required, limits, field type), what the document says, and access
rules a person confirmed. Where none of these gives an answer, the draft carries a question, which blocks approval.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date

from . import uat_testing as ut
from .analysis_insights import _roles, _tokens
from .project_profile import MissingValue, ProfileError, evaluate_formula, formula_names
from .uat_plan import GENERIC

KINDS = ("screens", "flows", "logic", "access")
KIND_LABELS = {"screens": "Screen checks", "flows": "End-to-end flows", "logic": "Business logic", "access": "Role access"}
MAX_SKIPPED = 400

NEXT = re.compile(r"^(next|continue|next step|proceed)\s*[›>→]?$", re.I)
SAVE_ORDER = [re.compile(rx, re.I) for rx in (
    r"^(save|submit)( (and|&) (close|finish))?$", r"^(save|submit)\b", r"^(create|add|register|place|raise|book|generate|issue|record)\b",
    r"^(confirm|finish|done|send|update|ok)\b")]
NOT_SAVE = re.compile(r"\b(cancel|close|draft|another|new|more|row|line|item|template|filter)\b", re.I)
EDIT_FORM = re.compile(r"^\+?\s*(edit|update|change|modify)\b", re.I)
NAME_LABEL = re.compile(r"\b(name|title|subject|reference|ref)\b", re.I)
FREE_LABEL = re.compile(r"\b(description|remarks?|notes?|comments?|purpose|reason|address|details?)\b", re.I)
CODE_LABEL = re.compile(r"\b(code|sku|id|no|number)\b\.?$", re.I)
START_LABEL = re.compile(r"\b(start|from|begin|effective from|valid from)\b", re.I)
END_LABEL = re.compile(r"\b(end|to|until|expiry|expires?|valid (?:to|till)|due)\b", re.I)
SEARCH_LABEL = re.compile(r"\b(search|find)\b", re.I)
GREETING = re.compile(r"^(good (morning|afternoon|evening)|welcome|hello|hi)\b", re.I)
CREATE_VERB = re.compile(r"\b(create|add|raise|register|enter|record|make|place|book|prepare|log|new)\b", re.I)
VIEW_VERB = re.compile(r"^(open|view|check|see|review|search|find|go|track|monitor|look|read)\b", re.I)
REJECT = re.compile(r"^(reject|decline|send back|return|disapprove|refuse)\b", re.I)
ACCESS_ACTION = re.compile(r"^\+?\s*(new|add|create|edit|approve|reject|delete|export|import|submit|verify|release|cancel|assign|publish|pay|"
                           r"refund|download|upload|send|register|raise|close|dispatch|receive|invite)\b", re.I)
EXPORT = re.compile(r"^(export|download)\b", re.I)
IMPORT = re.compile(r"^(import|upload|bulk upload)\b", re.I)
ONLY = re.compile(r"\bonly (?:the |an? )?(.+?) (?:can|may|(?:is|are) allowed to|should) (\w+)", re.I)
UPPER = re.compile(r"\b(at most|maximum|up to|no more than|not more than|(?:cannot|can not|must not|may not) exceed|within|or less|or fewer)\b", re.I)
LOWER = re.compile(r"\b(at least|minimum|no less than|not less than|or more)\b", re.I)
PER = re.compile(r"\bper\b|\beach (?:day|week|month|year)\b|\bdaily\b|\bmonthly\b", re.I)

# (label pattern, valid value, wrong value, what the format is)
FORMATS = (
    ("email", re.compile(r"\be-?mail\b", re.I), "qa.{{run}}@example.com", "not-an-email", "an email address"),
    ("url", re.compile(r"\b(website|web site|url)\b", re.I), "https://example.com", "not a website", "a website address"),
    ("tel", re.compile(r"\b(mobile|phone|whatsapp|contact (?:no|number))\b", re.I), "9{{run_digits}}", "12345", "a 10-digit phone number"),
    ("gstin", re.compile(r"\bgst(?:in| ?no| ?number)\b|^gst$", re.I), "27AAPFU0939F1ZV", "ABC123", "a 15-character GSTIN"),
    ("pan", re.compile(r"\bpan\b", re.I), "AAPFU0939F", "12345", "a 10-character PAN"),
    ("ifsc", re.compile(r"\bifsc\b", re.I), "SBIN0001234", "12", "an 11-character IFSC code"),
    ("pin", re.compile(r"\b(pin ?code|postal code|zip(?: code)?|pin)\b", re.I), "422001", "12", "a 6-digit PIN code"),
)
TEXT_TYPES = {"text", "email", "tel", "url", "long text"}


def slug(text: str, size: int = 24) -> str:
    out = re.sub(r"[^a-z0-9]+", "_", text.casefold()).strip("_")[:size].strip("_")
    return out if out and out[0].isalpha() else f"x_{out}".rstrip("_")


def short_hash(text: str, size: int = 6) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:size]


def usable(label: str) -> bool:
    """Whether a control's name can be written in a step line."""
    label = (label or "").strip()
    return bool(label) and label != "(no label)" and len(label) <= 110 and not re.search(r"[=:\n\"]|^#\d|^exactly\b|\$\{|\{\{", label)


def _alike(a: str, b: str) -> bool:
    return a == b or (len(a) > 4 and len(b) > 4 and a[:-1][:7] == b[:-1][:7])


def names_match(wanted: set[str], have: set[str]) -> bool:
    return bool(wanted) and all(any(_alike(w, h) for h in have) for w in wanted)


def first_word(label: str) -> str:
    return next((token for word in label.split() for token in _tokens(word)), "")


def merge_screens(states: dict[str, dict]) -> dict[str, dict]:
    """One entry per screen, with each role's own view of it."""
    out: dict[str, dict] = {}
    for role, state in states.items():
        for s in state.get("screens") or []:
            if s.get("duplicate"):
                continue
            entry = out.setdefault(s["key"], {"key": s["key"], "path": s.get("landed") or s["path"], "title": s.get("title") or s["path"],
                                              "menu": s.get("menu") or [], "kind": s.get("kind") or "page", "via": s.get("via") or "", "paths": set(), "roles": {}})
            entry["paths"] |= {s["path"], s.get("landed") or s["path"]}
            if not entry["menu"] and s.get("menu"):
                entry["menu"] = s["menu"]
            entry["roles"][role] = s
    shared: dict[str, int] = {}
    for entry in out.values():
        shared[entry["title"]] = shared.get(entry["title"], 0) + 1
    for entry in out.values():
        plain = re.sub(r"\s*\d+\s*", " ", entry["title"]).strip()
        entry["module"] = (entry["menu"][0] if entry["menu"] else "Home" if entry["path"] == "/" else plain or "Other screens")[:120]
        first = next(iter(entry["roles"].values()))
        heading = first.get("heading", entry["title"] if shared[entry["title"]] < 3 else "")
        entry["heading"] = heading if entry["kind"] != "detail" and heading and heading != entry["path"] and not re.search(r"\d| beside |\"", heading) \
            and len(heading) <= 80 and not GREETING.match(heading) else ""
    by_path = {path: entry for entry in out.values() for path in entry["paths"]}
    for entry in out.values():
        parent = by_path.get(parent_path(entry)) if entry["kind"] == "detail" else None
        if parent and parent is not entry and parent["kind"] != "detail":
            # The page is titled after one sample record, so name it after its list instead.
            entry["title"], entry["module"] = f"{parent['title']} record page", parent["module"]
    return out


def parent_path(screen: dict) -> str:
    """The list or screen a record page was opened from."""
    return re.sub(r"^(?:list|link) on ", "", screen["via"])


def is_open(screen: dict | None) -> bool:
    return bool(screen) and not screen.get("error") and not screen.get("denied")


class Form:
    """A create form whose fields and Save button are known well enough to fill it."""

    def __init__(self, screen: dict, role: str, data: dict):
        self.screen, self.role, self.data = screen, role, data
        self.opener = data["opener"]
        self.key = f"{screen['key']}#{self.opener}"
        self.label = data.get("title") if usable(data.get("title") or "") and len(data.get("title") or "") < 60 else self.opener
        self.label = re.sub(r"^\+\s*", "", self.label)
        self.var = f"made_{slug(screen['title'], 20)}_{short_hash(self.key, 4)}"
        self.fields = [f for f in data.get("fields") or [] if not f.get("disabled") and not f.get("read_only") and f.get("type") != "search"]
        self.shown_only = [f for f in data.get("fields") or [] if f.get("disabled") or f.get("read_only")]
        buttons = [b for b in data.get("buttons") or [] if usable(b)]
        self.next = next((b for b in buttons if NEXT.match(b)), None)
        self.save = next((b for rx in SAVE_ORDER for b in buttons if rx.match(b) and not NOT_SAVE.search(b)), None)
        self.marker: int | None = None
        self.problem = self._check()

    def _check(self) -> str | None:
        if self.data.get("kind") == "immediate":
            return "This button saves straight away, so there is no form to fill"
        if self.screen["kind"] == "detail":
            return "This form belongs to an existing record, so PIOS leaves it to you"
        if not usable(self.opener):
            return "The name of the button that opens this form cannot be written as a step"
        if self.data.get("kind") == "steps" and self.data.get("note"):
            return f"The site map saw only part of this form. {self.data['note']}"
        if not self.fields:
            return "The site map found no fields in this form"
        if not self.save:
            return "The site map found no Save button in this form"
        ranked = sorted((i for i, f in enumerate(self.fields) if self._can_mark(f)), key=lambda i: (
            0 if NAME_LABEL.search(self.fields[i]["label"]) else 1 if self.fields[i]["type"] == "text" and not FREE_LABEL.search(self.fields[i]["label"]) else 2,
            not self.fields[i].get("required"), i))
        if not ranked:
            return "This form has no text field that can hold the QA-TEST name, so PIOS cannot save safely"
        self.marker = ranked[0]
        for f in self.fields:
            if f.get("required") and value_for(f) is None:
                return f"The required field \"{f['label']}\" ({f['type']}) needs a value PIOS cannot choose"
        return None

    def _can_mark(self, f: dict) -> bool:
        if f["type"] not in ("text", "long text") or not usable(f["label"]) or format_of(f) or CODE_LABEL.search(f["label"]) \
                or re.search(r"\bdate\b", f["label"], re.I):
            return False
        size = f.get("max_length")
        return (size is None or size >= 14) and fits(f, "QA-TEST-ab12c")

    @property
    def name_like(self) -> bool:
        return self.marker is not None and not FREE_LABEL.search(self.fields[self.marker]["label"])

    def name(self, tail: str = "", extra: int = 0) -> str:
        size = self.fields[self.marker].get("max_length")
        return ("{{record_name}}-{{run}}" if size is None or size >= 30 + extra else "QA-TEST-{{run}}") + tail

    def required(self) -> list[int]:
        return [i for i, f in enumerate(self.fields) if f.get("required")]


def fits(f: dict, value: str) -> bool:
    if not f.get("pattern"):
        return True
    try:
        return re.fullmatch(f["pattern"], value) is not None
    except re.error:
        return True


def format_of(f: dict) -> tuple | None:
    if f["type"] not in ("text", "email", "tel", "url", "number"):
        return None
    return next((x for x in FORMATS if x[0] == f["type"] or x[1].search(f["label"])), None)


def _number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _plain_number(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:.4f}".rstrip("0")


def number_for(f: dict, wanted: float = 1) -> float:
    low, high = _number(f.get("min")), _number(f.get("max"))
    if low is not None:
        wanted = max(low, wanted)
    return min(high, wanted) if high is not None else wanted


def value_for(f: dict) -> str | None:
    """An ordinary value for a field, or None when PIOS cannot choose one."""
    kind, label = f["type"], f["label"]
    if not usable(label):
        return None
    if kind == "number":
        return _plain_number(number_for(f))
    if kind in ("dropdown", "choice"):
        options = [o for o in f.get("options") or [] if o and "\n" not in o and " searching " not in o]
        real = [o for o in options if not re.match(r"^(all|any|none|other|n/?a)$", o, re.I)] or options
        return real[0] if real else "first option" if kind == "dropdown" else None
    if kind in ("checkbox", "switch"):
        return "on"
    if kind == "date":
        today = date.today().isoformat()
        if f.get("max") and f["max"] <= today:
            return f["max"]
        return f["min"] if f.get("min") and f["min"] > today else "{{today}}"
    if kind == "datetime-local":
        return "{{today}}T10:00"
    if kind in ("time", "month"):
        return "10:00" if kind == "time" else date.today().strftime("%Y-%m")
    if kind not in TEXT_TYPES:
        return None
    known = format_of(f)
    size = f.get("max_length") or 300
    if known:
        return known[2]
    if re.search(r"\b(date|dob)\b", label, re.I) and kind == "text":
        return None
    value = "QT{{run}}" if CODE_LABEL.search(label) else "QA-TEST note" if kind == "long text" else "QA-TEST text"
    sample = value.replace("{{run}}", "ab12")
    if len(sample) > size:
        value = sample = "QA"[:size]
    if len(sample) < (f.get("min_length") or 0):
        value = sample = (sample + " test" * 60)[:max(f["min_length"], len(sample))]
    if not fits(f, sample):
        value = next((v for v in ("ABCD", "QATEST", "1234", "123456", "1234567890", "AB1234", "A", "1") if fits(f, v) and len(v) <= size), None)
    return value


class Builder:
    def __init__(self, states: dict[str, dict], plan: dict | None, *, profile=None, rules: dict | None = None, uploads: list[str] = (),
                 seen: dict[str, list[str]] | None = None, texts: dict[str, str] | None = None, coverage: list[dict] = (),
                 depth: str = "essential", covered: set[str] = frozenset()):
        self.states, self.plan, self.profile = states, plan, profile
        self.rules, self.uploads, self.seen, self.texts = rules or {}, list(uploads), seen or {}, texts or {}
        self.coverage = list(coverage)
        self.full = depth == "full"
        self.covered = covered
        self.screens = merge_screens(states)
        self.by_path = {p: s for s in self.screens.values() for p in s["paths"]}
        self.opened: set[str] = set()
        self.out: list[dict] = []
        self.keys: set[str] = set()
        self.skipped: list[dict] = []
        self.kind = "screens"
        self._forms: list[Form] | None = None

    # ---------- shared ----------
    def add(self, key: str, *, title: str, module: str, role: str, type: str, expected: str, steps: list[str], needs: str = "",
            covers=(), access: str = "", review: bool = False) -> bool:
        if key in self.keys:
            return False
        raw = {"title": title[:300], "module": (module or "General")[:120], "role": role, "type": type, "expected": expected[:2000],
               "steps": "\n".join(steps), "source_key": key[:200], "covers": list(dict.fromkeys(c[:600] for c in covers))[:120],
               "access": access, "review": review}
        try:
            definition = ut.definition(ut.validate(ut.CheckIn, raw))
            ut.live_plan(definition, "QA-TEST-20000101-000000", "aaaa")
        except ut.UatTestError as exc:
            self.skip(module, title, f"PIOS could not write this as steps: {exc}")
            return False
        self.keys.add(key)
        self.out.append({"kind": self.kind, "needs": needs, "raw": raw, "writes": definition["writes_data"], "asks": bool(definition["questions"])})
        return True

    def skip(self, module: str, what: str, why: str) -> None:
        entry = {"kind": self.kind, "module": module, "what": what[:300], "why": why[:400]}
        if len(self.skipped) < MAX_SKIPPED and entry not in self.skipped:
            self.skipped.append(entry)

    def forms(self) -> list[Form]:
        """Every create form, seen by the first role that has it."""
        if self._forms is None:
            self._forms, seen = [], set()
            for screen in self.screens.values():
                for role, own in screen["roles"].items():
                    if not is_open(own):
                        continue
                    for data in own.get("forms") or []:
                        same = data.get("path") or f"{screen['key']}#{data['opener']}"
                        if same in seen or EDIT_FORM.match(data["opener"]):
                            continue
                        seen.add(same)
                        self._forms.append(Form(screen, role, data))
        return self._forms

    def role_form(self, form: Form, role: str) -> Form | None:
        """The same form as another role sees it."""
        own = form.screen["roles"].get(role)
        data = next((d for d in (own or {}).get("forms") or [] if d["opener"] == form.opener), None)
        found = Form(form.screen, role, data) if data else None
        return found if found and not found.problem else None

    @staticmethod
    def step(verb: str, name: str) -> str:
        return f"{verb} as {name[:110].strip()}"

    def attempt(self, form: Form, name: str, finish: list[str], *, marker: str, values: dict[int, str | None] | None = None,
                every: bool = False, nothing: bool = False, writes: str = "") -> list[str]:
        """Opens the form, fills it and runs the finishing lines. A None value leaves that field empty."""
        values = values or {}
        first = [self.step(f"Open {form.screen['path']}", name)]
        if form.data.get("tab") and usable(form.data["tab"]):
            first.append(f"Click exactly {form.data['tab']}")
        first.append(f"Click exactly {form.opener}")
        groups: list[list[str]] = []
        labels = [set(s["fields"]) for s in form.data.get("steps") or []] if form.data.get("kind") == "steps" else []
        for part in labels or [None]:
            lines = []
            for i, f in enumerate(form.fields):
                if nothing or (part is not None and f["label"] not in part):
                    continue
                if i in values:
                    value = values[i]
                elif i == form.marker:
                    value = marker
                elif f.get("required") or every or not form.required():
                    value = value_for(f)
                else:
                    value = None
                if value is not None:
                    lines += self.fill(form, i, value)
            groups.append(lines)
        body: list[str] = []
        for at, lines in enumerate(groups):
            body += lines
            if at < len(groups) - 1 and form.next:
                body.append(f"Click exactly {form.next}")
        # A step holds up to 25 actions, so a long form carries on in a second step.
        out, room, part_no = first, 18, 2
        while len(body) > room:
            out += body[:room]
            body, room = body[room:], 20
            out.append(self.step("Continue", f"{name} (part {part_no})"))
            part_no += 1
        return out + body + [f"Writes: {writes or 'creates a QA-TEST record'} in {form.screen['title'][:80]}", *finish]

    def fill(self, form: Form, index: int, value: str) -> list[str]:
        f = form.fields[index]
        label = f["label"]
        if f["type"] == "dropdown":
            return [f"Pick {label} = {value}"]
        if f["type"] == "choice":
            return [f"Click exactly {value}"] if usable(value) else []
        if f["type"] in ("checkbox", "switch"):
            return [f"Click {label}"]
        earlier = sum(1 for other in form.data["fields"][:form.data["fields"].index(f)]
                      if re.match(re.escape(label) + (r"\b" if label[-1].isalnum() else ""), other["label"], re.I))
        nth = f"#{earlier + 1} " if earlier else ""
        return [f"Fill {nth}{label} = {value}"] if value else [f"Clear {nth}{label}"]

    def find(self, screen: dict, role: str, text: str, name: str) -> list[str]:
        """Opens a list and searches for a record when the list has a search box."""
        own = screen["roles"].get(role) or next(iter(screen["roles"].values()))
        lines = [self.step(f"Open {screen['path']}", name)]
        box = next((f for f in own.get("fields") or [] if (f["type"] == "search" or SEARCH_LABEL.search(f["label"])) and usable(f["label"])
                    and f["type"] != "dropdown"), None)
        if box:
            lines += [f"Fill {box['label']} = {text}", "Key Enter", "Wait 1000"]
        return lines

    def can_find(self, form: Form) -> bool:
        own = form.screen["roles"].get(form.role) or {}
        searchable = own.get("search") or any(f["type"] == "search" for f in own.get("fields") or [])
        return bool(form.name_like and own.get("lists") and (searchable or not own.get("pagination")))

    def detail_of(self, screen: dict) -> dict | None:
        return next((s for s in self.screens.values() if s["kind"] == "detail" and parent_path(s) in screen["paths"]), None)

    def opens_rows(self, screen: dict) -> bool:
        return bool(self.detail_of(screen)) or any(own.get("row_detail") for own in screen["roles"].values())

    def create(self, form: Form, *, every: bool = False, tail: str = "", around: str = "", marker_room: int = 0) -> list[str]:
        """Saves one record and finds it again."""
        lines = [f"Input {form.var} = {form.name(tail, marker_room)}"]
        lines += self.attempt(form, f"Fill {form.label}", [f"Click exactly {form.save}", "Must be saved"],
                              marker=f"{around}${{{form.var}}}{around}", every=every)
        if self.can_find(form):
            lines += [*self.find(form.screen, form.role, "${" + form.var + "}", "Find the new record"), "Must show ${" + form.var + "}"]
        return lines

    def create_check(self, form: Form) -> None:
        """The check that saves a complete entry. Checks that reuse its record depend on it."""
        self.form_check(form, "create", "a complete entry saves", "Valid entry",
                        "The record is saved" + (" and appears in the list." if self.can_find(form) else "."), self.create(form))

    # ---------- 1. screens ----------
    def navigation(self, wanted: set[str] | None = None) -> None:
        """Every screen and tab each role can reach opens without an error."""
        for role in self.states:
            modules: dict[str, list[dict]] = {}
            for screen in self.screens.values():
                own = screen["roles"].get(role)
                if not own or own.get("denied") or f"nav:{role}|{screen['key']}" in self.covered | self.opened:
                    continue
                if self.rules.get(f"screen:{screen['key']}", {}).get(role) == "denied":
                    continue
                if screen["kind"] == "detail" and not self.full:
                    continue
                if wanted is None or f"{role}|{screen['key']}" in wanted:
                    modules.setdefault(screen["module"], []).append(screen)
            for module, screens in modules.items():
                blocks = []
                for screen in screens:
                    own = screen["roles"][role]
                    heading = screen["heading"] if screen["kind"] != "detail" and not own.get("error") else ""
                    lines = [self.step(f"Open {screen['path']}", f"{screen['title']} ({screen['path']})"),
                             f"Must show {heading}" if heading else "Forbid Page not found"]
                    for tab in (own.get("tabs") or [])[:10]:
                        if tab.get("selected") or not usable(tab["name"]):
                            continue
                        lines += [self.step("Continue", f"{screen['title']} ({screen['path']}), {tab['name']} tab"), f"Click exactly {tab['name']}",
                                  "Forbid Page not found"]
                    blocks.append((screen, lines))
                for n, part in enumerate(self.chunks(blocks, 10), 1):
                    keys = [s["key"] for s, _ in part]
                    self.opened |= {f"nav:{role}|{k}" for k in keys}
                    self.add(f"nav:{role}:{short_hash('|'.join(keys), 10)}", title=f"{module}: every screen opens for {role}" + (f" ({n})" if n > 1 else ""),
                             module=module, role=role, type="Workflow", expected="Each screen and tab opens, shows its heading and has no server error.",
                             steps=[line for _, lines in part for line in lines],
                             covers=[c for k in keys for c in (f"screen:{k}", f"nav:{role}|{k}")])

    @staticmethod
    def chunks(blocks: list[tuple[dict, list[str]]], room: int) -> list[list[tuple[dict, list[str]]]]:
        out, size = [], 99
        for block in blocks:
            steps = sum(1 for line in block[1] if line.startswith(("Open ", "Continue ")))
            if size + steps > room:
                out.append([])
                size = 0
            out[-1].append(block)
            size += steps
        return out

    def form_checks(self) -> None:
        ready = []
        for form in self.forms():
            if form.problem:
                self.skip(form.screen["module"], f"{form.screen['title']}: {form.opener}", form.problem)
            else:
                ready.append(form)
        for form in ready:
            self.create_check(form)
        for form in ready:
            self.invalid_checks(form)
        if self.full:
            for form in ready:
                self.unusual_checks(form)

    def form_check(self, form: Form, what: str, title: str, kind: str, expected: str, steps: list[str], needs: str = "", covers=()) -> None:
        self.add(f"{what}:{form.key}", title=f"{form.screen['title']}, {form.label}: {title}", module=form.screen["module"], role=form.role, type=kind,
                 expected=expected, steps=steps, needs=needs, covers=[f"screen:{form.screen['key']}", f"form:{form.key}", *covers])

    def cases(self, form: Form, what: str, title: str, kind: str, expected: str, cases: list[tuple[str, dict]]) -> None:
        """Several wrong entries in one check, each with its own freshly opened form."""
        for n in range(0, len(cases), 5):
            steps = []
            for at, (name, values) in enumerate(cases[n:n + 5]):
                steps += self.attempt(form, name, [f"Must refuse {form.save}"], marker=form.name("bcdef"[at]), values=values,
                                      writes="tries to save an entry that should be refused")
            part = n // 5 + 1
            self.form_check(form, what if part == 1 else f"{what}{part}", title + (f" ({part})" if part > 1 else ""), kind, expected, steps)

    def invalid_checks(self, form: Form) -> None:
        self.form_check(form, "empty", "an empty form is refused", "Invalid entry",
                        "Nothing is saved and the screen says what is missing.",
                        self.attempt(form, "Save the empty form", [f"Must refuse {form.save}"], marker="", nothing=True,
                                     writes="tries to save an empty form"))
        fields = list(enumerate(form.fields))
        wrong = []
        for i, f in fields:
            known = format_of(f)
            if known and usable(f["label"]) and i != form.marker and not (f["type"] == "number" and not known[3].isdigit()):
                wrong.append((f"Wrong {f['label']}", {i: known[3]}, known[4]))
        self.cases(form, "format", "wrong formats are refused", "Invalid entry",
                   "Nothing is saved and the screen explains the problem. Expected formats: "
                   + "; ".join(f"{name.removeprefix('Wrong ')} is {what}" for name, _, what in wrong) + ".", [(name, values) for name, values, _ in wrong])

        limits, open_limits = [], []
        for i, f in fields:
            if f["type"] != "number" or not usable(f["label"]) or format_of(f):
                continue
            low, high = _number(f.get("min")), _number(f.get("max"))
            if low is not None:
                limits.append((f"{f['label']} below {_plain_number(low)}", {i: _plain_number(low - 1)}))
            else:
                open_limits.append((f"{f['label']} negative", {i: "-1"}))
            if high is not None:
                limits.append((f"{f['label']} above {_plain_number(high)}", {i: _plain_number(high + 1)}))
            elif self.full:
                open_limits.append((f"{f['label']} very large", {i: "999999999999"}))
        dates = [(i, f) for i, f in fields if f["type"] in ("date", "datetime-local") and usable(f["label"])]
        start = next((i for i, f in dates if START_LABEL.search(f["label"])), None)
        end = next((i for i, f in dates if i != start and END_LABEL.search(f["label"])), None)
        if start is not None and end is not None:
            clock = "T10:00" if form.fields[start]["type"] == "datetime-local" else ""
            open_limits.append((f"{form.fields[end]['label']} before {form.fields[start]['label']}",
                                {start: "{{today+10}}" + clock, end: "{{today+5}}" + clock}))
        if self.full:
            for i, f in fields:
                if f["type"] in ("text", "long text") and not f.get("max_length") and usable(f["label"]) and not format_of(f):
                    text = (form.name() if i == form.marker else "QA-TEST") + " " + "long text " * 25
                    open_limits.append((f"{f['label']} far too long", {i: text[:280].strip()}))
        self.cases(form, "limit", "values outside the form's limits are refused", "Limit check",
                   "Nothing is saved and the screen explains the limit. The limits come from the form itself.", limits)
        self.cases(form, "range", "unlikely values are refused", "Limit check",
                   "These values are normally refused. The form does not state a limit, so if your business allows one of them, mark the check as passed.",
                   open_limits)
        if self.full:
            needed = [(f"Without {form.fields[i]['label']}", {i: None}) for i in form.required()
                      if form.fields[i]["type"] not in ("checkbox", "switch") and usable(form.fields[i]["label"])]
            self.cases(form, "missing", "each required field is needed", "Invalid entry",
                       "Nothing is saved while a required field is empty, and the screen names the field.", needed if len(needed) > 1 else [])
            blank = [(f"Only spaces in {form.fields[i]['label']}", {i: "{{spaces}}"}) for i in form.required()
                     if form.fields[i]["type"] in ("text", "long text") and usable(form.fields[i]["label"])]
            self.cases(form, "spaces", "only spaces are refused", "Invalid entry", "Spaces do not count as an entry, so nothing is saved.", blank)

    def unusual_checks(self, form: Form) -> None:
        if len([f for f in form.fields if value_for(f) is not None]) > len(form.required() or form.fields):
            self.form_check(form, "all", "an entry with every field filled saves", "Valid entry", "The record is saved with every field filled.",
                            self.create(form, every=True))
        size = form.fields[form.marker].get("max_length")
        if (size is None or size >= 60) and fits(form.fields[form.marker], "QA-TEST <b>O'Neil</b>") and self.can_find(form):
            self.form_check(form, "special", "special characters are kept", "Unusual input",
                            "The record is saved and its name is shown exactly as typed, including < > & and accents.",
                            self.create(form, tail=" <b>O'Neil</b> & Co é", marker_room=24))
        if self.can_find(form) and (size is None or size >= 40):
            self.form_check(form, "trim", "extra spaces around the name are handled", "Unusual input",
                            "The record is saved and can be found by its name without the extra spaces.", self.create(form, around="{{spaces}}"))
        value = "${" + form.var + "}"
        self.form_check(form, "twice", "the same name twice", "Unusual input",
                        "The second record with the same name is normally refused. If your business allows it, mark the check as passed.",
                        [f"Input {form.var} = {form.name()}",
                         *self.attempt(form, "First record", [f"Click exactly {form.save}", "Must be saved"], marker=value),
                         *self.attempt(form, "Same name again", [f"Must refuse {form.save}"], marker=value, writes="tries to save the same name again")])
        self.form_check(form, "double", "double-clicking Save makes one record", "Unusual input", "Only one record is saved.",
                        [f"Input {form.var} = {form.name()}",
                         *self.attempt(form, "Double-click Save", [f"Must save once with {form.save}"], marker=value)])

    def list_checks(self) -> None:
        for screen in self.screens.values():
            role = next((r for r, own in screen["roles"].items() if is_open(own) and own.get("lists")), None)
            if not role or screen["kind"] == "detail":
                continue
            own = screen["roles"][role]
            covers = [f"screen:{screen['key']}"]
            title, module = screen["title"], screen["module"]
            nothing = self.find(screen, role, "QA-TEST-NOTHING-{{run}}", "Search for something that does not exist")
            if len(nothing) > 1:
                self.add(f"search:{screen['key']}", title=f"{title}: search narrows the list", module=module, role=role, type="Data accuracy",
                         expected="A search for a name that does not exist shows no rows.", steps=[*nothing, "Must find no rows"], covers=covers)
            columns = [c for part in own["lists"] for c in part.get("columns") or []]
            steps, sure = [], True
            filters = [f for f in own.get("fields") or [] if f["type"] == "dropdown" and usable(f["label"]) and f.get("options")
                       and not re.search(r"rows|per page|page size|sort", f["label"], re.I)]
            for f in filters[:8 if self.full else 3]:
                choice = next((o for o in f["options"] if usable(o) and not re.match(r"^all\b|^any\b", o, re.I)), None)
                if not choice:
                    continue
                column = next((c for c in columns if usable(c) and names_match(_tokens(f["label"]) - {"filter", "by", "select"}, _tokens(c))), None)
                steps += [self.step(f"Open {screen['path']}", f"Filter {f['label']}"), f"Pick {f['label']} = {choice}", "Wait 1000"]
                if column:
                    steps.append(f"Expect every row {column} contains {choice}")
                else:
                    sure = False
                    steps.append("Forbid Page not found")
            if steps:
                self.add(f"filter:{screen['key']}", title=f"{title}: filters narrow the list", module=module, role=role, type="Data accuracy",
                         expected="After each filter, every row matches the chosen value." + ("" if sure else " Some filters have no matching column, so compare those rows in the screenshot."),
                         steps=steps, covers=covers, review=not sure)
            steps = []
            if self.full:
                for column in [c for c in dict.fromkeys(columns) if usable(c) and not re.match(r"^(actions?|#|select)$", c, re.I)][:5]:
                    steps += [self.step(f"Open {screen['path']}", f"Sort by {column}"), f"Must sort by {column}"]
                if own.get("pagination"):
                    steps += [self.step(f"Open {screen['path']}", "Next page"), "Must change page"]
            if steps:
                self.add(f"order:{screen['key']}", title=f"{title}: sorting and pages work", module=module, role=role, type="Data accuracy",
                         expected="Each sortable column puts the rows in order, and the next page shows other rows.", steps=steps, covers=covers)
            for action in own.get("actions") or []:
                label = action["label"]
                if action.get("disabled") or not usable(label):
                    continue
                if EXPORT.match(label):
                    if action.get("menu"):
                        self.skip(module, f"{title}: {label}", "This export opens a menu of choices, so add the check yourself")
                    else:
                        self.add(f"export:{screen['key']}#{label}", title=f"{title}: {label} downloads a file", module=module, role=role, type="Workflow",
                                 expected="A file with content downloads.", steps=[self.step(f"Open {screen['path']}", title), f"Download {label}"], covers=covers)
                elif IMPORT.match(label):
                    files = [u for u in self.uploads if u.lower().endswith((".csv", ".xlsx"))]
                    best = next((u for u in files if _tokens(re.sub(r"[_.-]", " ", u)) & (_tokens(title) - GENERIC)), None)
                    if not best:
                        self.skip(module, f"{title}: {label}", "Add a QA-TEST import file with this screen's name under Roles and files first")
                        continue
                    self.add(f"import:{screen['key']}#{label}", title=f"{title}: {label} reads a file", module=module, role=role, type="Workflow",
                             expected="The QA-TEST rows in the file are imported.",
                             steps=[self.step(f"Open {screen['path']}", title), f"Click exactly {label}", f"Upload {best}", "Forbid Page not found",
                                    f"Question: Which button finishes {label} on {title}? Add its Click line and what the screen should then show."], covers=covers)

    def quality_checks(self) -> None:
        by_module: dict[str, list[dict]] = {}
        for screen in self.screens.values():
            if screen["kind"] != "detail" and any(is_open(own) for own in screen["roles"].values()) and f"quality:{screen['key']}" not in self.covered:
                by_module.setdefault(screen["module"], []).append(screen)
        for module, screens in by_module.items():
            groups: dict[str, list[tuple[dict, list[str]]]] = {}
            for screen in screens if self.full else screens[:1]:
                role = next(r for r, own in screen["roles"].items() if is_open(own))
                groups.setdefault(role, []).append((screen, [
                    self.step(f"Open {screen['path']}", f"{screen['title']} ({screen['path']})"), "Must load in 8 seconds", "Must have named controls", "Must fit a phone"]))
            for role, blocks in groups.items():
                for part in self.chunks(blocks, 5):
                    keys = [s["key"] for s, _ in part]
                    self.add(f"quality:{role}:{short_hash('|'.join(keys), 10)}", title=f"{module}: speed, phone size and screen reader names", module=module, role=role,
                             type="Ease of use", expected="Screens open within 8 seconds, fit a phone and name their controls. Anything PIOS notices waits for your decision.",
                             steps=[line for _, lines in part for line in lines], covers=[c for k in keys for c in (f"screen:{k}", f"quality:{k}")])

    # ---------- plan helpers ----------
    def items(self, *sections: str) -> list[dict]:
        return [i for i in (self.plan or {}).get("items") or [] if i["section"] in sections and i["status"] != "rejected"]

    def role_named(self, text: str) -> str:
        known = {r["name"].casefold(): r["role"] for r in (self.plan or {}).get("document_roles") or []}
        for name in _roles(text or ""):
            if known.get(name.strip(" .").casefold()):
                return known[name.strip(" .").casefold()]
        words = _tokens(text or "")
        return next((role for role in self.states if words and names_match(_tokens(role), words)), "")

    def screens_for(self, item: dict, role: str = "") -> list[dict]:
        found = [self.by_path[m["path"]] for m in item.get("matches") or [] if m["path"] in self.by_path]
        found = [self.list_of(s) for s in found]
        return sorted(found, key=lambda s: not is_open(s["roles"].get(role)) if role else 0)

    def list_of(self, screen: dict) -> dict:
        """The list a record page was reached from, because a flow opens its own record from there."""
        if screen["kind"] != "detail":
            return screen
        return self.by_path.get(parent_path(screen), screen)

    def form_on(self, screens: list[dict]) -> Form | None:
        keys = [s["key"] for s in screens]
        ready = [f for f in self.forms() if not f.problem and f.screen["key"] in keys]
        return min(ready, key=lambda f: keys.index(f.screen["key"])) if ready else None

    def buttons(self, screen: dict, role: str) -> dict[str, str]:
        """Actions known for a screen and its record page: label -> where it is (screen, record or row)."""
        out: dict[str, str] = {}
        detail = self.detail_of(screen)
        for place, entry in (("record", detail), ("screen", screen)):
            if not entry:
                continue
            views = [entry["roles"][role]] if role in entry["roles"] else list(entry["roles"].values())
            for own in views:
                for a in own.get("actions") or []:
                    out.setdefault(a["label"], place)
            for label in self.seen.get(entry["key"]) or []:
                out.setdefault(label, place)
        for own in screen["roles"].values():
            for label in (own.get("row_detail") or {}).get("actions") or []:
                out.setdefault(label, "record")
            for label in own.get("row_actions") or []:
                out.setdefault(label, "row")
        return {label: place for label, place in out.items() if usable(label)}

    # ---------- 2. flows ----------
    def ordered_modules(self) -> dict[str, list[dict]]:
        modules: dict[str, list[dict]] = {}
        for item in self.items("tests"):
            modules.setdefault(item["module"] or "Document", []).append(item)
        needs = {d["module"]: [n for n in d["needs"] if n in modules and n != d["module"]] for d in self.items("dependencies")}
        order: list[str] = []

        def visit(name: str, trail: tuple[str, ...]) -> None:
            if name in order or name in trail:
                return
            for need in needs.get(name, []):
                visit(need, (*trail, name))
            order.append(name)

        for name in modules:
            visit(name, ())
        return {name: modules[name] for name in order}

    def flows(self) -> None:
        for module, items in self.ordered_modules().items():
            self.flow(module, items)

    def flow(self, module: str, items: list[dict]) -> None:
        parts: list[dict] = []
        part = None
        role, form, made = "", None, ""
        wrong: tuple | None = None

        def begin() -> dict:
            parts.append({"lines": [], "covers": [], "questions": [], "role": "", "now": "", "steps": 0})
            return parts[-1]

        for number, item in enumerate(items, 1):
            if part is None or part["steps"] > 14:
                part = begin()
            role = self.role_named(item["who"]) or role
            screens = self.screens_for(item, role)
            if not role and screens:
                role = next((r for r, own in screens[0]["roles"].items() if is_open(own)), "")
            title = f"{number}. {item['title']}"
            covers = [f"plan:{item['id']}", *self.workflow_steps(item)]
            block, question, used = self.flow_step(item, title, role, screens, form, made)
            if block is None:
                part["questions"].append(question)
                continue
            acted = form is not None and used is form and "Must be saved" in block
            if used and used is not form and "Must be saved" in block:
                form, made = used, used.var
            if not part["lines"]:
                part["role"] = part["now"] = role
            elif role and role != part["now"]:
                block = [f"Switch to {role}", *block]
                part["now"] = role
            reject = self.reject_label(screens[0] if screens else None, role)
            if acted and wrong is None and reject and item["expected"]:
                wrong = (len(parts) - 1, len(part["lines"]), role, screens[0], reject, item)
            part["lines"] += block
            part["steps"] += sum(1 for line in block if line.startswith(("Open ", "Continue ")))
            part["covers"] += [*covers, *(f"screen:{s['key']}" for s in screens[:1])]
            if question:
                part["questions"].append(question)
        previous = ""
        for n, piece in enumerate(parts, 1):
            if not piece["lines"]:
                self.skip(module, f"{module} flow", piece["questions"][0] if piece["questions"] else "No step matched a screen")
                continue
            key = f"flow:{module}:{n}"
            added = self.add(key, title=f"{module}: from start to finish" + (f" (part {n})" if n > 1 else ""), module=module, role=piece["role"], type="Workflow",
                             expected="Each step works for the role that does it, and the record moves to the status the document gives.",
                             steps=[*piece["lines"], *(f"Question: {q[:290]}" for q in piece["questions"][:30])], needs=previous, covers=piece["covers"])
            previous = key if added else previous
        if wrong and wrong[0] == 0 and wrong[1]:
            _, upto, who, screen, reject, item = wrong
            lines = list(parts[0]["lines"][:upto])
            if who != self.last_role(lines, parts[0]["role"]):
                lines.append(f"Switch to {who}")
            lines += [*self.act_on(screen, who, made, reject, "Reject instead"),
                      *self.find(screen, who, "${" + made + "}", "Result"), f"Must not list ${{{made}}} with {item['expected']}"]
            self.add(f"wrong:{module}", title=f"{module}: rejected instead of {item['expected'].lower()}", module=module, role=parts[0]["role"], type="Workflow",
                     expected=f"A rejected record does not become \"{item['expected']}\".", steps=lines, covers=[f"plan:{item['id']}", f"screen:{screen['key']}"])

    @staticmethod
    def last_role(lines: list[str], first: str) -> str:
        return next((line.removeprefix("Switch to ") for line in reversed(lines) if line.startswith("Switch to ")), first)

    def reject_label(self, screen: dict | None, role: str) -> str | None:
        return next((b for b in self.buttons(screen, role) if REJECT.match(b)), None) if screen else None

    def flow_step(self, item: dict, title: str, role: str, screens: list[dict], form: Form | None, made: str):
        """(step lines or None, question, form used)."""
        name = item["title"]
        if not screens:
            return None, f"Step \"{name[:120]}\" has no matching screen. Choose its screen in the Test plan, or write its steps here.", None
        screen = screens[0]
        status = item["expected"] if item["expected"] and len(item["expected"].split()) <= 4 and usable(item["expected"]) else ""
        words = _tokens(name)
        found = {label: place for label, place in self.buttons(screen, role).items()
                 if first_word(label) and names_match({first_word(label)}, words) and not VIEW_VERB.match(label)}
        create = self.form_on(screens[:2])
        if create and CREATE_VERB.search(name) and (not form or create.key != form.key):
            own = self.role_form(create, role) or create
            lines = [f"Input {own.var} = {own.name()}",
                     *self.attempt(own, title, [f"Click exactly {own.save}", "Must be saved"], marker="${" + own.var + "}")]
            if status and self.can_find(own):
                lines += [*self.find(own.screen, role, "${" + own.var + "}", f"{title}: result"), f"Must list ${{{own.var}}} with {status}"]
            return lines, "", own
        action = next((label for label in found if not CREATE_VERB.search(label) and not REJECT.match(label)), None)
        if action and made:
            lines = self.act_on(screen, role, made, action, title)
            if status and form and self.can_find(form):
                lines += [*self.find(screen, role, "${" + made + "}", f"{title}: result"), f"Must list ${{{made}}} with {status}"]
            return lines, "", form
        if VIEW_VERB.match(name):
            lines = [self.step(f"Open {screen['path']}", title), f"Must show {screen['heading']}" if screen["heading"] else "Forbid Page not found"]
            return lines, "", form
        why = "no record from an earlier step to use" if action else "no button on the site map that matches it"
        return [self.step(f"Open {screen['path']}", title), "Forbid Page not found"], \
            f"Step \"{name[:120]}\" has {why}. Add its Click and Fill lines on {screen['title'][:60]}, then remove this question.", form

    def act_on(self, screen: dict, role: str, made: str, label: str, title: str) -> list[str]:
        """Runs one action, such as Approve, on the record this flow created."""
        place = self.buttons(screen, role).get(label, "record")
        lines = [*self.find(screen, role, "${" + made + "}", title), f"Writes: {label} on the QA-TEST record"]
        if place == "row":
            lines.append(f"Row ${{{made}}} -> {label}")
        else:
            lines += [f"Row ${{{made}}}", f"Click exactly {label}"]
        return [*lines, "Optionally Fill Reason = QA-TEST reason", "Optionally Fill Remarks = QA-TEST remarks",
                f"Optionally Confirm {label}|Yes|Confirm|Submit|OK", "Must be saved"]

    def workflow_steps(self, item: dict) -> list[str]:
        words = _tokens(item["title"])
        out = []
        for step in self.coverage:
            if not words or not (_tokens(step["module"]) & _tokens(item["module"] or "")):
                continue
            other = _tokens(step.get("action") or "")
            if other and len(words & other) / len(words | other) >= 0.7:
                out.append(f"step:{step['module']}|{step.get('step') or ''}")
        return out[:3]

    # ---------- 3. business logic ----------
    def logic(self) -> None:
        for form in self.forms():
            if not form.problem:
                self.kept_values(form)
        self.linked_records()
        self.same_figures()
        for rule in self.items("rules"):
            self.rule(rule)
        for link in self.items("dependencies"):
            self.effects(link)

    def kept_values(self, form: Form) -> None:
        """What was typed is what the record shows afterwards."""
        if not self.can_find(form) or not self.opens_rows(form.screen):
            return
        shown = []
        for i, f in enumerate(form.fields):
            value = value_for(f)
            if i != form.marker and value and f["type"] in TEXT_TYPES | {"dropdown"} and value != "first option" and "{{run}}" not in value \
                    and "{{run_digits}}" not in value and usable(value.replace(":", "")) and (f.get("required") or not form.required()):
                shown.append(value)
        var = "${" + form.var + "}"
        steps = [*self.create(form), f"Row {var}", self.step("Continue", "Compare the saved values"), f"Must show {var}",
                 *(f"Must show {value}" for value in dict.fromkeys(shown[:12]))]
        self.add(f"kept:{form.key}", title=f"{form.screen['title']}, {form.label}: saved values are kept", module=form.screen["module"], role=form.role,
                 type="Data accuracy", expected="The record opens with the same values that were typed.", steps=steps,
                 covers=[f"screen:{form.screen['key']}", f"form:{form.key}"])

    def linked_records(self) -> None:
        """A record made in one module can be chosen in another."""
        ready = [f for f in self.forms() if not f.problem]
        shown: set[str] = set()
        for form in ready:
            for i, f in enumerate(form.fields):
                if f["type"] != "dropdown" or not usable(f["label"]):
                    continue
                words = _tokens(f["label"]) - GENERIC - {"select", "name"}
                source = next((other for other in ready if other is not form and other.name_like and words
                               and names_match(words, _tokens(other.screen["title"])) and self.can_find(other)), None)
                if not source:
                    continue
                self.create_check(source)
                about = [d["id"] for d in self.items("dependencies") if names_match(_tokens(d["module"]) - GENERIC, _tokens(f"{form.screen['title']} {form.screen['module']}"))
                         and any(names_match(_tokens(n) - GENERIC, _tokens(source.screen["title"])) for n in d["needs"])]
                shown.update(about)
                self.add(f"linked:{form.key}#{f['label']}", title=f"A new {f['label']} can be used in {form.screen['title']}", module=form.screen["module"], role=form.role,
                         type="Data accuracy", expected=f"The {f['label']} made earlier in this round is offered and the record saves with it.",
                         steps=[f"Input {form.var} = {form.name()}",
                                *self.attempt(form, f"Use the new {f['label']}", [f"Click exactly {form.save}", "Must be saved"], marker="${" + form.var + "}",
                                              values={i: "${" + source.var + "}"})],
                         needs=f"create:{source.key}", covers=[f"screen:{form.screen['key']}", f"form:{form.key}", f"screen:{source.screen['key']}", *(f"plan:{d}" for d in about)])
        for link in self.items("dependencies"):
            if link["needs"] and not link["affects"] and link["id"] not in shown:
                self.skip(link["module"], link["title"], "No form on the site map picks one of these records, so add this check yourself")

    def same_figures(self) -> None:
        """A figure on a dashboard that carries the name of a list. Needs text captured by an earlier run."""
        for path, text in self.texts.items():
            board = self.by_path.get(path)
            if not board or not (path == "/" or re.search(r"dashboard|overview|home", f"{path} {board['title']}", re.I)):
                continue
            for screen in self.screens.values():
                name = screen["title"]
                if screen["kind"] != "list" or not usable(name) or not re.search(rf"^\s*(?:total )?{re.escape(name)}\s*\n?\s*\d[\d,]*\s*$", text, re.I | re.M):
                    continue
                role = next((r for r in screen["roles"] if is_open(screen["roles"][r]) and is_open(board["roles"].get(r))), None)
                if role:
                    self.add(f"figure:{board['key']}#{screen['key']}", title=f"{name}: {board['title']} shows the same number as the list", module=screen["module"], role=role,
                             type="Data accuracy", expected="Both screens show the same number. If they count different things, mark this as an observation.",
                             steps=[self.step(f"Open {board['path']}", f"Number on {board['title']}"), f"Capture shown_figure after {name}",
                                    self.step(f"Open {screen['path']}", f"Rows in {name}"), "Count list_figure", "Compare shown_figure equals $list_figure"],
                             covers=[f"screen:{board['key']}", f"screen:{screen['key']}"])

    def field_in(self, form: Form, text: str, kinds: set[str]) -> int | None:
        words = _tokens(text)
        hits = [(len(_tokens(f["label"])), i) for i, f in enumerate(form.fields)
                if f["type"] in kinds and usable(f["label"]) and names_match(_tokens(f["label"]) - {"number", "no"}, words)]
        return max(hits)[1] if hits else None

    def rule(self, item: dict) -> None:
        text = item["detail"] or item["title"]
        role = self.role_named(item["who"])
        screens = self.screens_for(item, role)
        form = self.form_on(screens)
        where = screens[0] if screens else None
        source = f"{item['id']}: \"{text[:900]}\"" + (f" ({item['source_place']})" if item["source_place"] else "")
        covers = [f"plan:{item['id']}", *([f"screen:{form.screen['key']}", f"form:{form.key}"] if form else [])]
        done = False
        if form and item["kind"] == "Calculation":
            done = self.calculation(item, form, text, source, covers)
        elif form and item["kind"] == "Limit":
            done = self.limit(item, form, text, source, covers)
        elif form and item["kind"] == "Required":
            at = self.field_in(form, text, TEXT_TYPES | {"number", "date", "dropdown"})
            if at is not None and form.fields[at]["type"] != "dropdown":
                done = self.add(f"rule:{item['id']}", title=f"{item['module']}: {form.fields[at]['label']} is required", module=item["module"], role=form.role,
                                type="Data accuracy", expected=f"Refused without {form.fields[at]['label']}. {source}", covers=covers,
                                steps=self.attempt(form, f"Without {form.fields[at]['label']}", [f"Must refuse {form.save}"], marker=form.name(),
                                                   values={at: None}, writes="tries to save without a required value"))
        elif item["kind"] in ("Who may do it", "Approval") and ONLY.search(text) and self.allowed_by(text)[0]:
            self.skip(item["module"], item["title"], "This rule is about access. Confirm it on the Role access tab, and PIOS checks it from there")
            return
        if done:
            return
        if not where:
            self.skip(item["module"], item["title"], "Choose the screen for this rule in the Test plan first")
            return
        how = (item["how_to_test"] or "").splitlines()
        first = role or next((r for r, own in where["roles"].items() if is_open(own)), "")
        self.add(f"rule:{item['id']}", title=f"{item['module']}: {item['title']}", module=item["module"], role=first, type="Data accuracy", expected=source,
                 steps=[self.step(f"Open {where['path']}", where["title"]), "Forbid Page not found",
                        f"Question: How should PIOS test this rule? {(how[0] if how else 'Add the steps and the result to expect.')[:220]}"],
                 covers=[f"plan:{item['id']}", f"screen:{where['key']}"])

    def limit(self, item: dict, form: Form, text: str, source: str, covers: list[str]) -> bool:
        numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", text)
        upper, lower = bool(UPPER.search(text)), bool(LOWER.search(text))
        at = self.field_in(form, text, {"number"})
        if len(numbers) != 1 or upper == lower or PER.search(text) or at is None:
            return False
        value = float(numbers[0].replace(",", ""))
        beyond = value + 1 if upper else value - 1
        label = form.fields[at]["label"]
        return self.add(f"rule:{item['id']}", title=f"{item['module']}: {label} {'up to' if upper else 'from'} {_plain_number(value)}", module=item["module"], role=form.role,
                        type="Limit check", expected=f"{_plain_number(value)} is saved and {_plain_number(beyond)} is refused. {source}", covers=covers,
                        steps=[*self.attempt(form, f"{label} at the limit", [f"Click exactly {form.save}", "Must be saved"], marker=form.name("a"), values={at: _plain_number(value)}),
                               *self.attempt(form, f"{label} beyond the limit", [f"Must refuse {form.save}"], marker=form.name("b"), values={at: _plain_number(beyond)},
                                             writes="tries to save a value beyond the limit")])

    def calculation(self, item: dict, form: Form, text: str, source: str, covers: list[str]) -> bool:
        found = re.search(r"(?:the )?([\w %/-]{2,60}?)\s*(?:\b(?:is|are)\s+(?:calculated|computed|worked out)\s+(?:as|by|from)|\b(?:is|equals)\b|=)\s*(.+)", text, re.I)
        numeric = {i: f for i, f in enumerate(form.fields) if f["type"] == "number" and usable(f["label"])}
        formula = output = None
        names: dict[str, int] = {}
        if found:
            output, rest = found.group(1).strip(), found.group(2).casefold().rstrip(" .")
            for i, f in sorted(numeric.items(), key=lambda pair: -len(pair[1]["label"])):
                rest, hits = re.subn(rf"\b{re.escape(f['label'].casefold())}\b", f" v{i} ", rest)
                if hits:
                    names[f"v{i}"] = i
            for rx, sign in ((r"multiplied by|times|×|\bx\b", "*"), (r"divided by|÷", "/"), (r"\bplus\b", "+"), (r"\bminus\b|\bless\b|−", "-"),
                             (r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)"), (r"\bof\b", "*"), (r"\bthe\b", " ")):
                rest = re.sub(rx, sign, rest)
            if names and re.fullmatch(r"[\d\s.()+\-*/v]+", rest):
                formula = rest.strip()
        if not formula and self.profile:
            # A rule written in the project's test profile whose value names are this form's fields.
            by_name = {slug(f["label"], 40): i for i, f in numeric.items()}
            for rule in self.profile.rules:
                used = formula_names(rule.formula)
                if used and all(n in by_name for n in used) and names_match(_tokens(rule.name.replace("_", " ")), _tokens(text)):
                    formula, names, output = rule.formula, {n: by_name[n] for n in used}, rule.name.replace("_", " ")
        if not formula or not names:
            return False
        picked = {name: number_for(form.fields[i], wanted) for (name, i), wanted in zip(names.items(), (7, 13, 3, 11, 5, 2))}
        try:
            formula_names(formula)
            result = evaluate_formula(formula, picked)
        except (ProfileError, MissingValue):
            return False
        if isinstance(result, bool):
            return False
        wanted = _tokens(output)
        label = next((f["label"] for f in [*form.shown_only, *form.fields] if usable(f["label"]) and (_tokens(f["label"]) & wanted) and f not in [form.fields[i] for i in names.values()]),
                     output.split()[-1].capitalize())
        shown = _plain_number(round(result, 2))
        values = {names[name]: _plain_number(value) for name, value in picked.items()}
        steps = [line for line in self.attempt(form, f"Work out {label}", [f"Must show {shown} beside {label}"], marker=form.name(), values=values) if not line.startswith("Writes:")]
        inputs = ", ".join(f"{form.fields[i]['label']} {value}" for i, value in values.items())
        return self.add(f"rule:{item['id']}", title=f"{item['module']}: {output} is worked out correctly", module=item["module"], role=form.role, type="Data accuracy",
                        expected=f"With {inputs}, {label} shows {shown}. {source}", steps=steps, covers=covers)

    def effects(self, link: dict) -> None:
        """A change in one module shows in another. The document says where, not what to look for."""
        if not link["affects"]:
            return
        source = next((f for f in self.forms() if not f.problem and self.can_find(f) and names_match(_tokens(f.screen["title"]) - GENERIC, _tokens(link["module"]))), None)
        steps, covers = [], [f"plan:{link['id']}"]
        for name in link["affects"][:4]:
            words = _tokens(name) - GENERIC
            target = next((s for s in self.screens.values() if words and s["kind"] != "detail" and names_match(words, _tokens(f"{s['title']} {' '.join(s['menu'])}"))), None)
            if target:
                steps += [self.step(f"Open {target['path']}", f"Look at {name}"), "Forbid Page not found"]
                covers.append(f"screen:{target['key']}")
        role = source.role if source else next(iter(self.states), "")
        if not steps:
            self.skip(link["module"], link["title"], "No screen matches the modules this affects")
            return
        if source:
            self.create_check(source)
        self.add(f"effect:{link['id']}", title=f"{link['module']} updates {', '.join(link['affects'][:4])}", module=link["module"], role=role, type="Data accuracy",
                 expected=f"{link['id']}: \"{link['detail'][:900]}\"", needs=f"create:{source.key}" if source else "", covers=covers,
                 steps=[*steps, f"Question: What should change in {', '.join(link['affects'][:4])[:120]} after a {link['module'][:60]} record is saved? Add an Expect line for it."])

    # ---------- 4. role access ----------
    def allowed_by(self, text: str) -> tuple[set[str], str]:
        """The login roles and the action named by a rule such as 'Only the Admin can approve orders'."""
        match = ONLY.search(text)
        if not match:
            return set(), ""
        roles = {role for part in _roles(match.group(1)) for role in [self.role_named(part)] if role}
        return roles, match.group(2)

    def access_items(self) -> list[dict]:
        """Every screen and named action, what each role was seen to have, and what the document says."""
        done = {role: state.get("ended") == "finished" for role, state in self.states.items()}
        rows: list[dict] = []
        for screen in self.screens.values():
            seen = {role: True if is_open(screen["roles"].get(role)) else False if role in screen["roles"] or done[role] else None for role in self.states}
            rows.append({"key": f"screen:{screen['key']}", "kind": "screen", "label": screen["title"], "screen": screen["title"], "path": screen["path"],
                         "module": screen["module"], "seen": seen, "says": {}, "source": ""})
            labels: dict[str, set[str]] = {}
            for role, own in screen["roles"].items():
                for a in own.get("actions") or [] if is_open(own) else []:
                    if ACCESS_ACTION.match(a["label"]) and usable(a["label"]):
                        labels.setdefault(a["label"], set()).add(role)
            for label, roles in labels.items():
                rows.append({"key": f"action:{screen['key']}#{label}", "kind": "action", "label": label, "screen": screen["title"], "path": screen["path"],
                             "module": screen["module"], "seen": {role: role in roles if seen[role] else seen[role] for role in self.states}, "says": {}, "source": ""})
        for item in self.items("rules"):
            text = item["detail"] or item["title"]
            allowed, verb = self.allowed_by(text)
            if not allowed:
                continue
            verbs, words = _tokens(verb), _tokens(text)
            for row in rows:
                first = _tokens(row["label"].split()[0]) if row["kind"] == "action" else set()
                about = _tokens(f"{row['screen']} {row['module']}") - GENERIC
                if first and names_match(first, verbs) and any(_alike(a, w) for a in about for w in words):
                    row["says"] = {role: "allowed" if role in allowed else "denied" for role in self.states}
                    row["source"] = item["id"]
        return rows

    def access(self) -> None:
        if not self.rules:
            self.skip("", "Role access", "Confirm what each role should be able to do on the Role access tab first")
            return
        rows = {row["key"]: row for row in self.access_items()}
        wanted: set[str] = set()
        for role in self.states:
            refused: dict[str, list[tuple[dict, list[str]]]] = {}
            actions: dict[str, dict[str, list[tuple[str, str, str]]]] = {}
            for key, choice in self.rules.items():
                rule, row = choice.get(role), rows.get(key)
                if not rule or not row or f"access:{role}|{key}" in self.covered:
                    continue
                if row["kind"] == "screen":
                    if rule == "allowed":
                        wanted.add(f"{role}|{key.removeprefix('screen:')}")
                    else:
                        refused.setdefault(row["module"], []).append((row, [self.step(f"Open {row['path']}", f"{row['label']} ({row['path']})"), "Must refuse access"]))
                elif self.rules.get(f"screen:{key[7:].rsplit('#', 1)[0]}", {}).get(role) != "denied":
                    actions.setdefault(row["module"], {}).setdefault(row["path"], []).append((row["label"], rule, key))
            for module, blocks in refused.items():
                for part in self.chunks(blocks, 10):
                    keys = [row["key"] for row, _ in part]
                    self.add(f"deny:{role}:{short_hash('|'.join(keys), 10)}", title=f"{module}: {role} cannot open these screens", module=module, role=role, type="Access",
                             access="denied", expected=f"Opening each address directly as {role} is refused or leads somewhere else.",
                             steps=[line for _, lines in part for line in lines], covers=[f"access:{role}|{k}" for k in keys])
            for module, by_path in actions.items():
                blocks = []
                for path, found in by_path.items():
                    screen = self.by_path[path]
                    lines = [self.step(f"Open {path}", f"{screen['title']} ({path})"),
                             *(f"Expect {'button' if rule == 'allowed' else 'no button'} exactly {label}" for label, rule, _ in found[:20])]
                    blocks.append(({"keys": [k for _, _, k in found[:20]], "screen": screen["key"]}, lines))
                for part in self.chunks(blocks, 10):
                    keys = [k for row, _ in part for k in row["keys"]]
                    self.add(f"can:{role}:{short_hash('|'.join(keys), 10)}", title=f"{module}: {role} sees only the allowed actions", module=module, role=role, type="Access",
                             expected=f"Each button is shown or missing for {role} as you confirmed.", steps=[line for _, lines in part for line in lines],
                             covers=[*(f"access:{role}|{k}" for k in keys), *(f"screen:{row['screen']}" for row, _ in part),
                                     *(f"plan:{rows[k]['source']}" for k in keys if rows[k]["source"])])
            tops = list(dict.fromkeys(s["menu"][0] for s in self.screens.values() if s["menu"] and s["via"] == "menu" and is_open(s["roles"].get(role))
                                      and self.rules.get(f"screen:{s['key']}", {}).get(role) == "allowed" and usable(s["menu"][0]) and "," not in s["menu"][0]))
            home = self.states[role].get("home") or "/"
            if tops and f"menu:{role}" not in self.covered:
                self.add(f"menu:{role}", title=f"{role} sees the right menus", module="Role access", role=role, type="Access", access="allowed",
                         expected="Every menu this role should have is shown.", covers=[f"menu:{role}"],
                         steps=[self.step(f"Open {home}", "Home"), *(f"Expect menu {', '.join(tops[n:n + 6])}" for n in range(0, min(len(tops), 60), 6))])
        self.navigation(wanted)

    # ---------- all ----------
    def build(self, kinds: list[str]) -> "Builder":
        for kind in KINDS:
            if kind not in kinds:
                continue
            self.kind = kind
            if kind == "screens":
                self.navigation()
                self.form_checks()
                self.list_checks()
                self.quality_checks()
            elif kind == "flows":
                if self.plan is None:
                    self.skip("", "End-to-end flows", "Read a document on the Test plan tab first. Flows come from its steps")
                self.flows()
            elif kind == "logic":
                self.logic()
            else:
                self.access()
        return self
