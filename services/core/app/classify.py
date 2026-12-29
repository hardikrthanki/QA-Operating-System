from __future__ import annotations

import re

VERBS = re.compile(
    r"\b(must|shall|should|can|cannot|may|will|is|are|becomes|become|remains|remain|"
    r"retains|retain|restores|restore|disconnects|disconnected|logs|logged|sends|sent|"
    r"displays|displayed|calculates|calculated|activates|activated|updates|updated|"
    r"removes|removed|deletes|deleted|moves|moved|charges|charged|pays|paid|starts|"
    r"started|ends|expires|expired|prevents|prevented|allows|allowed|requires|required|"
    r"notifies|notified|keeps|kept|shows|shown|blocks|blocked|applies|applied|"
    r"enters|enter|continues|continue|begins|begin|occurs|occur|includes|include|"
    r"provides|provide|receives|receive|switches|switch|uses|use|needs|need|"
    r"do|does|follows|follow|take|takes|activate|activates|calculate|record|update)\b",
    re.IGNORECASE,
)


def classify_requirement(rule_text: str, page_ref: str | None = None) -> tuple[str, str]:
    text = re.sub(r"\s+", " ", (rule_text or "").strip())
    words = text.split()
    lowered = text.casefold()
    plain = re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", " ", text)).strip()
    plain_words = plain.split()
    if not text or not page_ref:
        return "unclear", "This line has no source reference, so it cannot be tested yet."
    if text.endswith((":", "…", "...")):
        return "label", "This line is a heading or an unfinished fragment."
    if "?" in text:
        return "unclear", "This line is a question. Answer it before turning it into a test."
    if text.startswith("(") and text.endswith(")"):
        return "unclear", "This line is a note, not a finished requirement."
    if "→" in text or "->" in text:
        return "unclear", "This looks like a plan-change path. Confirm it before testing."
    if re.match(r"^[A-Za-z][^:]{0,48}:\s+\S", text):
        return "label", "This line is a field label and value, not a behavior to test."
    if not text.endswith(".") and re.search(r"\b(notice|reminder|action required|instructions)\b", lowered):
        return "label", "This line reads like a notification title."
    has_verb = bool(VERBS.search(text))
    if re.search(r"\b(where applicable|if applicable)\b", lowered) and not has_verb:
        return "label", "This line is a field label, not a behavior to test."
    if re.search(r"\b(if required|where applicable|if applicable|to be confirmed|tbd|todo)\b", lowered):
        return "unclear", "This line depends on a decision that the document does not settle."
    if text[:1].islower():
        return "unclear", "This line looks like a fragment of a longer sentence."
    short_label = len(plain_words) < 6 and (":" in text or plain.istitle() or text.isupper() or not has_verb)
    if short_label:
        return "label", "This line looks like a heading or field label."
    if len(plain_words) < 4:
        return "label", "This line is too short to be a requirement."
    if has_verb:
        return "clear", "This line states an expected behavior and points back to the document."
    if re.match(r"^(calculate|record|update|process|confirm|verify|check|enter|select|open)\b", lowered) and len(words) >= 5:
        return "clear", "This line is a documented action with a source reference."
    if len(words) >= 8:
        return "clear", "This line is a complete documented statement with a source reference."
    return "unclear", "This line does not state a clear expected behavior."


def _has_word(blob: str, *words: str) -> bool:
    return any(re.search(rf"\b{re.escape(word)}\b", blob) for word in words)


def requirement_priority(rule_text: str) -> str:
    blob = (rule_text or "").casefold()
    if _has_word(blob, "pay", "payment", "payments", "stripe", "refund", "refunds", "invoice", "invoices", "delete", "deleted", "deletion", "access", "password", "security", "prorate", "prorated", "billing", "charge", "charged"):
        return "P1"
    if _has_word(blob, "must", "shall", "cannot", "notify", "notified", "email", "retry", "upgrade", "downgrade", "cancel", "cancelled", "canceled", "renew", "renewal", "trial"):
        return "P2"
    return "P3"


def requirement_section(page_ref: str | None) -> str:
    if page_ref and "·" in page_ref:
        return page_ref.split("·", 1)[1].strip() or "Unsorted"
    return page_ref or "Unsorted"
