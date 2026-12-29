from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

LABEL = re.compile(r"^([A-Z][A-Za-z /&()'-]{0,40}):\s+(.+)$")
SECTION_LABELS = {
    "what it does": "purpose",
    "purpose": "purpose",
    "overview": "purpose",
    "before you start": "before",
    "prerequisites": "before",
    "pre-requisites": "before",
    "after you finish": "after",
}
STRONG_RULE = re.compile(r"\b(must|shall|only|cannot|can't|can not|not allowed|never|mandatory|required|automatically|until|unless)\b|\bNOT\b|\bONLY\b")
AUTOMATIC = re.compile(r"\bautomatically\b|\bauto-(?:linked|created|generated|applied|calculated|posted)\b", re.I)
TIMING = re.compile(r"\bonly after\b|\bonly when\b|\bnot\b[^.]{0,40}\byet\b|\buntil\b", re.I)
VAGUE_THRESHOLD = re.compile(r"\b(high[- ]value|low[- ]value|near[- ]expiry|reorder level|mismatch|significant|ageing|aging|overdue|threshold)\b", re.I)
ALTERNATIVE = re.compile(r"\(or ([^)]*(?:reject|return|cancel|partial|hold|fail|declin)[^)]*)\)|\bor (Reject|Return|Cancel|Hold|Partial[^.;,]*)", re.I)
FAILURE_WORDS = ("reject", "fail", "error", "invalid", "cancel", "return", "decline", "expired", "block", "hold", "quarantine", "recall")
MONEY_STOCK = ("credit", "payment", "stock", "invoice", "receivable", "payroll", "ledger", "payout", "refund", "balance", "outstanding", "exposure", "goods receipt")
DOUBLE = {
    "payment": "the customer can be charged twice", "payout": "the money can be paid out twice", "refund": "the refund can be paid twice",
    "invoice": "two invoices can be created", "stock": "stock is counted twice", "goods receipt": "the goods are received twice in stock",
    "credit": "credit is changed twice", "outstanding": "the amount owed is changed twice", "payroll": "salary can be paid twice",
}
MODULE_REF = re.compile(r"\bModules?\s+(\d+)(?:\s*[–-]\s*(\d+))?")
STOP = {"the", "and", "a", "an", "of", "to", "in", "for", "your", "with", "on", "or", "is", "are", "be", "this", "that", "it", "by", "as", "at", "from", "all", "its"}


@dataclass
class Step:
    name: str
    who: str = ""
    done: str = ""
    detail: str = ""
    ref: str = ""
    text: str = ""


@dataclass
class Module:
    name: str
    ref: str = ""
    purpose: str = ""
    purpose_ref: str = ""
    before: str = ""
    before_ref: str = ""
    after: str = ""
    after_ref: str = ""
    phase: str = ""
    steps: list[Step] = field(default_factory=list)
    texts: list[tuple[str, str]] = field(default_factory=list)
    is_index: bool = False


def _stem(word: str) -> str:
    if len(word) <= 4:
        return word
    return re.sub(r"(?:ing|ed|es|s|e)$", "", word) if not word.endswith("ss") else word


def _tokens(text: str) -> set[str]:
    return {_stem(word) for word in re.findall(r"[a-z0-9]+", text.casefold().replace("&", " and ")) if word not in STOP}


def _similar(left: str, right: str) -> bool:
    a, b = _tokens(left), _tokens(right)
    return bool(a and b) and len(a & b) / len(a | b) >= 0.6


def _module_of(ref: str) -> str:
    section = ref.split("·", 1)[1].strip() if "·" in ref else ref
    return section.split(" - ", 1)[0].strip() or "Document"


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", text) if part.strip()]


def _parse_row(text: str) -> tuple[str, dict[str, str]]:
    labels: dict[str, str] = {}
    if " | " in text and text.count(":") >= 2:
        for part in text.split(" | "):
            match = LABEL.match(part.strip())
            if match:
                labels[match.group(1).casefold()] = match.group(2).strip()
        if labels:
            return "", labels
    head, _, tail = text.partition(" — ")
    if tail:
        parts = [part.strip() for part in tail.split("; ")]
        parsed = [LABEL.match(part) for part in parts]
        if parsed and all(parsed):
            for match in parsed:
                labels[match.group(1).casefold()] = match.group(2).strip()
            return head.strip(), labels
    return text, labels


def _body(main: str) -> str:
    head, sep, rest = main.partition(" — ")
    return rest if sep and head.strip().casefold() in SECTION_LABELS else main


def _short(text: str, limit: int = 90) -> str:
    text = text.strip().rstrip(".")
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def _place(ref: str) -> str:
    """'Row 6 · Organisation - Phase 1' -> 'Organisation sheet, row 6'."""
    kind, _, rest = ref.partition("·")
    where = rest.split(" - ", 1)[0].strip()
    number = re.search(r"(Row|Paragraph|Line)\s+(\d+)", kind)
    if not number:
        return ref
    noun = {"Row": "sheet, row", "Paragraph": "section, paragraph", "Line": "section, line"}[number.group(1)]
    return f"{where} {noun} {number.group(2)}" if where else f"{number.group(1).lower()} {number.group(2)}"


def _plain(text: str) -> str:
    """Turn a labelled row ('Step — Who: X; Done when: Y; What to Enter / Click: Z') into a plain sentence."""
    main, labels = _parse_row(text)
    if not labels:
        return _short(text, 300)
    parts = [_body(main).rstrip(".")] if main else []
    if labels.get("who"):
        parts.append(f"done by {labels['who']}")
    if labels.get("done when"):
        parts.append(f"finished when it is '{labels['done when']}'")
    extra = next((value for key, value in labels.items() if key not in ("who", "where", "done when")), "")
    sentence = ", ".join(parts) + "."
    return _short(sentence + (f" {extra}" if extra else ""), 300)


def _quote(text: str, ref: str) -> str:
    return f"“{_plain(text)}” ({_place(ref)})"


def _roles(who: str) -> list[str]:
    return [part.strip() for part in re.split(r"\s*(?:/|,|\+| and )\s*", who) if part.strip()]


def _money_word(text: str) -> str:
    lowered = text.casefold()
    return next((word for word in MONEY_STOCK if word in lowered), "")


CHANGE_VERB = re.compile(r"\b(creat|updat|reduc|increas|add|post|appear|count|free|accru|releas|restock|deduct|generat|reserv|block)\w*", re.I)
READY = re.compile(r"active|approved|released|available|ready|verified|published|complete|closed", re.I)
DECISION = re.compile(r"approv|verif|submit|check|release|confirm|inspect|review", re.I)


def _label(step: Step) -> str:
    return f"'{step.name}' (by {step.who})" if step.who else f"'{step.name}'"


def _steps_list(steps: list[Step]) -> str:
    return "\n".join(f"{i}. {s.name} — by {s.who or 'not stated'} — ends as '{s.done or 'not stated'}'" for i, s in enumerate(steps, 1))


TRIGGER = re.compile(r"^\s*(at|when|after|on|once|if|upon|before|whenever|during)\s+([^,]{3,80}),\s*", re.I)
PASSIVE = re.compile(r"^(?P<subject>.+?)\s+(?:will|shall|must|should|is|are|gets?|can)\s+(?:be\s+|get\s+)?(?P<outcome>(?:\w+ly\s+)?\w+(?:ed|en))\b(?P<rest>[^.;]*)", re.I)
FORBID = re.compile(r"\b(?:cannot|can't|can not|must not|shall not|should not|may not|never|not be able to|(?:is|are) not allowed to)\s+(?P<passive>be\s+)?(?P<act>[^.;,()]+)", re.I)


def _focus_clause(sentence: str, keyword: str) -> str:
    if not keyword:
        return ""
    clauses = [part.strip() for part in re.split(r"[;,]\s*", sentence) if part.strip()]
    hit = next((part for part in clauses if re.search(rf"\b{re.escape(keyword)}\b", part, re.I)), "")
    return _short(hit.rstrip(". "), 140)


def _soft(text: str) -> str:
    """Lowercase a capitalised first word (not acronyms) so the phrase reads naturally mid-sentence."""
    return text[0].lower() + text[1:] if len(text) > 1 and text[0].isupper() and text[1].islower() else text


def _be(subject: str) -> str:
    return "are" if re.search(r"(s|data)$", subject.strip(), re.I) else "is"


def _specific_tests(sentence: str, at: str) -> tuple[list[str], str]:
    """Tests built from the rule's own words: its trigger, subject, outcome and what it forbids."""
    trigger = TRIGGER.match(sentence)
    when = f"{trigger.group(1).lower()} {trigger.group(2).strip()}" if trigger else ""
    body = sentence[trigger.end():] if trigger else sentence
    passive = PASSIVE.match(body)
    subject = _soft(_short(passive.group("subject").strip(), 90)) if passive else ""
    forbid = FORBID.search(body)
    tests: list[str] = []
    lead = f"{when}, " if when else ""
    if passive and not re.match(r"(?:not|never)\b", passive.group("outcome"), re.I):
        outcome = passive.group("outcome").strip()
        rest = re.split(r"\s+(?:and|but)\s+(?:cannot|can't|must not|never|not)\b", passive.group("rest"))[0].strip()
        tests.append(f"Should happen: {lead}check {subject}{at} — {'they are' if _be(subject) == 'are' else 'it is'} {outcome}{(' ' + rest) if rest else ''}.")
    if forbid:
        act = _short(forbid.group("act").strip(), 70)
        actor = _soft(body[:forbid.start()].strip())
        if forbid.group("passive"):
            attempt = f"try to get {subject or 'it'} {act}"
        elif actor:
            attempt = f"as {actor}, try to {act}"
        else:
            attempt = f"try to {act}"
        tests.append(f"Should be blocked: {lead}{attempt}{at} — it is not possible and a clear message is shown.")
        if actor and not forbid.group("passive"):
            tests.append("Should work: someone allowed to do it can still complete the action.")
    if when and subject:
        tests.append(f"Should not happen early: before {trigger.group(2).strip()}, {subject} stay unchanged.")
    return tests, when


def explain_rule(sentence: str, where: str, ref: str, step: Step | None = None) -> tuple[str, str]:
    """Return (why we flagged this, how to test it) in plain words for one rule sentence from any document."""
    lowered = sentence.casefold()
    at = f" in step {_label(step)}" if step else ""
    keyword = next((word for word in ("automatically", "only after", "only when", "only if", "only", "cannot", "never", "not", "until", "must", "mandatory", "required", "shall", "should")
                    if re.search(rf"\b{word}\b", lowered)), "")
    specific, when = _specific_tests(sentence, at)
    focus = _focus_clause(sentence, keyword)
    if keyword and focus:
        reason = f"It says “{focus}”. The word “{keyword}” makes this a rule the system must enforce, so it needs a test."
    elif keyword:
        reason = f"The word “{keyword}” makes this a rule the system must enforce, so it needs a test."
    else:
        reason = "The document states this as how the system should behave."
    if when:
        reason += f" It applies {when}."
    condition = re.search(r"\bonly (?:after|when|if|once) ([^.;,()]+)", sentence, re.I) or re.search(r"\buntil ([^.;,()]+)", sentence, re.I)
    visibility = re.search(r"\bonly (?:see|view|show|access)\w*\s+([^.;,()]+)", sentence, re.I)
    if visibility:
        scope = visibility.group(1).strip()
        tests = [f"Should work: log in as a limited user{at} — they see {scope}.",
                 f"Should be blocked: the same user tries to open a record outside {scope} (also by direct link) — it stays hidden."]
    elif AUTOMATIC.search(sentence):
        start = re.search(r"\b(when|after|once|on|as soon as)\s+([^.;,()]+)", sentence, re.I)
        auto = PASSIVE.match(sentence)
        result = f"{_soft(auto.group('subject').strip())} {_be(auto.group('subject'))} {auto.group('outcome')}" if auto else "the result appears"
        trig = f"{start.group(1).lower()} {start.group(2).strip()}" if start else "after the step that starts it"
        tests = [f"Should work: {trig}{at} — check that {result} on its own.",
                 "Should not happen early: before that — nothing happens yet.",
                 "Should happen once: repeat the step or refresh — it does not happen twice."]
    elif condition:
        cond = condition.group(1).strip()
        gated = PASSIVE.match(sentence)
        thing = f"{_soft(gated.group('subject').strip())} {_be(gated.group('subject'))} not {gated.group('outcome')}" if gated else "nothing happens"
        tests = [f"Should not happen yet: before {cond}{at}, {thing}.", f"Should happen: once {cond} — it happens, and only once."]
    elif specific:
        tests = specific
    elif re.search(r"\b(not|never|cannot|can't)\b", lowered):
        tests = [f"Should be blocked: try to break “{focus or _short(sentence, 100)}”{at} — a clear message is shown.",
                 "Should work: the normal allowed action still works."]
    elif re.search(r"\b(must|mandatory|required|shall)\b", lowered):
        item = (re.search(r"^(?:the\s+)?([^,.;]+?)\s+(?:is|are)\s+(?:mandatory|required)\b", sentence, re.I)
                or re.search(r"(?:mandatory|required)\s+([^,.;]+)", sentence, re.I) or re.search(r"([^,.;]+?)\s+(?:must|shall)\b", sentence, re.I))
        thing = _short(item.group(1).strip(), 60) if item else "the required item"
        tests = [f"Should be blocked: leave out {thing}{at} — a clear message is shown.", f"Should work: fill in {thing} — the step completes."]
    else:
        rule = _short(sentence.rstrip(". "), 100)
        tests = [f"Should work: follow “{rule}”{at} — you get the result the document describes.", f"Should be blocked: break “{rule}” — the system stops or warns you."]
    return reason, "\n".join(tests)


def build_modules(rows: list[tuple[str, str]], headings: list[str]) -> tuple[list[Module], dict[str, str]]:
    modules: dict[str, Module] = {}
    numbers: dict[str, str] = {}
    for heading in headings:
        found = re.search(r"Module\s+(\d+)\s*:\s*(.+)", heading)
        if found:
            numbers[found.group(1)] = heading.split(" - ", 1)[0].strip()
    for text, ref in rows:
        name = _module_of(ref)
        module = modules.setdefault(name, Module(name=name, ref=ref))
        module.texts.append((text, ref))
        main, labels = _parse_row(text)
        head = main.split(" — ", 1)[0].strip().casefold() if " — " in main else ""
        if head in SECTION_LABELS:
            slot = SECTION_LABELS[head]
            if not getattr(module, slot):
                setattr(module, slot, main.split(" — ", 1)[1].strip())
                setattr(module, f"{slot}_ref", ref)
            continue
        if labels and not main:
            module.phase = module.phase or next((f"{key.title()}: {value}" for key, value in labels.items() if key.startswith("phase")), "")
            continue
        if "who" in labels and "done when" in labels:
            step_name, _, detail = main.partition(": ")
            if len(step_name) > 60:
                step_name, detail = _short(main, 60), main
            module.steps.append(Step(name=step_name.strip(), who=labels.get("who", ""), done=labels.get("done when", ""),
                                     detail=(detail or labels.get("what to enter / click", "")).strip(), ref=ref, text=text))
    result = list(modules.values())
    names = [module.name for module in result]
    for text, _ref in rows:
        for phrase, number in re.findall(r"([A-Z][A-Za-z &/-]{2,40}?)\s*\(Module (\d+)\)", text) + [(b, a) for a, b in re.findall(r"Module (\d+):\s*([A-Z][A-Za-z &/-]{2,40})", text)]:
            if number in numbers:
                continue
            match = next((name for name in names if _tokens(phrase) and _tokens(phrase) <= _tokens(name)), "")
            if match:
                numbers[number] = match
    for module in result:
        mentioned = {other for other in names if other != module.name and _tokens(other) and any(_tokens(other) <= _tokens(text.split(":", 1)[0]) for text, _ref in module.texts)}
        module.is_index = len(mentioned) >= 5
    result.sort(key=lambda module: module.is_index)
    return result, numbers


class Resolver:
    def __init__(self, modules: list[Module], numbers: dict[str, str]):
        self.names = [module.name for module in modules if not module.is_index and (module.steps or module.purpose)]
        self.numbers = numbers

    def mentioned(self, text: str, exclude: str = "") -> list[str]:
        found: list[str] = []
        for match in MODULE_REF.finditer(text):
            start, end = int(match.group(1)), int(match.group(2) or match.group(1))
            for number in range(start, min(end, start + 30) + 1):
                name = self.numbers.get(str(number))
                if name and name not in found:
                    found.append(name)
        words = _tokens(text)
        for name in found:
            words -= _tokens(name)
        for name in sorted(self.names, key=lambda value: -len(_tokens(value))):
            if name not in found and _tokens(name) and _tokens(name) <= words:
                found.append(name)
                words -= _tokens(name)
        return [name for name in found if name != exclude]

    def canonical(self, text: str) -> str:
        head = text.split(":", 1)[0]
        matches = [name for name in self.names if _tokens(name) and _tokens(name) <= _tokens(head)]
        return max(matches, key=lambda name: len(_tokens(name))) if matches else ""


def _resolve_numbers(text: str, numbers: dict[str, str]) -> str:
    return re.sub(r"\bModule\s+(\d+)\b(?!\s*[(:])", lambda match: f"{match.group(0)} ({numbers[match.group(1)]})" if match.group(1) in numbers else match.group(0), text)


class Bucket:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, title: str, description: str, ref: str, basis: str = "inferred", severity: str | None = None, *,
            evidence: str = "", reason: str = "", impact: str = "", key: str = "", compare: str = "") -> None:
        compare = compare or description
        for item in self.items:
            if (key and item.get("_key") == key) or (not key and _similar(item["_compare"], compare)):
                if ref and ref not in item["source_refs"] and len(item["source_refs"]) < 12:
                    item["source_refs"].append(ref)
                return
        self.items.append({"title": title[:200], "description": description[:4000], "source_refs": [ref] if ref else [], "basis": basis,
                           "severity": severity, "evidence": evidence[:4000] or None, "reason": reason[:2000] or None,
                           "impact": impact[:2000] or None, "_key": key, "_compare": compare})

    def export(self) -> list[dict]:
        return [{key: value for key, value in item.items() if not key.startswith("_")} for item in self.items]


def document_insights(rows: list[tuple[str, str]], headings: list[str]) -> dict[str, list[dict]]:
    modules, numbers = build_modules(rows, headings)
    resolver = Resolver(modules, numbers)
    flows, rules, dependencies, risks, questions, assumptions, gaps = (Bucket() for _ in range(7))
    all_sentences: list[tuple[str, str]] = []
    for text, ref in rows:
        main, labels = _parse_row(text)
        parts = [_body(main)] if main else []
        parts += [value for key, value in labels.items() if key not in ("who", "where")]
        all_sentences += [(sentence, ref) for part in parts or [text] for sentence in _sentences(part)]
    used_for_dependency: set[str] = set()

    def owner(main: str, module: Module) -> str:
        if module.is_index:
            return resolver.canonical(main) or module.name
        return module.name

    by_name = {module.name: module for module in modules}
    role_counts = Counter(role for module in modules if not module.is_index for step in module.steps for role in _roles(step.who))

    def best_step(module_name: str, text: str, fallback: bool = True) -> Step | None:
        module = by_name.get(module_name)
        if not module or not module.steps:
            return None
        words = _tokens(text)
        score, _order, step = max(((len(words & _tokens(f"{s.name} {s.done} {s.detail}")), -i, s) for i, s in enumerate(module.steps)), key=lambda item: (item[0], item[1]))
        return step if score or fallback else None

    def ready_state(module_name: str) -> Step | None:
        module = by_name.get(module_name)
        if not module or not module.steps:
            return None
        required = [s for s in module.steps if not re.search(r"optional|if needed|if manufacturing", s.name, re.I)] or module.steps
        return next((s for s in reversed(required) if READY.search(s.done)), required[-1])

    def step_at(module: Module, ref: str) -> Step | None:
        return next((s for s in module.steps if s.ref == ref), None)

    def outsider(roles: list[str]) -> str:
        listed = {role.casefold() for role in roles}
        return next((role for role, _count in role_counts.most_common() if role.casefold() not in listed and "admin" not in role.casefold()), "")

    for module in modules:
        if len(module.steps) < 2:
            continue
        statuses = " → ".join(f"'{s.done}'" for s in module.steps if s.done)
        decisions = [s for s in module.steps if DECISION.search(s.name)]
        first_row = re.search(r"\d+", module.steps[0].ref).group(0)
        last_row = re.search(r"\d+", module.steps[-1].ref).group(0)
        tests = [f"Run all {len(module.steps)} steps in order, each by the person named. After each step, check the status: {statuses}."]
        tests += [f"Reject or fail step {_label(s)} — the record must not become '{s.done}'." for s in decisions[:3]]
        title = f"Full journey ({len(module.steps)} steps, from {module.name})" if module.is_index else f"{module.name}: how it works ({len(module.steps)} steps)"
        description = (f"{module.purpose}\n" if module.purpose and not module.is_index else "") + _steps_list(module.steps)
        flows.add(title, description, module.steps[0].ref, "explicit", evidence=f"The step table on the {module.name} sheet, rows {first_row} to {last_row}.",
                  reason="The document lists these steps in this order, with who does each one and how it ends.",
                  impact="\n".join(tests), key=f"flow|{module.name}")
    for module in modules:
        if not module.steps and module.purpose and not module.is_index:
            flows.add(module.name, module.purpose, module.purpose_ref, "explicit", evidence=_quote(module.purpose, module.purpose_ref),
                      reason=f"The document says what {module.name} does, but does not list its steps.",
                      impact=f"Ask the team for the steps of {module.name}. Until then, test it by exploring the screens.", key=f"flow|{module.name}")

    edges: dict[tuple[str, str, str], dict] = {}

    def edge(kind: str, source: str, target: str, quote: str, ref: str, origin: str) -> None:
        key = (kind, source, target)
        if key in edges:
            if ref not in edges[key]["refs"]:
                edges[key]["refs"].append(ref)
            return
        edges[key] = {"quote": quote, "refs": [ref], "origin": origin}

    for module in modules:
        if module.before and not module.is_index and not module.before.casefold().startswith(("none", "nothing", "n/a", "not required", "available")):
            used_for_dependency.add(module.before.casefold())
            needs = resolver.mentioned(module.before, module.name)
            for need in needs or [_short(module.before, 80)]:
                edge("needs", module.name, need, module.before, module.before_ref, "Before you start")
        for text, ref in module.texts:
            main, labels = _parse_row(text)
            first = next((value for key, value in labels.items() if "first" in key or "prerequisite" in key or "depends" in key), "")
            if first and not first.casefold().startswith(("none", "nothing", "-", "n/a", "not required", "available")):
                used_for_dependency.add(first.casefold())
                target = owner(main, module)
                if target not in resolver.names:
                    continue
                for need in resolver.mentioned(first, target) or [_short(first, 80)]:
                    edge("needs", target, need, f"{main.split(':', 1)[0]} — {first}", ref, "Complete this first")
    for module in modules:
        for text, ref in module.texts:
            main, _labels = _parse_row(text)
            source = owner(main, module)
            is_after = module.after and text.startswith(("AFTER YOU FINISH", "After you finish"))
            for sentence in _sentences(_body(main)):
                if re.match(r"(?:go to|next|proceed|continue|open)\b", sentence, re.I):
                    continue
                if not (AUTOMATIC.search(sentence) or (is_after and CHANGE_VERB.search(sentence))):
                    continue
                affected = resolver.mentioned(sentence, source)
                if affected:
                    used_for_dependency.add(sentence.casefold())
                    for target in affected:
                        edge("updates", source, target, sentence, ref, "After you finish" if is_after else "automatic action")

    position = {module.name: index for index, module in enumerate(modules)}
    grouped: dict[str, dict[str, list]] = {}
    for (kind, source, target), data in edges.items():
        grouped.setdefault(source, {"needs": [], "updates": []})[kind].append((target, data))
    for source in sorted(grouped, key=lambda name: position.get(name, 999)):
        needs = sorted(grouped[source]["needs"], key=lambda pair: position.get(pair[0], 999))
        updates = sorted(grouped[source]["updates"], key=lambda pair: position.get(pair[0], 999))
        first = by_name[source].steps[0] if source in by_name and by_name[source].steps else None
        conditions, why, tests = [], [], []
        ready_list = []
        for target, data in needs:
            ready = ready_state(target) if target in resolver.names else None
            if ready:
                conditions.append(f"{target} must be done first (ends as '{ready.done}').")
                ready_list.append(target)
                why.append(f"The {source} sheet lists {target} under '{data['origin']}'.")
                use = best_step(source, f"{target} {ready.name} {ready.done}")
                if use:
                    tests.append(f"Should be blocked: {target} is not finished yet, and someone tries step {_label(use)}. Ask the team what message should appear.")
            else:
                conditions.append(f"{_short(target, 90)}.")
                why.append(f"The {source} sheet asks for this under '{data['origin']}'.")
                if first:
                    tests.append(f"Should be blocked or warn: skip “{_short(target, 70)}” and try step {_label(first)}.")
        if needs and first:
            tests.insert(0, f"Should work: with {', '.join(ready_list) or 'everything above'} done, step {_label(first)} ends as '{first.done}'.")
        for target, data in updates:
            trigger = best_step(source, data["quote"], fallback=False)
            affected = best_step(target, data["quote"], fallback=False)
            why.append(f"The {source} sheet says its result is used in {target}.")
            start = f"finish step {_label(trigger)}" if trigger else f"finish a {source} record"
            look = f"{target} (step '{affected.name}')" if affected else target
            tests.append(f"Should update {target}: {start}, then open {look} — the change shows up once. Cancel the {source} record — {target} is corrected.")
        parts = []
        if needs:
            parts.append(f"needs {', '.join(_short(t, 40) for t, _d in needs)} first")
        if updates:
            parts.append(f"feeds {', '.join(t for t, _d in updates)}")
        description = (f"Before you can use {source}:\n" + "\n".join(f"- {condition}" for condition in conditions) if conditions else "") + (f"\nWhen {source} is done, it changes {', '.join(t for t, _d in updates)}." if updates else "")
        evidence = "\n".join(dict.fromkeys(_quote(_resolve_numbers(data["quote"], numbers), data["refs"][0]) for _t, data in needs + updates))
        refs = list(dict.fromkeys(ref for _t, data in needs + updates for ref in data["refs"]))[:12]
        dependencies.add(f"{source}: {'; '.join(parts)}", description.strip(), refs[0], "explicit", evidence=evidence, reason="\n".join(why), impact="\n".join(tests), key=f"dep|{source}")
        dependencies.items[-1]["source_refs"] = refs

    for module in modules:
        for text, ref in module.texts:
            main, labels = _parse_row(text)
            where = owner(main, module)
            if module.is_index and where in resolver.names:
                continue
            context = main.split(": ", 1)[0] if ": " in main and len(main.split(": ", 1)[0]) <= 60 else where
            extra = [part for key, value in labels.items() if key not in ("who", "where", "done when") for part in _sentences(value)]
            for sentence in _sentences(_body(main)) + extra:
                lowered = sentence.casefold()
                if len(sentence.split()) < 4 or not STRONG_RULE.search(sentence):
                    continue
                if any(lowered in used or used in lowered for used in used_for_dependency):
                    continue
                body = _resolve_numbers(sentence.removeprefix(f"{context}: "), numbers)
                description = body if context.casefold() in body.casefold() else f"{context}: {body}"
                reason, impact = explain_rule(body, f"the {module.name} sheet", ref, step_at(module, ref))
                rules.add(f"{context}: {_short(body, 80)}", description, ref, "explicit", evidence=_quote(sentence, ref), reason=reason, impact=impact, compare=body)

    for module in modules:
        for text, ref in module.texts:
            main, _labels = _parse_row(text)
            where = owner(main, module)
            sheet_text = " ".join(t for t, _r in by_name[where].texts).casefold() if where in by_name else text.casefold()
            for sentence in _sentences(_body(main)):
                word = _money_word(sentence)
                if not word:
                    continue
                trigger = best_step(where, sentence, fallback=False)
                affected = resolver.mentioned(sentence, where)
                target = affected[0] if affected else where
                target_step = best_step(target, sentence, fallback=False) if affected else None
                check_at = f"{target} ('{target_step.name}')" if target_step else target
                if AUTOMATIC.search(sentence):
                    handled = re.search(r"retry|fail|error|reconcil", text, re.I)
                    verb = "checks" if re.search(r"\bcheck", sentence, re.I) else "changes"
                    reversible = any(term in sheet_text for term in FAILURE_WORDS)
                    action = f"step {_label(trigger)}" if trigger else "the step described"
                    statement = re.sub(r"\s{2,}", " ", re.sub(r"\bautomatically\b\s*|\bauto-", "", _resolve_numbers(sentence, numbers), flags=re.I)).strip(" .")
                    when = f"After step {_label(trigger)}, " if trigger else ""
                    statement = when + statement
                    if verb == "checks":
                        outcome = (f"If the check uses an old {word} figure, a record in {target} can be let through when it should be stopped, "
                                   f"or stopped when it should go through.")
                    else:
                        outcome = (f"If it runs twice, {DOUBLE.get(word, f'the {word} is counted twice')}. If it does not run" + (f", or runs before '{trigger.name}' is finished" if trigger else "")
                                   + f", {target} shows the wrong {word}.")
                    risks.add(f"{where}: the system {verb} {word} by itself" + (f" at step '{trigger.name}'" if trigger else ""),
                              f"{statement} — no person does this by hand. {outcome} Nobody types this figure, so a mistake would not be spotted straight away.",
                              ref, "inferred", "high", evidence=_quote(sentence, ref),
                              reason=(f"The document says this happens automatically" + (f" after step {_label(trigger)}" if trigger else "") + f", and it affects {word}."
                                      + ("" if handled else " It does not say what happens if it goes wrong.")),
                              impact="\n".join([
                                  f"Should allow: run {action} for a record within the {word} limit.",
                                  f"Should block: run it for a record over the {word} limit — the reason is shown.",
                                  f"Should refresh: change the {word} figure (for example after a payment) and run it again — the result changes.",
                              ]) if verb == "checks" else "\n".join([
                                  f"Should happen once: finish {action} — in {check_at}, {word} changes once, by the right amount.",
                                  f"Should not double: click twice or refresh — {word} does not change again.",
                                  f"Should undo: cancel the record — {word} goes back" + ("." if reversible else ". (The document does not say this; ask the team.)"),
                              ]), key=f"auto|{where}|{word}")
                elif TIMING.search(sentence):
                    steps = by_name[where].steps if where in by_name else []
                    gate = trigger
                    earlier = steps[: steps.index(gate)] if gate in steps else []
                    tests = []
                    if earlier:
                        tests.append("Should not change yet: after " + ", ".join(f"'{s.name}'" for s in earlier) + f" — {word} stays the same.")
                    if gate:
                        tests.append(f"Should change now: after step {_label(gate)} — {word} changes once.")
                        tests.append(f"Should stay the same: if '{gate.name}' is rejected or sent back.")
                    risks.add(f"{where}: {word} must change only at " + (f"step '{gate.name}'" if gate else "the right moment"),
                              f"The document says: {_plain(_resolve_numbers(sentence, numbers)).rstrip('.')}. "
                              + (f"If {word} changes earlier — while the record is still '{earlier[-1].done}' — {where} shows {word} for something that is not approved yet."
                                 if earlier else f"If {word} changes at the wrong moment, {where} shows a {word} figure that is not true yet."),
                              ref, "inferred", "high", evidence=_quote(sentence, ref),
                              reason="The document clearly says when this may happen (for example “only after” or “not yet”). That tells us an early change would be a real problem.",
                              impact="\n".join(tests) or f"Check {word} before and after the right moment.", key=f"timing|{where}|{word}")

    for module in modules:
        if module.is_index or not module.steps:
            continue
        sheet_text = " ".join(text for text, _ref in module.texts)
        money = _money_word(sheet_text)
        first_row = re.search(r"\d+", module.steps[0].ref).group(0)
        last_row = re.search(r"\d+", module.steps[-1].ref).group(0)
        if not any(word in sheet_text.casefold() for word in FAILURE_WORDS):
            decisions = [s for s in module.steps if DECISION.search(s.name)]
            check = next(((sentence, ref) for text, ref in module.texts for sentence in _sentences(text) if re.search(r"system checks|mandatory|must|required|cannot|only", sentence, re.I)), None)
            asks = [f"Ask the team: if step {_label(s)} is rejected, what status does the record get instead of '{s.done}'? Who is told? Can it be sent again?" for s in decisions[:3]]
            if not asks:
                asks = [f"Ask the team: what happens if step {_label(s)} gets wrong, missing or duplicate data? What message is shown?" for s in module.steps[:2]]
            if check:
                check_step = step_at(module, check[1]) or module.steps[0]
                asks.append(f"Then test it: break this rule in step {_label(check_step)} — “{_short(check[0], 100)}” — the step should stop.")
            gaps.add(f"{module.name}: what if something goes wrong?",
                     f"The document only explains the happy path for {module.name}. It never says what happens when a step is rejected or fails.",
                     module.steps[0].ref, "inferred", "high" if money else "medium",
                     evidence=f"The {module.name} sheet, rows {first_row} to {last_row}, lists only these steps:\n{_steps_list(module.steps)}",
                     reason=f"None of these {len(module.steps)} steps mention reject, cancel, fail or error."
                            + (f" But the sheet does set a rule that can be broken: “{_short(check[0], 120)}”." if check else ""),
                     impact="\n".join(asks + [f"Until the team answers, we cannot write the 'what if it fails' tests for {module.name}."]), key=f"nofail|{module.name}")
        if not module.before and module.purpose:
            first = module.steps[0]
            gaps.add(f"{module.name}: what must exist first?", f"The document does not say what must be set up before using {module.name}.",
                     module.purpose_ref, "inferred", "low", evidence=f"The {module.name} sheet has a 'What it does' row and {len(module.steps)} steps, but no 'Before you start' row.",
                     reason="Other sheets list what must exist first. This one does not, so we cannot plan its test data.",
                     impact=f"Ask the team what must exist before step {_label(first)}.\nThen try that step with each item missing — it should be blocked.", key=f"nobefore|{module.name}")
        for step in module.steps:
            if not step.who or not step.done:
                missing = "who does it" if not step.who else "how it ends"
                gaps.add(f"{module.name}: step '{step.name}' does not say {missing}", f"Step '{step.name}' does not say {missing}.", step.ref, "inferred", "medium",
                         evidence=_quote(step.text, step.ref), reason="Every other step in this table says it. This one is blank.",
                         impact=("Ask who does this step. Until then we cannot test who is allowed to do it." if not step.who
                                 else "Ask what status the record should have after this step. Until then we cannot check the result."), key=f"blank|{module.name}|{step.name}")

    term_hits: dict[str, list[tuple[str, str]]] = {}
    for sentence, ref in all_sentences:
        for match in VAGUE_THRESHOLD.finditer(sentence):
            term_hits.setdefault(match.group(1).casefold().replace(" ", "-"), []).append((sentence, ref))
    for term, hits in term_hits.items():
        if any(re.search(r"\d", sentence.replace("360", "")) for sentence, _ref in hits):
            continue
        sentence, ref = hits[0]
        home = next((module for module in modules if module.name == _module_of(ref)), None)
        where = owner(sentence, home) if home else _module_of(ref)
        step = best_step(where, sentence, fallback=False)
        refs = list(dict.fromkeys(hit_ref for _s, hit_ref in hits))
        gaps.add(f"{where}: what does '{term}' mean exactly?", f"The document uses the word '{term}' but never gives a number or rule for it.",
                 ref, "inferred", "high" if _money_word(sentence) else "medium", evidence="\n".join(_quote(s, r) for s, r in hits[:3]),
                 reason=f"'{term}' is used {'once' if len(hits) == 1 else f'{len(hits)} times'}, but never with a number or a setting, so testers cannot tell when it applies.",
                 impact=f"Ask the team: what exact value counts as '{term}'?\nThen test {('step ' + _label(step)) if step else where} with three values: just below, exactly at, and just above it.",
                 key=f"term|{term}")
        gaps.items[-1]["source_refs"] = refs[:12]

    role_count = 0
    for module in modules:
        for text, ref in module.texts:
            main, _labels = _parse_row(text)
            where = owner(main, module)
            step = step_at(module, ref)
            for sentence in _sentences(text):
                alternative = ALTERNATIVE.search(sentence)
                if not alternative:
                    continue
                options = [part.strip() for part in re.split(r"\s*/\s*|\s+or\s+", (alternative.group(1) or alternative.group(2)).strip()) if part.strip()]
                done = f"'{step.done}'" if step and step.done else "the main outcome"
                questions.add(f"{where}: what happens after {' or '.join(repr(option) for option in options)}?",
                              f"The document mentions {' / '.join(options)}" + (f" in step {_label(step)}" if step else "") + f", but only explains what happens when it goes well ({done}).",
                              ref, "inferred", evidence=_quote(sentence, ref),
                              reason="Other results are named, but the document does not say what status they lead to or what happens next.",
                              impact="\n".join([f"Ask the team about '{option}': what status does the record get? Who is told? Can it be fixed and sent again?" for option in options]
                                               + ["Each answer becomes one test."]),
                              key=f"alt|{where}|{'/'.join(options).casefold()}")
            name = main.split(":", 1)[0].strip()
            if main.casefold().split(": ", 1)[-1].startswith("optional"):
                related = best_step(where, name, fallback=False)
                questions.add(f"{where}: when is '{_short(name, 50)}' needed?", f"The document says '{name}' is optional, but not who decides or what changes without it.",
                              ref, "inferred", evidence=_quote(main, ref), reason="It is marked optional, with no rule for when to use it.",
                              impact=f"Test it twice: once with '{name}' turned on, once turned off" + (f". Both times, step {_label(related)} should still end as '{related.done}'." if related else "."),
                              key=f"optional|{resolver.canonical(name) or name}")
        if module.is_index:
            continue
        for step in module.steps:
            roles = _roles(step.who)
            if role_count < 15 and (len(roles) >= 3 or (len(roles) >= 2 and re.search(r"approv|verif|release|close", step.name, re.I))):
                role_count += 1
                other = outsider(roles)
                questions.add(f"{module.name}: who exactly can do '{step.name}'?",
                              f"The document names {step.who} for this step, but does not say if all of them have the same rights.",
                              step.ref, "inferred", evidence=_quote(step.text, step.ref),
                              reason=f"{len(roles)} different roles are listed for one step, with no rule about limits (amount, area, level).",
                              impact="\n".join([f"Log in as {role}: can they do '{step.name}'?" for role in roles]
                                               + ([f"Log in as {other} (not listed): they should be blocked."] if other else [])),
                              key=f"role|{step.name.casefold()}")

    lowered_all = " ".join(text for text, _ref in rows).casefold()
    index_names = {module.name for module in modules if module.is_index}

    def find_step(pattern: str) -> tuple[Module, Step] | None:
        for module in modules:
            if module.is_index:
                continue
            for step in module.steps:
                if re.search(pattern, step.text, re.I):
                    return module, step
        return None

    def first_quote(word: str) -> tuple[str, str]:
        ordered = sorted(all_sentences, key=lambda pair: _module_of(pair[1]) in index_names)
        return next(((sentence, ref) for sentence, ref in ordered if word in sentence.casefold()), ("", ""))

    if role_counts:
        top = ", ".join(role for role, _count in role_counts.most_common(8))
        single = next(((module, step) for module in modules if not module.is_index for step in module.steps if len(_roles(step.who)) == 1 and outsider(_roles(step.who))), None)
        assumptions.add("Each role only sees and does its own steps",
                        f"We assume roles like {top} are real login roles, and a person without the role cannot do that step.",
                        single[1].ref if single else "", "inferred",
                        evidence=f"The 'Who' column names these roles: {top}." + (f"\nFor example: {_quote(single[1].text, single[1].ref)}" if single else ""),
                        reason="The document says who does each step, but not how the system stops other people.",
                        impact=(f"Log in as {outsider(_roles(single[1].who))} and try step {_label(single[1])} in {single[0].name} — it should be blocked.\n" if single else "")
                               + "If this is wrong, all 'who can do this' tests change.", key="assume|roles")
    pair = None
    for module in modules:
        if module.is_index:
            continue
        maker = next((s for s in module.steps if re.search(r"submit|create|capture|raise", s.name, re.I)), None)
        checker = next((s for s in module.steps[module.steps.index(maker) + 1:] if re.search(r"approv|verif", s.name, re.I)), None) if maker else None
        if maker and checker:
            pair = (module, maker, checker)
            break
    if pair:
        module, maker, checker = pair
        assumptions.add("The person who sends a record cannot approve it",
                        f"In {module.name}, we assume the person who does '{maker.name}' cannot also do '{checker.name}' on the same record.",
                        checker.ref, "inferred",
                        evidence=f"{module.name} has two separate steps:\n1. {maker.name} — by {maker.who} ({_place(maker.ref)})\n2. {checker.name} — by {checker.who} ({_place(checker.ref)})",
                        reason="Sending and approving are done by different people in the document, but it never says the same person is blocked.",
                        impact=f"Log in as the person who did '{maker.name}' and try '{checker.name}' on the same record — it should be blocked.\nIf the team says this is allowed, remove this test.", key="assume|maker")
    topics = [
        (r"csv|excel|bulk upload|import", "Uploads are checked like normal entry",
         "We assume a file upload checks each row the same way the screen does, and tells you which rows failed.",
         "The document mentions uploads but not how bad rows are handled.",
         lambda label: f"In {label}, upload a file with one good row and one bad row — the good row is saved, the bad row is reported with a reason."),
        (r"\bgps\b|location", "Location can be tested",
         "We assume location (GPS) can be captured in testing, and can be faked for test runs.",
         "The document mentions location but not what happens if location is turned off.",
         lambda label: f"Do {label} with location turned off — a clear message should appear.\nDo it with a fake location — the saved location should match."),
        (r"\botp\b", "OTP can be read in testing",
         "We assume there is a test mode where OTP codes can be seen without a real SMS.",
         "The document mentions OTP but not how to test it.",
         lambda label: f"Ask the team how to get the OTP in testing. Without it, {label} cannot be automated."),
        (r"\bgst\b|\btax\b|\bvat\b", "Tax settings are ready in testing",
         "We assume tax rates and company tax details are already set up in the test system.",
         "The document mentions tax but not the tax setup.",
         lambda label: f"Run {label} for a customer in the same state and one in another state — check the tax split and total."),
        (r"bank statement|reconcil", "Bank files have one fixed format",
         "We assume the bank file upload accepts one agreed layout.",
         "The document mentions bank files but not their columns.",
         lambda label: f"Ask the team for a sample bank file. Then in {label}, upload one matching and one non-matching row and check both."),
        (r"territor|access scope|assigned (?:state|district|branch|region)", "People only see their own area",
         "We assume users only see records from the area (territory, branch or region) given to them.",
         "The document mentions areas but not what a user outside the area sees.",
         lambda label: f"Log in as a user limited to one area and try to open a record from another area (see {label}) — it should be hidden."),
        (r"expir", "Expired items cannot be used",
         "We assume items past their expiry date cannot be picked, sold or sent.",
         "The document tracks expiry dates but does not say what happens to expired items.",
         lambda label: f"In {label}, try to use an expired item — it should be left out or blocked."),
        (r"\bemail\b|\bsms\b|notif", "Messages can be checked in testing",
         "We assume emails, SMS and alerts are captured in testing so we can read them.",
         "The document mentions messages but not what they say.",
         lambda label: f"Do {label} and check one message goes to the right person with the right content."),
        (r"\btally\b|\berp\b|\bsap\b|integration|sync", "Outside systems are faked in testing",
         "We assume links to outside systems use a test copy, not the real system.",
         "The document mentions an outside system but not how it is reached in testing.",
         lambda label: f"Run {label} with the outside system switched off — a clear error should appear and nothing is half-saved."),
    ]
    for pattern, title, description, reason, test in topics:
        if not re.search(pattern, lowered_all):
            continue
        found = find_step(pattern)
        if found:
            module, step = found
            evidence, ref, label = _quote(step.text, step.ref), step.ref, f"step {_label(step)} ({module.name})"
        else:
            sentence, ref = next(((s, r) for s, r in sorted(all_sentences, key=lambda pair: _module_of(pair[1]) in index_names) if re.search(pattern, s, re.I)), ("", ""))
            evidence, label = (_quote(sentence, ref) if sentence else ""), (f"the step in {_module_of(ref)}" if ref else "that step")
        assumptions.add(title, description, ref, "inferred", evidence=evidence, reason=reason, impact=test(label) + "\nIf this is wrong, these tests change.", key=f"assume|{title}")
    ordered = next((module for module in modules if not module.is_index and len(module.steps) >= 3), None)
    if ordered:
        assumptions.add("Steps cannot be skipped", "We assume each record moves through its steps in the listed order, and no step can be skipped or undone unless the document says so.",
                        ordered.steps[0].ref, "inferred", evidence=f"For example, {ordered.name} lists:\n{_steps_list(ordered.steps)}",
                        reason="The document lists the steps in order, but never says whether one can be skipped.",
                        impact=f"In {ordered.name}, try step {_label(ordered.steps[2])} while the record is still '{ordered.steps[0].done}' — it should be blocked.\nIf skipping is allowed, this test changes.",
                        key="assume|order")

    return {"flows": flows.export(), "rules": rules.export(), "dependencies": dependencies.export(), "risks": risks.export(),
            "questions": questions.export(), "assumptions": assumptions.export(), "gaps": gaps.export()}


def document_summary(file_name: str, rows: list[tuple[str, str]], headings: list[str]) -> str | None:
    modules, _numbers = build_modules(rows, headings)
    with_steps = [module for module in modules if module.steps and not module.is_index]
    if not with_steps:
        return None
    steps = sum(len(module.steps) for module in with_steps)
    roles = Counter(role for module in with_steps for step in module.steps for role in _roles(step.who))
    phases = list(dict.fromkeys(module.phase for module in modules if module.phase))
    names = ", ".join(module.name for module in with_steps[:12]) + (f" and {len(with_steps) - 12} more" if len(with_steps) > 12 else "")
    count = "1 part" if len(with_steps) == 1 else f"{len(with_steps)} parts"
    text = (f"This document explains {count} of the system, step by step ({names}). "
            f"Together they have {steps} steps. The people who do most of the work are: {', '.join(role for role, _count in roles.most_common(8))}.")
    if phases:
        text += f" The work happens in this order: {'; '.join(phases[:6])}."
    intro = next((_body(text_value) for text_value, _ref in rows if len(text_value.split()) >= 8), "")
    return (f"{intro} {text}" if intro else text).strip()[:2000]
