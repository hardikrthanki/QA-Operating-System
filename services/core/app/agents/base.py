from __future__ import annotations

import hashlib
import json
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar, Generic, Protocol, TypeVar
from uuid import uuid4

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ..ai_adapters import complete
from ..audit import record_event
from ..config import PROJECTS_ROOT
from ..models import AgentFinding, AgentRun, BusinessRule, Requirement, TestCase
from ..paths import sha256_bytes, write_immutable
from .contracts import AgentContext, AgentRunResult, GateError


InT = TypeVar("InT")
OutT = TypeVar("OutT", bound=BaseModel)


class AdapterCall(Protocol):
    def __call__(self, provider: str, prompt: str) -> tuple[str, dict[str, object]]: ...


def _schema_errors(exc: ValidationError) -> list[GateError]:
    errors: list[GateError] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ())) or "root"
        errors.append(
            GateError(
                code="SCHEMA_INVALID",
                path=loc,
                message=str(err.get("msg", "Invalid output schema")),
            )
        )
    return errors


def _assert_only_pending(db: Session) -> None:
    """Hard runtime guard: agents may never insert approved/confirmed rows."""
    for obj in list(db.new):
        if isinstance(obj, (Requirement, BusinessRule, AgentFinding)):
            if obj.approval_status != "pending" or obj.provenance != "ai_suggested":
                raise RuntimeError("Agent attempted to write non-pending or non-ai_suggested row")
        elif isinstance(obj, TestCase):
            if obj.approval_status != "pending":
                raise RuntimeError("Agent attempted to write non-pending test case")


def _store_raw_evidence(project_id: str, raw: str) -> str:
    raw_bytes = raw.encode("utf-8")
    raw_hash = sha256_bytes(raw_bytes)
    evidence_dir = (PROJECTS_ROOT / project_id / "evidence").resolve()
    evidence_dir.mkdir(parents=True, exist_ok=True)
    raw_path = (evidence_dir / f"agent-{uuid4()}.json").resolve()
    if not raw_path.is_relative_to(evidence_dir):
        raise ValueError("Invalid agent evidence path")
    write_immutable(raw_path, raw_bytes)
    return f"{raw_hash}:{raw_path.name}"


class BaseAgent(ABC, Generic[InT, OutT]):
    name: ClassVar[str]
    prompt_file: ClassVar[str]
    prompt_version: ClassVar[str]
    output_model: ClassVar[type[BaseModel]]

    def load_prompt_template(self) -> str:
        prompt_path = Path(__file__).resolve().parents[2] / "prompts" / self.prompt_file
        return prompt_path.read_text(encoding="utf-8")

    @abstractmethod
    def build_input(self, db: Session, ctx: AgentContext) -> InT:
        """Read-only input builder from SQLite."""

    @abstractmethod
    def render_prompt(self, data: InT) -> str:
        """Render prompt with untrusted source data fence."""

    def local_draft(self, data: InT) -> tuple[str, dict[str, object]]:
        """Zero-cost deterministic local draft used when provider == 'local'."""
        raise NotImplementedError("This agent does not implement a local deterministic draft")

    @abstractmethod
    def count_proposed(self, output: OutT) -> int:
        """Count total proposed items in validated output."""

    @abstractmethod
    def validate(self, output: OutT, data: InT, db: Session) -> list[GateError]:
        """Deterministic validation gate. Return empty list to pass."""

    def drop_existing(self, output: OutT, data: InT, db: Session) -> OutT:
        """Remove items already saved by an earlier run, so a rerun only adds what is new."""
        return output

    @abstractmethod
    def persist(
        self,
        db: Session,
        output: OutT,
        data: InT,
        run_id: str,
        provider: str,
        model_version: str,
    ) -> int:
        """Insert pending ai_suggested rows only. Return inserted count."""


def run_agent(
    agent: BaseAgent[InT, OutT],
    db: Session,
    ctx: AgentContext,
    call: AdapterCall = complete,
) -> AgentRunResult:
    started = time.perf_counter()
    run_id = str(uuid4())
    data = agent.build_input(db, ctx)
    prompt = agent.render_prompt(data)
    input_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()

    raw = ""
    meta: dict[str, object] = {}
    outcome: str = "rejected"
    errors: list[GateError] = []
    items_proposed = 0
    items_inserted = 0

    # Exactly one AI call per invocation; at most one retry on transport/timeout errors.
    transport_error: Exception | None = None
    for attempt in range(2):
        try:
            if ctx.provider == "local" and call is complete:
                raw, meta = agent.local_draft(data)
            else:
                raw, meta = call(ctx.provider, prompt)
            transport_error = None
            break
        except (httpx.HTTPError, TimeoutError, ConnectionError) as exc:
            transport_error = exc
            if attempt == 0:
                continue
            break
        except Exception as exc:
            transport_error = exc
            break

    model_version = str(meta.get("model") or ("local-deterministic" if ctx.provider == "local" else "unknown"))
    tokens_in = meta.get("tokens_in") if isinstance(meta.get("tokens_in"), int) else None
    tokens_out = meta.get("tokens_out") if isinstance(meta.get("tokens_out"), int) else None

    if transport_error is not None:
        outcome = "failed"
        errors = [
            GateError(
                code="ADAPTER_FAILED",
                path="adapter",
                message=f"{type(transport_error).__name__}: {transport_error}",
            )
        ]
    else:
        validated: OutT | None = None
        try:
            validated = agent.output_model.model_validate_json(raw)  # type: ignore[assignment]
        except ValidationError as exc:
            errors = _schema_errors(exc)

        if validated is not None and not errors:
            items_proposed = agent.count_proposed(validated)
            errors = agent.validate(validated, data, db)

        if validated is not None and not errors:
            validated = agent.drop_existing(validated, data, db)
            items_new = agent.count_proposed(validated)

        if validated is not None and not errors:
            raw_ref = _store_raw_evidence(ctx.project_id, raw) if raw else None
            duration_ms = int((time.perf_counter() - started) * 1000)
            try:
                with db.begin_nested():
                    # Insert AgentRun first so FK agent_run_id on persisted rows is valid.
                    # If persist or the pending-only guard fails, the savepoint rolls back both.
                    run_row = AgentRun(
                        id=run_id,
                        project_id=ctx.project_id,
                        source_id=ctx.source_id,
                        agent_name=agent.name,
                        unit_ref=ctx.unit_ref,
                        provider=ctx.provider,
                        model_version=model_version,
                        prompt_version=agent.prompt_version,
                        input_hash=input_hash,
                        outcome="inserted",
                        items_proposed=items_proposed,
                        items_inserted=items_new,
                        items_rejected=0,
                        gate_errors_json="[]",
                        tokens_in=tokens_in,
                        tokens_out=tokens_out,
                        input_chars=len(prompt),
                        output_chars=len(raw),
                        raw_ref=raw_ref,
                        duration_ms=duration_ms,
                    )
                    db.add(run_row)
                    db.flush()
                    items_inserted = agent.persist(
                        db, validated, data, run_id, ctx.provider, model_version
                    )
                    _assert_only_pending(db)
                outcome = "inserted"
            except Exception as exc:
                outcome = "failed"
                items_inserted = 0
                errors = [
                    GateError(
                        code="PERSIST_GUARD_FAILED",
                        path="persist",
                        message=str(exc),
                    )
                ]
        else:
            outcome = "rejected"

    if outcome != "inserted":
        raw_ref = _store_raw_evidence(ctx.project_id, raw) if raw else None
        duration_ms = int((time.perf_counter() - started) * 1000)
        items_rejected = max(0, items_proposed - items_inserted)
        if outcome == "rejected" and items_proposed == 0:
            items_rejected = len(errors)
        db.add(
            AgentRun(
                id=run_id,
                project_id=ctx.project_id,
                source_id=ctx.source_id,
                agent_name=agent.name,
                unit_ref=ctx.unit_ref,
                provider=ctx.provider,
                model_version=model_version,
                prompt_version=agent.prompt_version,
                input_hash=input_hash,
                outcome=outcome,
                items_proposed=items_proposed,
                items_inserted=items_inserted,
                items_rejected=items_rejected,
                gate_errors_json=json.dumps([err.model_dump() for err in errors]),
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                input_chars=len(prompt),
                output_chars=len(raw),
                raw_ref=raw_ref,
                duration_ms=duration_ms,
            )
        )
    else:
        items_rejected = 0
    record_event(
        db,
        project_id=ctx.project_id,
        action=f"agent.{agent.name}.run",
        entity_type="agent_run",
        entity_id=run_id,
        details={
            "outcome": outcome,
            "provider": ctx.provider,
            "model_version": model_version,
            "prompt_version": agent.prompt_version,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "items_proposed": items_proposed,
            "items_inserted": items_inserted,
            "items_rejected": items_rejected,
            "unit_ref": ctx.unit_ref,
            "raw_ref": raw_ref,
        },
    )
    db.commit()

    return AgentRunResult(
        run_id=run_id,
        agent_name=agent.name,
        unit_ref=ctx.unit_ref,
        outcome=outcome,  # type: ignore[arg-type]
        items_proposed=items_proposed,
        items_inserted=items_inserted,
        items_rejected=items_rejected,
        errors=errors,
        provider=ctx.provider,
        model_version=model_version,
        prompt_version=agent.prompt_version,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        raw_ref=raw_ref,
    )
