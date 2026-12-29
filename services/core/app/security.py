from __future__ import annotations

import re

SECURITY_CATEGORIES: dict[str, dict] = {
    "security": {
        "label": "Access control",
        "owasp": "A01:2021 Broken Access Control",
        "code": "SEC",
        "triggers": (),
    },
    "security_abuse": {
        "label": "Business logic abuse",
        "owasp": "A04:2021 Insecure Design",
        "code": "SAB",
        "triggers": ("refund", "refunds", "discount", "coupon", "promo", "trial", "free", "price", "amount", "credit", "credits", "prorate", "proration", "upgrade", "downgrade", "quota"),
    },
    "security_data": {
        "label": "Sensitive data exposure",
        "owasp": "A02:2021 Cryptographic Failures",
        "code": "SDA",
        "triggers": ("personal", "pii", "card", "bank", "address", "phone", "birth", "password", "passwords", "retention", "retain", "retained", "deletion", "export", "privacy", "gdpr", "fingerprint", "identifier"),
    },
    "security_auth": {
        "label": "Authentication and session",
        "owasp": "A07:2021 Identification and Authentication Failures",
        "code": "SAU",
        "triggers": ("login", "log in", "sign in", "sign-in", "password", "session", "sessions", "token", "otp", "two-factor", "2fa", "logout", "sign out", "verification", "verify", "reset"),
    },
    "security_integration": {
        "label": "Integrations and webhooks",
        "owasp": "A08:2021 Software and Data Integrity Failures",
        "code": "SIT",
        "triggers": ("webhook", "webhooks", "callback", "stripe", "api", "integration", "broker", "third-party", "third party", "sync", "provider"),
    },
    "security_input": {
        "label": "Input validation and injection",
        "owasp": "A03:2021 Injection",
        "code": "SIN",
        "triggers": ("enter", "enters", "input", "form", "field", "fields", "search", "upload", "uploads", "comment", "comments", "import", "query", "filter"),
    },
    "security_rate": {
        "label": "Brute force and rate limiting",
        "owasp": "A07:2021 Identification and Authentication Failures",
        "code": "SRL",
        "triggers": ("attempt", "attempts", "retry", "retries", "otp", "resend", "lockout", "locked", "throttle", "rate limit"),
    },
    "security_audit": {
        "label": "Audit logging",
        "owasp": "A09:2021 Security Logging and Monitoring Failures",
        "code": "SAD",
        "triggers": ("audit", "logged", "logging", "log", "logs", "history", "monitor", "monitoring", "alert", "alerts"),
    },
}

EXTRA_SECURITY_TYPES = tuple(name for name in SECURITY_CATEGORIES if name != "security")
MAX_EXTRA_PER_REQUIREMENT = 2


def is_security_type(scenario: str) -> bool:
    return scenario in SECURITY_CATEGORIES


def security_meta(scenario: str) -> dict | None:
    meta = SECURITY_CATEGORIES.get(scenario)
    if not meta:
        return None
    return {"category": scenario, "label": meta["label"], "owasp": meta["owasp"]}


def _hits(blob: str, words: tuple[str, ...]) -> int:
    return sum(1 for word in words if re.search(rf"\b{re.escape(word)}\b", blob))


def security_categories(rule_text: str, page_ref: str | None = None) -> list[str]:
    """Extra OWASP categories for a requirement, strongest matches first."""
    rule = (rule_text or "").casefold()
    context = f"{rule} {(page_ref or '').casefold()}"
    scored = []
    for order, name in enumerate(EXTRA_SECURITY_TYPES):
        rule_hits = _hits(rule, SECURITY_CATEGORIES[name]["triggers"])
        if not rule_hits and not _hits(context, SECURITY_CATEGORIES[name]["triggers"]):
            continue
        scored.append((-rule_hits, order, name))
    return [name for *_, name in sorted(scored)[:MAX_EXTRA_PER_REQUIREMENT]]


def catalog_entry(scenario: str, original: str) -> tuple[str, list[str], str]:
    label = SECURITY_CATEGORIES[scenario]["label"].lower()
    return (
        f"Verify {label} protection for: {original[:1].lower() + original[1:]}",
        ["Open the application", "Attempt the documented action as an attacker would", "Review the blocked result"],
        "The attack is blocked and no protected data or state is changed.",
    )


def security_test_data(scenario: str) -> str:
    return {
        "security_abuse": "Tampered price, amount, or plan values and a second attempt at the same benefit.",
        "security_data": "A record with personal or payment data and a second account that must not see it.",
        "security_auth": "A valid account, a wrong password, and a session token saved before sign-out.",
        "security_integration": "A callback with a bad signature, a replayed callback, and an unavailable provider.",
        "security_input": "<script>alert(1)</script>, ' OR '1'='1, a 5,000-character value, and an empty value.",
        "security_rate": "20 rapid attempts from the same account and from the same device.",
        "security_audit": "One successful and one failed attempt by a known test user.",
    }.get(scenario, "Valid input that satisfies this rule.")


def security_steps(scenario: str, step, short: str, ref: str) -> list[dict]:
    if scenario == "security_abuse":
        return [
            step(f"Change the price, amount, plan, or quantity in the request for '{short}' before it is sent (browser dev tools or a proxy).", "The server recalculates the value and rejects the tampered request."),
            step("Try to get the same benefit again: same account, a new email, and the same card or device.", f"The benefit is granted only as often as {ref} allows."),
            step("Submit the same action from two tabs at the same moment.", "Only one result is applied; there is no double credit, refund, or charge."),
        ]
    if scenario == "security_data":
        return [
            step(f"Complete '{short}' and inspect the screen, page source, and network responses.", "Card numbers, passwords, and personal data are masked or absent."),
            step("Check emails, exports, error messages, and logs produced by the action.", "No sensitive value appears in plain text."),
            step("Open the same record from a second account, then after a deletion request.", f"The data is hidden or removed as {ref} requires."),
        ]
    if scenario == "security_auth":
        return [
            step("Sign in with a wrong password, then with an unknown account.", "Both errors read the same and do not reveal whether the account exists."),
            step(f"Sign out, then replay the saved session token against '{short}'.", "The old session is rejected and the user is asked to sign in."),
            step("Change the password or reset it, then use a session opened before the change.", "Sessions opened before the change no longer work."),
        ]
    if scenario == "security_integration":
        return [
            step(f"Send the provider callback for '{short}' with an invalid signature.", "The callback is rejected and no account state changes."),
            step("Send the same valid callback twice.", "The event is processed once; there is no duplicate change."),
            step("Make the provider unavailable or slow, then retry the action.", "The system fails safely and does not grant access or charge incorrectly."),
        ]
    if scenario == "security_input":
        return [
            step(f"Enter <script>alert(1)</script> into each text field used by '{short}' and submit.", "The value is rejected or shown as plain text; no script runs."),
            step("Enter ' OR '1'='1 and a 5,000-character value, then submit.", "The request is rejected or handled safely; no database or stack error is shown."),
            step("Remove a required field or change its type in the request (browser dev tools), then send it.", "Server-side validation rejects it; the app does not rely on browser-only checks."),
        ]
    if scenario == "security_rate":
        return [
            step(f"Repeat '{short}' 20 times within one minute.", "Requests are slowed, throttled, or locked after the documented limit."),
            step("Wait for the cooldown, then try once more.", "Normal use resumes unless the document says the lock is permanent."),
            step("Check the account notifications or logs for the blocked attempts.", "The repeated attempts are recorded."),
        ]
    if scenario == "security_audit":
        return [
            step(f"Perform '{short}' once successfully and once with a failure.", "Both attempts are recorded with who, what, and when."),
            step("Open the audit or log entry.", "The entry contains no password, card number, or token."),
            step("Try to edit or delete the entry as a normal user.", "Normal users cannot change or remove log entries."),
        ]
    return []
