from __future__ import annotations

import json
from uuid import uuid4

from sqlalchemy.orm import Session

from .models import AuditEvent


def record_event(
    db: Session,
    *,
    project_id: str | None,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    details: dict | None = None,
) -> AuditEvent:
    event = AuditEvent(
        id=str(uuid4()),
        project_id=project_id,
        actor="local-user",
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details_json=json.dumps(details or {}, ensure_ascii=False, sort_keys=True),
    )
    db.add(event)
    return event

