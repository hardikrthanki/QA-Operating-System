"""What PIOS already knows about a project, used to build End-to-End Flows with less typing.

- `screen_catalog`: the screens the read-only Explorer has seen (route, heading, module, buttons, fields and their
  choices). Newest exploration wins per route.
- `ground_task`: turns plain-language task sentences (typed by a person or taken from an approved test case) into
  step lines, matching each phrase to a discovered screen, button, field or choice. Nothing is invented: a phrase
  that matches nothing stays in the person's words and is listed as a note, and an outcome that is not quoted text
  becomes an open question, because PIOS cannot know what "correct" looks like without being told.
- `repair_proposals`: after a run fails on a missing button or field, proposes the closest control the screen did
  show. A proposal is applied only by a person, and it produces a new draft that needs approval again.
- `compare_runs`: what changed since the previous run of the same flow.

No code, selector or model output is executed here; the result is step-line text for the existing parser.
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

MAX_EXPLORE_RUNS = 20
WRITE_WORDS = re.compile(r"\b(save|create|submit|update|delete|remove|deactivate|approve|reject|place|post|add|book|confirm)\b", re.I)
RECORD_WORDS = re.compile(r"\b(record name|test record|qa-test name)\b", re.I)


def _norm(text: str) -> str:
    text = re.sub(r"[\"'“”‘’]", "", str(text or "")).lower()
    text = re.sub(r"[^a-z0-9%&/ ]+", " ", text)
    return re.sub(r"\s+", " ", re.sub(r"^(the|a|an)\s+", "", text.strip())).strip()


def _tokens(text: str) -> set[str]:
    return {word[:-1] if len(word) > 3 and word.endswith("s") else word for word in _norm(text).replace("/", " ").split()
            if word not in {"the", "a", "an", "of", "and", "to", "screen", "page", "list", "menu", "module", "tab"}}


def screen_catalog(project_root: Path) -> list[dict]:
    """Screens seen by the Explorer, newest exploration first, one entry per route."""
    folder = project_root / "explore"
    files = sorted(folder.glob("*/result.json"), key=lambda path: path.stat().st_mtime, reverse=True) if folder.is_dir() else []
    screens: dict[str, dict] = {}
    for path in files[:MAX_EXPLORE_RUNS]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        seen_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
        for screen in (data.get("result") or {}).get("screens") or []:
            route = str(screen.get("path") or "")
            if not route.startswith("/") or route in screens or (screen.get("http_status") or 0) >= 400:
                continue
            profile = screen.get("profile") or {}
            form = screen.get("form") or {}
            plan = screen.get("plan") or {}
            fields = [{"label": str(item.get("label") or ""), "type": item.get("type") or item.get("tag") or "",
                       "required": bool(item.get("required")), "options": item.get("options"), "in_form": False}
                      for item in profile.get("fields") or [] if item.get("label")]
            fields += [{"label": str(item.get("label") or ""), "type": item.get("type") or item.get("tag") or "",
                        "required": bool(item.get("required")), "options": item.get("options"), "in_form": True}
                       for item in form.get("fields") or [] if item.get("label") and not str(item["label"]).startswith("field ")]
            screens[route] = {
                "path": route,
                "name": str(screen.get("heading") or route)[:120],
                "module": plan.get("module"),
                "affects": list(plan.get("affected") or [])[:6],
                "buttons": [str(item) for item in profile.get("buttons") or []][:40],
                "tabs": [str(item) for item in profile.get("tabs") or []][:12],
                "columns": [str(item) for item in profile.get("columns") or []][:15],
                "form_button": form.get("button"),
                "fields": fields[:40],
                "seen_at": seen_at,
            }
    return list(screens.values())


def best_match(phrase: str, candidates: list[str], cutoff: float = 0.78) -> str | None:
    """The one candidate a phrase clearly names: exact, then a unique prefix/containment, then a close spelling."""
    wanted = _norm(phrase)
    if not wanted:
        return None
    normal = {}
    for item in candidates:
        if item and _norm(item):
            normal.setdefault(_norm(item), item)
    if wanted in normal:
        return normal[wanted]
    for test in (lambda c: c.startswith(wanted) or (len(c) >= 3 and wanted.startswith(c)), lambda c: wanted in c or c in wanted):
        hits = [original for key, original in normal.items() if test(key)]
        if len(hits) == 1:
            return hits[0]
    close = difflib.get_close_matches(wanted, list(normal), n=2, cutoff=cutoff)
    if len(close) == 1 or (len(close) == 2 and difflib.SequenceMatcher(None, wanted, close[0]).ratio()
                           - difflib.SequenceMatcher(None, wanted, close[1]).ratio() > 0.08):
        return normal[close[0]]
    return None


def find_screen(phrase: str, catalog: list[dict]) -> dict | None:
    wanted = _tokens(phrase)
    if not wanted:
        return None
    scored = []
    for screen in catalog:
        names = [screen["name"], screen.get("module") or "", screen["path"].strip("/").split("/")[-1].replace("-", " ")]
        if any(_norm(name) == _norm(phrase) for name in names if name):
            return screen
        score = max((len(wanted & _tokens(name)) / len(wanted | _tokens(name)) for name in names if _tokens(name)), default=0)
        scored.append((score, screen))
    scored.sort(key=lambda item: item[0], reverse=True)
    if scored and scored[0][0] >= 0.5 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


_SKIP_ROUTES = re.compile(r"/(log-?in|log-?out|sign-?in|sign-?out|register|forgot|reset-password|password|otp|verify)\b", re.I)
_PLACEHOLDER = re.compile(r"^\s*(all|any|select|choose|--|none|-)\b", re.I)
_APPLY = re.compile(r"^(search|apply|apply filters?|filter|go|show)$", re.I)
_RESET = re.compile(r"^(reset|clear|clear all|clear filters?|reset filters?)$", re.I)
STARTER_SCREENS = 5
STARTER_FILTERS = 2


def _starter_screen(screen: dict, number: int) -> tuple[list[str], list[str]]:
    """Step lines and plain-word checks for one read-only screen, using only what the Explorer saw on it."""
    lines = [f"Open {screen['path']} as {screen['name']}"]
    checks = [f"Opens {screen['name']} ({screen['path']})"]
    if screen.get("module"):
        lines.append(f"Module: {screen['module']}")
    if screen["name"] != screen["path"]:
        lines.append(f"Expect {screen['name']}")
        checks.append(f"Shows the heading “{screen['name']}”")
    columns = screen.get("columns") or []
    if not columns:
        return lines, checks
    first = f"rows_{number}"
    lines.append(f"Count {first}")
    checks.append("Counts the rows in the list")
    apply_button = next((name for name in screen.get("buttons") or [] if _APPLY.match(name.strip())), None)
    reset_button = next((name for name in screen.get("buttons") or [] if _RESET.match(name.strip())), None)
    filters = [item for item in screen.get("fields") or []
               if not item.get("in_form") and isinstance(item.get("options"), list) and 2 <= len(item["options"]) <= 40]
    for item in filters[:STARTER_FILTERS]:
        choice = next((str(option) for option in item["options"] if str(option).strip() and not _PLACEHOLDER.match(str(option))), None)
        if not choice:
            continue
        lines.append(f"Select {item['label']} = {choice}")
        if apply_button:
            lines.append(f"Click {apply_button}")
        column = best_match(item["label"], columns)
        if column:
            lines.append(f"Expect every row {column} contains {choice}")
            checks.append(f"Filters {item['label']} = {choice}; every row's {column} must contain it")
        else:
            checks.append(f"Filters {item['label']} = {choice}; the list has no matching column, so rows are reported as a Note")
        if reset_button:
            after = f"rows_{number}_{len(lines)}"
            lines += [f"Click {reset_button}", f"Count {after}", f"Compare {after} unchanged from {first}"]
            checks.append(f"“{reset_button}” brings the row count back")
    return lines, checks


def starter_flows(catalog: list[dict]) -> list[dict]:
    """Read-only starter flows, one per module, built only from explored screens; each is a draft a person reviews."""
    groups: dict[str, list[dict]] = {}
    for screen in catalog:
        if _SKIP_ROUTES.search(screen["path"]):
            continue
        groups.setdefault(screen.get("module") or screen["name"], []).append(screen)
    starters = []
    for module, screens in groups.items():
        chosen = sorted(screens, key=lambda item: (not item.get("columns"), item["path"]))[:STARTER_SCREENS]
        has_lists = any(item.get("columns") for item in chosen)
        title = f"{module}: screens open{' and lists filter correctly' if has_lists else ''}"[:120]
        lines, checks = [f"Title: {title}"], []
        for number, screen in enumerate(chosen, start=1):
            screen_lines, screen_checks = _starter_screen(screen, number)
            lines += screen_lines
            checks += screen_checks
        starters.append({"key": _norm(module) or module, "title": title, "module": module,
                         "screens": [{"path": item["path"], "name": item["name"]} for item in chosen],
                         "checks": checks, "text": "\n".join(lines)})
    return sorted(starters, key=lambda item: (-len(item["screens"]), item["title"]))


def _quoted(text: str) -> list[str]:
    return [next(group for group in match if group) for match in re.findall(r'"([^"]+)"|“([^”]+)”|\'([^\']{2,})\'', text)]


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).strip().strip("\"'“”.")).strip()


def _value(text: str) -> str:
    value = _clean(text)
    return "{{record_name}}" if RECORD_WORDS.search(value) and len(value) < 40 else value


_VERBS = r"(?:click|press|tap|open|go to|navigate to|visit|select|choose|pick|enter|fill|type|input|put|set|expect|verify|check|count|make sure)\b"
_SPLIT = re.compile(r"\r?\n+|;|(?<=[a-z0-9\"”)])\.\s+|,?\s+(?:and\s+)?then\s+|(?:,|\s+and)\s+(?=" + _VERBS + ")", re.I)
_OPEN = re.compile(r"^(?:open|go to|goto|navigate to|visit|start (?:on|at|from))\s+(?:the\s+)?(.+?)(?:\s+(?:screen|page|module|menu|tab))?$", re.I)
_CLICK = re.compile(r"^(?:click|press|tap|hit)\s+(?:on\s+)?(?:the\s+)?(.+?)(?:\s+(?:button|link|tab))?$", re.I)
_FILL_INTO = re.compile(r"^(?:enter|type|fill(?: in)?|input|put)\s+(.+?)\s+(?:in|into|for)\s+(?:the\s+)?(.+?)(?:\s+field)?$", re.I)
_FILL_TO = re.compile(r"^(?:set|enter|fill(?: in)?|type)\s+(?:the\s+)?(.+?)\s*(?:\s(?:to|as|with)\s|=|:)\s*(.+)$", re.I)
_SELECT_IN = re.compile(r"^(?:select|choose|pick)\s+(.+?)\s+(?:in|from|as|for)\s+(?:the\s+)?(.+?)(?:\s+(?:field|dropdown|list))?$", re.I)
_SELECT_TO = re.compile(r"^(?:select|choose|pick)\s+(?:the\s+)?(.+?)\s*(?:\sto\s|=|:)\s*(.+)$", re.I)
_EXPECT = re.compile(r"^(?:expect|verify|check|should (?:see|show)|see|it should show|shows?|displays?|done (?:correctly )?(?:means|when))\b:?\s*(?:that\s+)?(.+)$", re.I)
_CHECK_LEAD = r"^(?:expect|verify|check|make sure|ensure)\s+(?:that\s+)?"
_ROWS = re.compile(_CHECK_LEAD + r"(?:every|each|all)\s+rows?(?:'s|s')?\s+(?:in\s+)?(.+?)\s+(contains?|shows?|has|have|is|are|equals?)\s+(.+)$", re.I)
_COUNT = re.compile(r"^(?:count|note|remember)\s+(?:the\s+)?(?:number of\s+)?(?:rows|entries|records|results|count|total)"
                    r"(?:\s+as\s+([a-z][a-z0-9_]*))?$|^count\s+([a-z][a-z0-9_]*)$", re.I)
_COUNT_BACK = re.compile(_CHECK_LEAD + r"(?:the\s+)?(?:row\s+|entry\s+)?(?:count|total|number of (?:rows|entries|records))\s+"
                         r"(?:returns?|goes back|is back|comes back|is unchanged|is the same|matches|equals)\b", re.I)
_STEP_LINE = re.compile(r"^(?:open\s+/|(?:fill|select)\s+[^=]+=|wait \d|writes?:|module:|forbid |input |capture |api /|compare |question:|title:|role:|demo:)", re.I)


@dataclass
class Grounding:
    text: str
    matched: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    screens: int = 0


class _Builder:
    def __init__(self, catalog: list[dict]):
        self.catalog = catalog
        self.lines: list[str] = []
        self.screen: dict | None = None
        self.step_names: list[str] = []
        self.writes = False
        self.marked = False
        self.counts: list[str] = []
        self.out = Grounding(text="")

    def open(self, screen: dict | None, path: str | None = None, name: str | None = None) -> None:
        route = screen["path"] if screen else path or "/"
        base = (screen["name"] if screen else name) or route
        title = base
        number = 2
        while title in self.step_names:
            title, number = f"{base} ({number})", number + 1
        self.step_names.append(title)
        self.lines += ["", f"Open {route} as {_clean(title).replace(':', ' ').replace('=', ' ')}"]
        if screen and screen.get("module"):
            self.lines.append(f"Module: {', '.join([screen['module'], *[m for m in screen.get('affects') or [] if m != screen['module']]][:5])}")
        self.screen = screen
        self.out.screens += 1

    def _locate(self, phrase: str, kind: str) -> tuple[dict | None, str | None]:
        """Finds a button or field on the current screen, else on exactly one other screen (which is then opened)."""
        def names(screen: dict) -> list[str]:
            return screen["buttons"] + screen["tabs"] if kind == "button" else [item["label"] for item in screen["fields"]]
        if self.screen:
            hit = best_match(phrase, names(self.screen))
            if hit:
                return self.screen, hit
        hits = [(screen, best_match(phrase, names(screen))) for screen in self.catalog if screen is not self.screen]
        hits = [(screen, hit) for screen, hit in hits if hit]
        if len(hits) == 1:
            self.open(hits[0][0])
            self.out.matched.append(f"Opened {hits[0][0]['name']} because it has \"{hits[0][1]}\"")
            return hits[0]
        return None, None

    def _ensure_step(self) -> None:
        if not self.step_names:
            self.open(None, "/", "Start")

    def click(self, phrase: str, sentence: str) -> None:
        screen, hit = self._locate(phrase, "button")
        self._ensure_step()
        target = hit or _clean(phrase)
        if hit:
            self.out.matched.append(f"Button \"{hit}\" on {screen['name']}")
        else:
            self.out.notes.append(f"\"{target}\" is not among the buttons PIOS has seen; kept as written ({sentence})")
        if WRITE_WORDS.search(target):
            self.writes = True
            self.lines.append(f"Writes: clicks '{target}'")
        self.lines.append(f"Click {target}")

    def fill(self, label_phrase: str, value: str, sentence: str, select: bool = False) -> None:
        screen, hit = self._locate(label_phrase, "field")
        self._ensure_step()
        label = hit or _clean(label_phrase)
        value = _value(value)
        info = next((item for item in (screen or {}).get("fields", []) if item["label"] == hit), None) if hit else None
        if info and info.get("options"):
            option = best_match(value, info["options"], cutoff=0.85)
            if option is None and value != "{{record_name}}":
                self.out.questions.append(f"\"{value}\" is not one of the choices PIOS saw for {label} "
                                          f"({', '.join(info['options'][:8])}). Which one should the flow use?")
            value = option or value
            select = True
        if hit:
            self.out.matched.append(f"Field \"{hit}\" on {screen['name']}")
        else:
            self.out.notes.append(f"Field \"{label}\" is not among the fields PIOS has seen; kept as written ({sentence})")
        if "{{record_name}}" in value or "QA-TEST" in value.upper():
            self.marked = True
        self.lines.append(f"{'Select' if select else 'Fill'} {label.replace('=', ' ').replace(':', ' ')} = {value}")

    def rows(self, column_phrase: str, verb: str, value: str) -> None:
        self._ensure_step()
        column = _clean(column_phrase)
        hit = best_match(column, (self.screen or {}).get("columns") or [])
        if hit:
            self.out.matched.append(f"Column \"{hit}\" on {self.screen['name']}")
            column = hit
        elif self.screen and self.screen.get("columns"):
            self.out.notes.append(f"Column \"{column}\" is not among the columns PIOS saw on {self.screen['name']} "
                                  f"({', '.join(self.screen['columns'][:8])}); kept as written")
        value = _clean(value)
        match = "is" if verb.lower() in {"is", "are", "equal", "equals"} else "contains"
        self.lines.append(f"Expect every row {column} {match} {value}")

    def count(self, name: str | None) -> None:
        self._ensure_step()
        name = (name or f"count_{len(self.counts) + 1}").lower()
        self.counts.append(name)
        self.lines.append(f"Count {name}")

    def count_back(self, sentence: str) -> None:
        if not self.counts:
            self.out.questions.append(f"Which count should this match? Count the rows first (\"count the rows\"), then check it ({sentence}).")
            return
        first = self.counts[0]
        self.count(None)
        self.lines.append(f"Compare {self.counts[-1]} unchanged from {first}")

    def expect(self, text: str, source: str) -> None:
        self._ensure_step()
        quoted = _quoted(text)
        for item in quoted:
            self.lines.append(f"Expect {item}")
        if not quoted:
            self.out.questions.append(f"What does the screen show when this is done correctly: \"{_clean(text)}\"? "
                                      f"Add the exact text, a saved-data check or a calculation ({source}).")


def ground_task(sentences: str | list[str], catalog: list[dict], outcome: str | None = None, source: str = "your task") -> Grounding:
    """Builds step lines from plain-language sentences and the discovered screens. See the module docstring."""
    parts = sentences if isinstance(sentences, list) else _SPLIT.split(sentences or "")
    builder = _Builder(catalog)
    for raw in parts:
        sentence = re.sub(r"^\s*(?:\d+[\.\):-]|[-*•])\s*", "", str(raw or "")).strip().rstrip(".")
        if not sentence:
            continue
        if match := _ROWS.match(sentence):
            builder.rows(match.group(1), match.group(2), match.group(3))
            continue
        if match := _COUNT.match(sentence):
            builder.count(match.group(1) or match.group(2))
            continue
        if _COUNT_BACK.match(sentence):
            builder.count_back(sentence)
            continue
        if _STEP_LINE.match(sentence):
            if sentence.lower().startswith("open /"):
                route = sentence.split()[1]
                builder.screen = next((item for item in catalog if item["path"] == route), None)
                builder.step_names.append(sentence)
                builder.lines.append("")
            elif "{{record_name}}" in sentence or "QA-TEST" in sentence.upper():
                builder.marked = True
            builder.lines.append(sentence)
            continue
        if match := _EXPECT.match(sentence):
            builder.expect(match.group(1), source)
            continue
        if match := _OPEN.match(sentence):
            phrase = match.group(1)
            if phrase.startswith("/"):
                builder.open(next((item for item in catalog if item["path"] == phrase.split()[0]), None), phrase.split()[0])
                continue
            screen = find_screen(phrase, catalog)
            if screen:
                builder.open(screen)
                builder.out.matched.append(f"Screen \"{screen['name']}\" ({screen['path']}) for \"{_clean(phrase)}\"")
            else:
                builder.out.questions.append(f"Which screen is \"{_clean(phrase)}\"? PIOS has not seen a screen with that name "
                                             "(run Explore on the app, or write Open /path).")
            continue
        if match := (_SELECT_IN.match(sentence)):
            option, label = match.group(1), match.group(2)
            builder.fill(label, option, sentence, select=True)
            continue
        if match := _SELECT_TO.match(sentence):
            builder.fill(match.group(1), match.group(2), sentence, select=True)
            continue
        if match := _FILL_INTO.match(sentence):
            builder.fill(match.group(2), match.group(1), sentence)
            continue
        if match := _FILL_TO.match(sentence):
            builder.fill(match.group(1), match.group(2), sentence)
            continue
        if match := _CLICK.match(sentence):
            builder.click(match.group(1), sentence)
            continue
        if _quoted(sentence) and re.search(r"\b(see|show|appear|display|message|confirm)", sentence, re.I):
            builder.expect(sentence, source)
            continue
        builder.out.notes.append(f"Not turned into a step: \"{sentence}\"")
    if outcome and outcome.strip():
        builder.expect(outcome, source)
    if builder.writes and not builder.marked:
        builder.out.questions.append("This flow saves data. Which field should hold the QA-TEST record name? "
                                     "Saves without it are blocked by PIOS (write Fill <field> = {{record_name}}).")
    lines = list(builder.lines)
    lines += [f"Question: {item}" for item in dict.fromkeys(builder.out.questions)]
    builder.out.text = "\n".join(lines).strip()
    return builder.out


def case_sentences(steps_json: str) -> list[str]:
    try:
        steps = json.loads(steps_json or "[]")
    except json.JSONDecodeError:
        return []
    return [str(item.get("action") or item.get("step") or "") if isinstance(item, dict) else str(item) for item in steps if item]


def repair_proposals(plan_steps: list, run_steps: list[dict]) -> list[dict]:
    """For each step that failed on a missing control, the closest name the screen offered instead (if one is clear)."""
    proposals = []
    by_name = {step.name: step for step in plan_steps}
    for run_step in run_steps:
        available = run_step.get("available") or {}
        match = re.search(r'No (button|field|control) (?:named|labelled) "([^"]+)"', run_step.get("error") or "")
        step = by_name.get(run_step.get("name"))
        if not match or step is None:
            continue
        kind, missing = match.group(1), match.group(2)
        names = available.get("fields" if kind == "field" else "buttons") or []
        replacement = best_match(missing, names, cutoff=0.6)
        if replacement is None:
            # A renamed button often shares a word with the old name ("Submit order" -> "Place order").
            shared = [name for name in names if _tokens(name) & _tokens(missing)]
            replacement = shared[0] if len(shared) == 1 else None
        proposals.append({
            "step": step.name, "kind": "field" if kind == "field" else "button", "missing": missing,
            "replacement": replacement, "available": names[:15],
        })
    return proposals


def apply_repair(plan_text: str, missing: str, replacement: str, kind: str) -> str:
    """Replaces the missing control name in Click / Fill / Select lines of the step-line text."""
    if not replacement or re.search(r"[=:\n]", replacement):
        raise ValueError("Choose a control name without '=' or ':'")
    verbs = ("Click",) if kind == "button" else ("Fill", "Select")
    out = []
    changed = False
    for line in plan_text.splitlines():
        for verb in verbs:
            if verb == "Click" and line == f"Click {missing}":
                line, changed = f"Click {replacement}", True
            elif verb != "Click" and line.startswith(f"{verb} {missing} = "):
                line, changed = f"{verb} {replacement} = {line.split(' = ', 1)[1]}", True
        out.append(line)
    if not changed:
        raise ValueError(f"\"{missing}\" is not used in this flow's steps")
    return "\n".join(out)


def compare_runs(current: dict, previous: dict | None) -> dict | None:
    """What changed since the previous run of the same flow: result, checks that flipped, and time taken."""
    if not previous:
        return None

    def checks(report: dict) -> dict[str, str]:
        return {f"{step.get('name')} · {check.get('label')}": str(check.get("result"))
                for step in report.get("steps") or [] for check in step.get("checks") or []}

    def total(report: dict) -> int | None:
        values = [step.get("duration_ms") for step in report.get("steps") or [] if step.get("duration_ms") is not None]
        return sum(values) if values else None

    before, after = checks(previous), checks(current)
    changed = [{"check": key, "before": before[key], "after": after[key]} for key in after if key in before and before[key] != after[key]]
    duration_before, duration_after = total(previous), total(current)
    return {
        "previous_run_id": previous.get("run_id"), "previous_finished_at": previous.get("finished_at"),
        "previous_result": previous.get("result"), "result_changed": previous.get("result") != current.get("result"),
        "same_version": previous.get("plan_fingerprint") == current.get("plan_fingerprint"),
        "changed_checks": changed[:30], "new_checks": len([key for key in after if key not in before]),
        "duration_ms": duration_after, "previous_duration_ms": duration_before,
        "duration_change_ms": None if duration_before is None or duration_after is None else duration_after - duration_before,
    }
