"""Workbook-style test cases from one requirement sentence: a precise title, short steps, a concrete expected result.

Reads the sentence itself (condition -> outcome, actor can / cannot, limits, durations, deadlines, channels), so it
works for any uploaded document. Returns None when the sentence has no usable shape; callers then use the
generic templates.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

LEAD_COND = re.compile(r"^(?:if|when|whenever|once|upon|in case)\s+(?P<cond>[^,]{4,}?),\s*(?:then\s+)?(?P<out>.{4,})$", re.I)
TAIL_COND = re.compile(r"^(?P<out>.{4,}?)\s+(?:if|when|whenever|once|upon|in case)\s+(?P<cond>.{4,})$", re.I)
MODAL = re.compile(
    r"^(?P<actor>(?:the\s+|an?\s+|only\s+|all\s+)?[a-z][\w()-]*(?:\s+[a-z][\w()-]*){0,3}?)\s+"
    r"(?P<modal>cannot|can not|can't|can|may not|may|must not|must|should not|should|shall not|shall|"
    r"is able to|is not able to|is allowed to|is not allowed to|are able to|are not able to|are allowed to|are not allowed to)\s+(?P<act>.{3,})$",
    re.I,
)
LIMIT = re.compile(
    r"\b(?:a\s+)?(?:maximum of|max(?:imum)?|up to|limited to|no more than|at most|only)\s+(?P<n>\d+)\s+"
    r"(?P<noun>[a-z][a-z-]*(?:\s+[a-z][a-z-]*){0,2}?)(?=\s*(?:[,.;)]|\band\b|\bper\b|\ballowed\b|\bcan\b|\bmay\b|$))",
    re.I,
)
MINIMUM = re.compile(
    r"\b(?:minimum of|at least|no fewer than|no less than)\s+(?P<n>\d+)\s+"
    r"(?P<noun>[a-z][a-z-]*(?:\s+[a-z][a-z-]*){0,2}?)(?=\s*(?:[,.;)]|\band\b|\bper\b|$))",
    re.I,
)
DURATION = re.compile(r"\b(?P<n>\d+)[-\s](?P<unit>day|hour|minute|week|month|year)s?(?:\s+(?P<what>[a-z]+))?\b", re.I)
DAY_N = re.compile(r"\b(?P<unit>day|hour|week|month)\s+(?P<n>\d+)\b", re.I)
TIMEPOINT = re.compile(
    r"\b(?:on|at|before|after|by|until)\s+(?P<tp>(?:the\s+)?(?:[\w-]+\s+){0,4}?"
    r"(?:date|day|deadline|renewal|expiry|retry|period ends?|trial ends?|end of (?:the\s+)?[\w-]+(?:\s+[\w-]+)?)(?:\s+date)?)\b",
    re.I,
)
DURATION_NOUNS = {"trial", "period", "window", "grace", "retention", "subscription", "plan", "cycle", "term"}
CHANNEL = re.compile(r"\b(e-?mail|in-app notification|notification|reminder|sms|alert)s?\b", re.I)
AUX = re.compile(r"\b(is|are|was|were|will|can|may|should|must)\b", re.I)
OPENERS = re.compile(r"^(?:in all cases|in this case|in such cases|in both cases|additionally|also|however|note|otherwise|for example),\s*", re.I)
PERIOD = re.compile(r"\b(?:the\s+)?(?:configured\s+|defined\s+|allowed\s+)?(?P<p>grace period|retention period|trial period|notice period|cooling-off period|window)\b", re.I)
OBLIGATION_BE = re.compile(r"\b(must|should|shall|will)\s+be\b", re.I)
OBLIGATION_VERB = re.compile(r"\b(?:must|should|shall)\s+(?!be\b|not\b)(?P<adv>[a-z]+ly\s+)?(?P<verb>[a-z]+)\b", re.I)
LEAD_IN = re.compile(r"^(?:if|when|whenever|once|upon|in case|after|before|during|for)\b", re.I)
VERBISH = re.compile(
    r"\b(?:is|are|was|were|be|been|will|must|should|shall|can|cannot|may|has|have|does|do|did|"
    r"becomes?|remains?|starts?|ends?|includes?|receives?|applies|apply|occurs?|expires?|renews?|continues?|"
    r"retains?|takes?|sends?|shows?|displays?|requires?|allows?|gets?|stays?|keeps?|charges?|cancels?|"
    r"downgrades?|upgrades?|exceeds?|switch(?:es)?|requests?|loses?|gains?|contains?|lists?)\b|\b[a-z]{3,}ed\b",
    re.I,
)
STATE_WORDS = re.compile(r"\b(exists?|is|are|has|have|remains?|stays?)\b", re.I)

# First matching swap wins; specific phrases before single words.
SWAPS = (
    (r"\bno valid\b", "a valid"), (r"\bdoes not\b", "does"), (r"\bdoesn't\b", "does"), (r"\bis not\b", "is"),
    (r"\bare not\b", "are"), (r"\bhas not\b", "has"), (r"\bhave not\b", "have"), (r"\bcannot\b", "can"),
    (r"\bwithout\b", "with"), (r"\bfails\b", "succeeds"), (r"\bfailed\b", "successful"), (r"\bdeclined\b", "approved"),
    (r"\binvalid\b", "valid"), (r"\bexpired\b", "active"), (r"\bunpaid\b", "paid"), (r"\bmissing\b", "present"),
    (r"\bno\b", "a"), (r"\bnot\s+", ""),
)
PRIVILEGED = re.compile(r"\b(admin|administrator|manager|owner|support agent|supervisor)s?\b", re.I)


@dataclass
class Shape:
    text: str
    cond: str | None = None
    out: str | None = None
    actor: str | None = None
    modal: str | None = None
    act: str | None = None
    limits: list[tuple[int, str]] = field(default_factory=list)
    minimums: list[tuple[int, str]] = field(default_factory=list)
    durations: list[tuple[int, str, str]] = field(default_factory=list)
    day_marks: list[tuple[int, str]] = field(default_factory=list)
    timepoint: str | None = None
    channel: str | None = None

    @property
    def privileged(self) -> bool:
        return bool(PRIVILEGED.search(self.actor or ""))

    @property
    def logs(self) -> bool:
        return bool(re.search(r"\b(log|logs|logged|logging|audit|recorded)\b", self.text, re.I))

    @property
    def can(self) -> bool:
        return bool(self.modal) and not re.search(r"not|n't", self.modal or "") and self.modal.lower().split()[0] in {"can", "may", "is", "are"}

    @property
    def cannot(self) -> bool:
        return bool(self.modal) and bool(re.search(r"cannot|can not|can't|may not|must not|should not|shall not|not able|not allowed", self.modal or "", re.I))


def clean(rule: str) -> str:
    return re.sub(r"\s+", " ", (rule or "").strip()).rstrip(" .;:")


def lc(text: str) -> str:
    if text and text[0].isupper() and not (len(text) > 1 and text[1].isupper()):
        return text[0].lower() + text[1:]
    return text


def cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def sentence(text: str) -> str:
    text = cap(text.strip())
    return text if text.endswith((".", "!", "?")) else f"{text}."


def statement(rule: str) -> str:
    """The rule as a checkable statement: 'events must be logged' -> 'events are logged'."""
    text = clean(rule)
    text = re.sub(r"^(?:verify\s+(?:that\s+)?)", "", text, flags=re.I)
    text = cap(OPENERS.sub("", text))

    def plural_subject(at: int) -> bool:
        before = text[:at].rstrip().split()
        return bool(before) and before[-1].casefold().endswith("s") and not before[-1].casefold().endswith("ss")

    def be(match: re.Match) -> str:
        return "are" if plural_subject(match.start()) else "is"

    def verb(match: re.Match) -> str:
        word, adverb = match.group("verb"), match.group("adv") or ""
        if plural_subject(match.start()):
            return adverb + word
        if word.casefold() == "have":
            return adverb + "has"
        return adverb + word + ("es" if re.search(r"(s|sh|ch|x|z|o)$", word, re.I) else "s")

    return OBLIGATION_VERB.sub(verb, OBLIGATION_BE.sub(be, text))


def is_fragment(rule: str) -> bool:
    """A bullet or heading-like line with no statement of its own, e.g. 'Summary of Data Impact' or 'Upon conversion to the Free Plan'."""
    text = statement(rule)
    if LEAD_IN.match(text) and not LEAD_COND.match(text) and not AUX.search(text):
        return True
    return not VERBISH.search(re.sub(r"\([^)]*\)", "", text))


def invert(cond: str) -> str | None:
    for pattern, replacement in SWAPS:
        changed, count = re.subn(pattern, replacement, cond, count=1, flags=re.I)
        if count:
            return re.sub(r"\s+", " ", changed).strip()
    return negate(cond)


PRESENT_VERB = re.compile(r"^(?P<subj>(?:\S+\s+){0,5}?\S+)\s+(?P<verb>[a-z]{3,}?)(?P<suffix>es|s)\b(?P<rest>.*)$")
ONLY = re.compile(r"^(?P<out>.{4,}?)\s+only\s+(?P<conn>after|when|if|once)\s+(?P<cond>.{3,})$", re.I)


PLURAL_VERB = re.compile(
    r"^(?P<subj>.+?s)\s+(?P<verb>become|remain|stay|start|end|receive|get|lose|keep|include|continue|expire|renew|apply|show|appear|move|change)\b(?P<rest>.*)$",
    re.I,
)


def negate(clause: str) -> str | None:
    if re.match(r"^no\s+", clause, re.I):
        return re.sub(r"^no\s+", "a ", clause, count=1, flags=re.I)
    match = AUX.search(clause)
    plural = PLURAL_VERB.match(clause)
    if plural and (not match or match.start() > plural.start("verb")):
        return f"{plural.group('subj')} do not {plural.group('verb')}{plural.group('rest')}"
    if not match or match.start() > 60:
        verb = PRESENT_VERB.match(clause)
        if verb and not verb.group("verb").endswith("s"):
            base = verb.group("verb") + ("e" if verb.group("suffix") == "es" and not re.search(r"(sh|ch|x|z|o)$", verb.group("verb")) else "")
            if verb.group("suffix") == "es" and re.search(r"(sh|ch|x|z|o)$", verb.group("verb")):
                base = verb.group("verb")
            return f"{verb.group('subj')} does not {base}{verb.group('rest')}"
        return None
    if re.match(r"\s+not\b", clause[match.end():], re.I):
        return None
    word = match.group(1)
    if word.casefold() == "can":
        return clause[: match.start()] + "cannot" + clause[match.end():]
    return clause[: match.end()] + " not" + clause[match.end():]


def _noun(actor: str) -> str:
    words = lc(re.sub(r"^(?:the|an?|only|all)\s+", "", actor.strip(), flags=re.I))
    return re.sub(r"s$", "", words) if words.casefold().endswith("s") and not words.casefold().endswith("ss") else words


def _without_timepoint(text: str, point: str) -> str:
    return re.sub(rf"\s*\b(?:on|at|before|after|by|until)\s+{re.escape(point)}\b", "", text, flags=re.I).strip()


def parse(rule: str) -> Shape:
    text = statement(rule)
    shape = Shape(text=text)
    match = LEAD_COND.match(text) or TAIL_COND.match(text)
    if match:
        shape.cond = match.group("cond").strip(" ,")
        shape.out = match.group("out").strip(" ,")
    modal = MODAL.match(shape.out or text)
    if modal and not modal.group("act").casefold().startswith("be "):
        actor = modal.group("actor").strip()
        if len(actor.split()) <= 4:
            shape.actor, shape.modal, shape.act = actor, modal.group("modal"), modal.group("act").strip()
    shape.limits = [(int(m.group("n")), m.group("noun").strip()) for m in LIMIT.finditer(text)][:2]
    shape.minimums = [(int(m.group("n")), m.group("noun").strip()) for m in MINIMUM.finditer(text)][:2]
    shape.durations = [
        (int(m.group("n")), m.group("unit").lower(), (m.group("what") or "").lower() if (m.group("what") or "").lower() in DURATION_NOUNS else "period")
        for m in DURATION.finditer(text)
    ][:1]
    shape.day_marks = [(int(m.group("n")), m.group("unit").lower()) for m in DAY_N.finditer(text)][:1]
    point = TIMEPOINT.search(shape.cond or text)
    shape.timepoint = point.group("tp").strip() if point else None
    channel = CHANNEL.search(shape.out or text)
    shape.channel = channel.group(0).lower() if channel else None
    return shape


def _trigger(shape: Shape) -> tuple[str, str] | None:
    if shape.timepoint:
        return (f"Let {lc(shape.timepoint)} pass (advance the test clock if the environment allows it).", "The system processes the event.")
    if shape.cond and not STATE_WORDS.search(shape.cond):
        return (sentence(shape.cond), "The action is accepted by the application.")
    return None


def _check(expected: str) -> tuple[str, str]:
    return ("Check the account, the screen and the saved data.", sentence(expected))


def _negative_outcome(shape: Shape) -> str:
    out = shape.out or shape.text
    return negate(out) or f"{out} does not happen"


def _section(page_ref: str | None) -> str | None:
    if page_ref and "·" in page_ref:
        return page_ref.split("·", 1)[1].strip() or None
    return None


def write(scenario: str, rule: str, page_ref: str | None = None) -> dict | None:
    """Title, steps [(action, expected)] and a precondition for one testing type, or None for the generic template."""
    shape = parse(rule)
    text = shape.text
    noun = _noun(shape.actor) if shape.actor else "user"
    section = _section(page_ref)
    where = f"the {section} section" if section else "the document"

    if scenario == "positive" and is_fragment(rule):
        if LEAD_IN.match(text):
            return {
                "title": f"Verify what happens {lc(text)}",
                "steps": [
                    (f"Set up a test account and make this happen: {lc(text)}.", "The event is processed."),
                    ("Check the account, the screen and any message sent.", f"Every outcome listed under it in {where} applies."),
                ],
                "given": "Test account in a valid state.",
            }
        return {
            "title": f"Verify {section} includes {lc(text)}" if section else f"Verify {lc(text)} is provided",
            "steps": [
                (f"Open the {section} screen or message." if section else "Open the screen or message this belongs to.", "It is shown."),
                (f"Find: {text}.", f"It is present, complete and matches {where}."),
            ],
            "given": "Test account in a state where this content is shown.",
        }

    if scenario == "positive":
        if shape.cond and shape.out:
            steps = [(f"Set up a test account where {lc(shape.cond)}.", "The account is in the required state.")]
            trigger = _trigger(shape)
            if trigger:
                steps.append(trigger)
            steps.append(_check(shape.out))
            return {"title": f"Verify {lc(shape.out)} when {lc(shape.cond)}", "steps": steps, "given": f"Test account where {lc(shape.cond)}."}
        if shape.actor and shape.cannot:
            return {
                "title": f"Verify {lc(shape.actor)} cannot {shape.act}",
                "steps": [
                    (f"Sign in as a test {noun}.", f"The {noun} is signed in."),
                    (f"Try to {lc(shape.act)}.", "The action is blocked and a clear message explains why."),
                    ("Check the saved data.", "Nothing was changed."),
                ],
                "given": f"Test {noun} account.",
            }
        if shape.actor and shape.act:
            verb = "can" if shape.can else lc(shape.modal or "can")
            return {
                "title": f"Verify {lc(shape.actor)} {verb} {shape.act}",
                "steps": [
                    (f"Sign in as a test {noun}.", f"The {noun} is signed in."),
                    (sentence(shape.act), "The action completes without errors."),
                    _check(f"{shape.actor} {verb} {shape.act}"),
                ],
                "given": f"Test {noun} account in a valid state.",
            }
        if shape.channel:
            return write("notification", rule, page_ref)
        if shape.logs:
            return write("audit_logging", rule, page_ref)
        if shape.limits:
            label = " and ".join(f"{count} {thing}" for count, thing in shape.limits)
            return {
                "title": f"Verify {lc(text)}",
                "steps": [
                    (f"Add the allowed number: {label}.", "All are accepted and shown on the account."),
                    ("Use the added items in the normal flow.", "They work without errors."),
                ],
                "given": "Test account with none of these items added yet.",
            }
        return None

    if scenario == "negative":
        only = ONLY.match(text)
        if only:
            out, cond = only.group("out").strip(" ,"), only.group("cond").strip(" ,")
            missing = "before" if only.group("conn").lower() in {"after", "once"} else "unless"
            blocked = negate(out) or f"{out} does not happen"
            return {
                "title": f"Verify {lc(blocked)} {missing} {lc(cond)}",
                "steps": [
                    (f"Set up a test account and stop short of this: {lc(cond)} (for example use a declined test card or leave it unfinished).", "The account is in that state."),
                    ("Try to continue in the application.", "The application does not move on and explains what is missing."),
                    _check(blocked),
                ],
                "given": f"Test account where this has not happened yet: {lc(cond)}.",
            }
        if shape.privileged and not shape.cond:
            return None
        if shape.cond and shape.out:
            inverse = invert(shape.cond)
            outcome = _negative_outcome(shape)
            title_when = f"when {lc(inverse)}" if inverse else f"when this is not true: {lc(shape.cond)}"
            setup = f"Set up a test account where {lc(inverse)}." if inverse else f"Set up a test account where this is not true: {lc(shape.cond)}."
            steps = [(setup, "The account is in the required state.")]
            trigger = _trigger(shape)
            if trigger:
                steps.append(trigger)
            steps.append(_check(outcome))
            return {"title": f"Verify {lc(outcome)} {title_when}", "steps": steps, "given": setup.replace("Set up a test account", "Test account").rstrip(".") + "."}
        if shape.actor and shape.cannot:
            return {
                "title": f"Verify {lc(shape.actor)} still cannot {shape.act} by retrying or changing the request",
                "steps": [
                    (f"Sign in as a test {noun}.", f"The {noun} is signed in."),
                    (f"Try to {lc(shape.act)} again with changed values or a direct link.", "The action is still blocked."),
                    ("Check the saved data.", "Nothing was changed."),
                ],
                "given": f"Test {noun} account.",
            }
        if shape.actor and shape.act:
            return {
                "title": f"Verify an ineligible {noun} cannot {shape.act}",
                "steps": [
                    (f"Sign in as a test {noun} who does not meet the conditions (wrong plan or role, or already used it).", f"The {noun} is signed in."),
                    (f"Try to {lc(shape.act)}.", "The action is blocked and a clear message explains why."),
                    ("Check the saved data.", "Nothing was changed."),
                ],
                "given": f"Test {noun} account that does not meet the conditions.",
            }
        return None

    if scenario == "boundary":
        if shape.limits:
            steps = []
            for count, thing in shape.limits:
                steps.append((f"Add {count} {thing}.", f"The {thing} is accepted." if count == 1 else f"All {count} {thing} are accepted."))
                steps.append((f"Try to add one more ({count + 1}).", "It is blocked and a clear message explains the limit."))
            label = " and ".join(f"{count} {thing}" for count, thing in shape.limits)
            return {"title": f"Verify the limit of {label}", "steps": steps, "given": "Test account with none of these items added yet."}
        if shape.minimums:
            count, thing = shape.minimums[0]
            return {
                "title": f"Verify the minimum of {count} {thing}",
                "steps": [
                    (f"Try with {count - 1} {thing}.", "It is rejected and a clear message explains the minimum."),
                    (f"Try with exactly {count} {thing}.", "It is accepted."),
                ],
                "given": "Test account in a valid state.",
            }
        if shape.durations:
            count, unit, what = shape.durations[0]
            after = sentence(shape.out) if shape.out else f"The {what} has ended and the documented change applies."
            return {
                "title": f"Verify the {count}-{unit} {what} ends exactly after {unit} {count}",
                "steps": [
                    (f"Check the account on {unit} {count}, the last {unit} of the {what}.", f"Still inside the {what}; nothing has changed yet."),
                    (f"Check the account on {unit} {count + 1}.", after),
                ],
                "given": f"Test account whose {what} dates can be advanced or set.",
            }
        if shape.day_marks:
            count, unit = shape.day_marks[0]
            return {
                "title": f"Verify this happens on {unit} {count}, not before or after",
                "steps": [
                    (f"Check on {unit} {count - 1}.", "It has not happened yet."),
                    (f"Check on {unit} {count}.", sentence(text)),
                    (f"Check on {unit} {count + 1}.", "It does not happen a second time."),
                ],
                "given": f"Test account whose dates can be advanced to {unit} {count}.",
            }
        return None

    if scenario == "notification" and shape.channel:
        channel = shape.channel
        title = f"Verify the {channel} is sent when {lc(shape.cond)}" if shape.cond else f"Verify {lc(text)}"
        trigger = _trigger(shape) or (f"Trigger the event that sends the {channel}.", "The event is processed.")
        return {
            "title": title,
            "steps": [
                trigger,
                ("Open the test mailbox and the in-app notifications.", f"The {channel} arrives once, at the documented time."),
                ("Read the message.", "It shows the correct account, plan, amount and dates, and its links work."),
            ],
            "given": "Test account with a mailbox you can read (for example a qa+ alias).",
        }

    if scenario == "audit_logging":
        event = lc(shape.cond or shape.act or text)
        title = f"Verify {lc(text)}" if re.search(r"\b(log|logged|audit|recorded)\b", text, re.I) else f"Verify the audit log records: {event}"
        return {
            "title": title,
            "steps": [
                (f"Trigger the event once successfully and once with a failure: {event}.", "Both attempts are processed."),
                ("Open the audit log or activity history.", "Each attempt has its own entry with user, time, event and result."),
                ("Try to edit or delete an entry as a normal user.", "Log entries cannot be changed."),
            ],
            "given": "Access to the audit log in the test environment.",
        }

    if scenario == "concurrency":
        action = lc(shape.act or shape.cond or text)
        return {
            "title": f"Verify doing this from two sessions at once creates only one result: {action}",
            "steps": [
                ("Open the same test account in two browser tabs.", "Both tabs show the same starting state."),
                (f"In both tabs, at the same time: {action}.", "One request succeeds; the other is rejected or ignored."),
                ("Check records, invoices and charges.", "Only one record, invoice or charge exists."),
            ],
            "given": "One test account open in two browser tabs.",
        }

    period = PERIOD.search(text)
    if scenario == "edge_case" and period and shape.out and not shape.timepoint:
        name = period.group("p").lower()
        not_yet = negate(shape.out) or "nothing has changed yet"
        steps = [(f"Set up a test account where {lc(shape.cond)}.", "The account is in the required state.")] if shape.cond else []
        steps += [
            (f"Check the account on the last day of the {name}.", sentence(not_yet)),
            (f"Check the account just after the {name} ends.", sentence(shape.out)),
        ]
        return {
            "title": f"Verify {lc(shape.out)} only after the {name} ends",
            "steps": steps,
            "given": f"Test account whose {name} dates can be advanced or set.",
        }

    if scenario == "edge_case" and shape.timepoint:
        point = lc(shape.timepoint)
        if shape.cond:
            inverse = invert(shape.cond)
            change = lc(_without_timepoint(inverse, shape.timepoint)) if inverse else "the condition no longer applies"
            change = re.sub(r"\bexists?\b", "is added", change)
            added = re.match(r"^(?P<thing>.+?) is added$", change)
            action = f"Just before {point}, add {added.group('thing')}." if added else f"Just before {point}, change the account so {change}."
            return {
                "title": f"Verify the result when {change} just before {point}",
                "steps": [
                    (f"Set up a test account where {lc(shape.cond)}.", "The account is in the required state."),
                    (action, "The change is saved."),
                    (f"Let {point} pass and check the account.", sentence(f"{_negative_outcome(shape)}; the latest state is used")),
                ],
                "given": f"Test account where {lc(shape.cond)}, close to {point}.",
            }
        return {
            "title": f"Verify {lc(text)} right at {point}",
            "steps": [
                (f"Perform the action just before {point}.", "The result follows the rule for before the deadline."),
                (f"Perform the same action just after {point}.", "The result follows the rule for after the deadline."),
            ],
            "given": f"Test account close to {point}.",
        }

    if scenario == "security":
        action = lc(shape.act or shape.cond or "open this feature")
        privileged = PRIVILEGED.search(shape.actor or "")
        who = f"a user without {_noun(shape.actor or '')} rights" if privileged else "another user or a signed-out visitor"
        return {
            "title": f"Verify {who} cannot {action}",
            "steps": [
                (f"Sign out and try to {action}.", "The request is refused or sent to sign-in."),
                (f"Sign in as {'a standard test user' if privileged else 'a different test account'} and try again.", "The request is refused; no protected data is shown."),
            ],
            "given": "Two test accounts and a signed-out browser session.",
        }

    if scenario == "logic":
        action = lc(shape.act or shape.cond or text)
        return {
            "title": f"Verify repeating the action does not duplicate the result: {action}",
            "steps": [
                (sentence(action), "The first attempt follows the rule."),
                ("Repeat the same action straight away.", "The second attempt is rejected or treated as already done."),
                ("Check records and charges.", "There is no duplicate record, charge or access change."),
            ],
            "given": "Test account in a valid state, with current records noted.",
        }

    return None
