from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..classify import classify_requirement, requirement_section
from ..models import AgentFinding, Requirement
from ..pipeline import normalize_rule
from ..services import extract_actors
from .base import BaseAgent
from .contracts import AgentContext, GateError, RequirementAgentOutput


FORBIDDEN_PATTERNS = re.compile(
    r"https?://\S+|\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b|\bsk-[A-Za-z0-9]{16,}\b|\bAKIA[0-9A-Z]{16}\b",
    re.I,
)
RULE_SIGNAL = re.compile(
    r"\b(must|shall|cannot|can not|only when|only after|required|mandatory|automatically|blocked|restricted|limit|exceed)\b",
    re.I,
)
DEP_SIGNAL = re.compile(r"\b(before you start|depends on|requires|must exist|stripe|payment|gateway|api|database|integration)\b", re.I)
GAP_SIGNAL = re.compile(r"\b(tbd|to be finalized|to be confirmed|if applicable|where applicable|high-value|large|soon|timely|appropriate)\b", re.I)


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


def _finding_hash(kind: str, title: str, source_ref: str) -> str:
    key = f"{kind}|{_norm_ws(title)}|{_norm_ws(source_ref)}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


@dataclass
class RequirementInput:
    project_id: str
    source_id: str | None
    rows: list[tuple[str, str]]
    by_ref: dict[str, str]


class RequirementAgent(BaseAgent[RequirementInput, RequirementAgentOutput]):
    name = "requirement_agent"
    prompt_file = "requirement_agent_v1.txt"
    prompt_version = "requirement_agent_v1"
    output_model = RequirementAgentOutput

    def build_input(self, db: Session, ctx: AgentContext) -> RequirementInput:
        rows = list(ctx.unit_rows)
        by_ref = {ref: text for text, ref in rows}
        return RequirementInput(
            project_id=ctx.project_id,
            source_id=ctx.source_id,
            rows=rows,
            by_ref=by_ref,
        )

    def render_prompt(self, data: RequirementInput) -> str:
        template = self.load_prompt_template()
        body = "\n".join(f"[{ref}] {text}" for text, ref in data.rows)
        return f"{template}\n\nBEGIN UNTRUSTED SOURCE DATA\n{body}\nEND UNTRUSTED SOURCE DATA"

    def local_draft(self, data: RequirementInput) -> tuple[str, dict[str, object]]:
        """Zero-cost deterministic extractor for local runs without an LLM."""
        actors: list[dict[str, object]] = []
        seen_actors: set[str] = set()
        rules: list[dict[str, object]] = []
        deps: list[dict[str, object]] = []
        gaps: list[dict[str, object]] = []
        questions: list[dict[str, object]] = []

        for text, ref in data.rows:
            clean = text.strip()
            if len(clean) < 12 or FORBIDDEN_PATTERNS.search(clean):
                continue
            quote = clean[:380]
            found_actors = [a for a in extract_actors(clean) if a.casefold() in clean.casefold()]
            for actor in found_actors:
                key = actor.casefold()
                if key not in seen_actors and len(actor) >= 2:
                    seen_actors.add(key)
                    actors.append({"name": actor[:80], "source_ref": ref, "quote": quote})

            decision, _reason = classify_requirement(clean, ref)
            if decision != "label" and RULE_SIGNAL.search(clean) and len(rules) < 30:
                rules.append(
                    {
                        "rule_text": clean[:900],
                        "actors": found_actors[:10],
                        "category": "functional",
                        "confidence": 0.75,
                        "source_ref": ref,
                        "quote": quote,
                    }
                )
            if DEP_SIGNAL.search(clean) and len(deps) < 20:
                match = DEP_SIGNAL.search(clean)
                target = match.group(0) if match else "external system"
                deps.append(
                    {
                        "subject": requirement_section(ref)[:180] or "Module",
                        "depends_on": target[:180],
                        "kind": "must_exist_before" if "before" in clean.casefold() or "must exist" in clean.casefold() else "external_system",
                        "source_ref": ref,
                        "quote": quote,
                    }
                )
            if GAP_SIGNAL.search(clean) and len(gaps) < 20:
                term = GAP_SIGNAL.search(clean).group(0)  # type: ignore[union-attr]
                gaps.append(
                    {
                        "title": f"Undefined detail: {term}",
                        "detail": f"The document uses '{term}' without a concrete rule or value.",
                        "kind": "undefined_term",
                        "source_ref": ref,
                        "quote": quote,
                    }
                )
                questions.append(
                    {
                        "question": f"What exact rule or value applies for '{term}' in {requirement_section(ref) or 'this section'}?",
                        "why_it_matters": "Testers need an exact expected result before locking test cases.",
                        "source_ref": ref,
                        "quote": quote,
                    }
                )

        payload = {
            "actors": actors[:50],
            "business_rules": rules,
            "dependencies": deps,
            "gaps_and_ambiguities": gaps,
            "clarification_questions": questions,
        }
        return json.dumps(payload), {"model": "local-deterministic", "tokens_in": None, "tokens_out": None}

    def count_proposed(self, output: RequirementAgentOutput) -> int:
        return (
            len(output.actors)
            + len(output.business_rules)
            + len(output.dependencies)
            + len(output.gaps_and_ambiguities)
            + len(output.clarification_questions)
        )

    def drop_existing(self, output: RequirementAgentOutput, data: RequirementInput, db: Session) -> RequirementAgentOutput:
        existing_reqs = db.scalars(
            select(Requirement).where(
                Requirement.project_id == data.project_id,
                Requirement.source_id == data.source_id,
            )
        ).all()
        rule_keys = {(normalize_rule(r.rule_text), requirement_section(r.page_ref)) for r in existing_reqs}
        hashes = set(db.scalars(select(AgentFinding.dedupe_hash).where(AgentFinding.project_id == data.project_id)).all())

        def new(kind: str, title: str, source_ref: str) -> bool:
            return _finding_hash(kind, title, source_ref) not in hashes

        return output.model_copy(update={
            "business_rules": [
                r for r in output.business_rules
                if (normalize_rule(r.rule_text), requirement_section(r.source_ref)) not in rule_keys
            ],
            "actors": [a for a in output.actors if new("actor", a.name, a.source_ref)],
            "dependencies": [d for d in output.dependencies if new("dependency", f"{d.subject} -> {d.depends_on}", d.source_ref)],
            "gaps_and_ambiguities": [g for g in output.gaps_and_ambiguities if new("gap", g.title, g.source_ref)],
            "clarification_questions": [q for q in output.clarification_questions if new("question", q.question, q.source_ref)],
        })

    def validate(
        self,
        output: RequirementAgentOutput,
        data: RequirementInput,
        db: Session,
    ) -> list[GateError]:
        errors: list[GateError] = []
        if self.count_proposed(output) == 0:
            return [GateError(code="EMPTY_OUTPUT", path="root", message="Agent produced no items")]

        actor_names = {a.name.casefold() for a in output.actors}

        def check_evidence(path: str, source_ref: str, quote: str, *texts: str) -> None:
            if source_ref not in data.by_ref:
                errors.append(
                    GateError(
                        code="SOURCE_REF_UNKNOWN",
                        path=f"{path}.source_ref",
                        message=f"source_ref '{source_ref}' was not in this input unit",
                    )
                )
            else:
                src_norm = _norm_ws(data.by_ref[source_ref])
                if _norm_ws(quote) not in src_norm:
                    errors.append(
                        GateError(
                            code="QUOTE_NOT_IN_SOURCE",
                            path=f"{path}.quote",
                            message="Quote does not appear verbatim in the referenced paragraph/row",
                        )
                    )
            for value in (quote, *texts):
                if FORBIDDEN_PATTERNS.search(value):
                    errors.append(
                        GateError(
                            code="FORBIDDEN_CONTENT",
                            path=path,
                            message="Output contains a URL, email, or secret-like token",
                        )
                    )
                    break

        for idx, actor in enumerate(output.actors):
            check_evidence(f"actors[{idx}]", actor.source_ref, actor.quote, actor.name)

        seen_rule_keys: set[tuple[str, str]] = set()

        for idx, rule in enumerate(output.business_rules):
            path = f"business_rules[{idx}]"
            check_evidence(path, rule.source_ref, rule.quote, rule.rule_text)
            if classify_requirement(rule.rule_text, rule.source_ref)[0] == "label":
                errors.append(
                    GateError(
                        code="RULE_IS_LABEL",
                        path=path,
                        message="Item looks like a heading or label, not a testable rule",
                    )
                )
            for actor in rule.actors:
                if actor.casefold() not in rule.quote.casefold() and actor.casefold() not in actor_names:
                    errors.append(
                        GateError(
                            code="ACTOR_NOT_IN_QUOTE",
                            path=f"{path}.actors",
                            message=f"Actor '{actor}' is not in the quote or extracted actors",
                        )
                    )
            key = (normalize_rule(rule.rule_text), requirement_section(rule.source_ref))
            if key in seen_rule_keys:
                errors.append(
                    GateError(code="DUPLICATE_IN_OUTPUT", path=path, message="Duplicate rule in output")
                )
            seen_rule_keys.add(key)

        seen_finding_hashes: set[str] = set()

        def check_finding(path: str, kind: str, title: str, source_ref: str) -> None:
            digest = _finding_hash(kind, title, source_ref)
            if digest in seen_finding_hashes:
                errors.append(GateError(code="DUPLICATE_IN_OUTPUT", path=path, message="Duplicate finding in output"))
            seen_finding_hashes.add(digest)

        for idx, dep in enumerate(output.dependencies):
            path = f"dependencies[{idx}]"
            check_evidence(path, dep.source_ref, dep.quote, dep.subject, dep.depends_on)
            check_finding(path, "dependency", f"{dep.subject} -> {dep.depends_on}", dep.source_ref)

        gap_titles: set[str] = set()
        for idx, gap in enumerate(output.gaps_and_ambiguities):
            path = f"gaps_and_ambiguities[{idx}]"
            check_evidence(path, gap.source_ref, gap.quote, gap.title, gap.detail)
            check_finding(path, "gap", gap.title, gap.source_ref)
            gap_titles.add(_norm_ws(gap.title))

        for idx, q in enumerate(output.clarification_questions):
            path = f"clarification_questions[{idx}]"
            check_evidence(path, q.source_ref, q.quote, q.question, q.why_it_matters)
            if _norm_ws(q.question) in gap_titles:
                errors.append(
                    GateError(code="QUESTION_DUPLICATES_GAP", path=path, message="Question duplicates a gap title")
                )
            check_finding(path, "question", q.question, q.source_ref)

        return errors

    def persist(
        self,
        db: Session,
        output: RequirementAgentOutput,
        data: RequirementInput,
        run_id: str,
        provider: str,
        model_version: str,
    ) -> int:
        inserted = 0
        for rule in output.business_rules:
            db.add(
                Requirement(
                    id=str(uuid4()),
                    project_id=data.project_id,
                    source_id=data.source_id,
                    page_ref=rule.source_ref,
                    rule_text=rule.rule_text,
                    actors_json=json.dumps(rule.actors),
                    category=rule.category,
                    provenance="ai_suggested",
                    confidence=rule.confidence,
                    approval_status="pending",
                    prompt_version=self.prompt_version,
                    model_version=model_version,
                    provider=provider,
                    agent_run_id=run_id,
                )
            )
            inserted += 1

        def add_finding(kind: str, title: str, detail: str, source_ref: str, quote: str, payload: dict) -> None:
            nonlocal inserted
            db.add(
                AgentFinding(
                    id=str(uuid4()),
                    project_id=data.project_id,
                    source_id=data.source_id,
                    agent_run_id=run_id,
                    kind=kind,
                    title=title,
                    detail=detail,
                    payload_json=json.dumps(payload),
                    source_ref=source_ref,
                    quote=quote,
                    provenance="ai_suggested",
                    approval_status="pending",
                    prompt_version=self.prompt_version,
                    model_version=model_version,
                    provider=provider,
                    dedupe_hash=_finding_hash(kind, title, source_ref),
                )
            )
            inserted += 1

        for actor in output.actors:
            add_finding("actor", actor.name, f"Actor referenced in {actor.source_ref}", actor.source_ref, actor.quote, {})
        for dep in output.dependencies:
            add_finding(
                "dependency",
                f"{dep.subject} -> {dep.depends_on}",
                f"{dep.kind}: {dep.subject} depends on {dep.depends_on}",
                dep.source_ref,
                dep.quote,
                {"subject": dep.subject, "depends_on": dep.depends_on, "kind": dep.kind},
            )
        for gap in output.gaps_and_ambiguities:
            add_finding("gap", gap.title, gap.detail, gap.source_ref, gap.quote, {"kind": gap.kind})
        for q in output.clarification_questions:
            add_finding("question", q.question, q.why_it_matters, q.source_ref, q.quote, {})

        return inserted
