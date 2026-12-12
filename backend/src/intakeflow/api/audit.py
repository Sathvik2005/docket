import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.audit.models import AuditEvent
from intakeflow.core import pagination
from intakeflow.core.db import get_session
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P

router = APIRouter(tags=["audit"])


class AuditEventOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    actor_type: str
    actor_id: str | None
    action: str
    entity_type: str | None
    entity_id: str | None
    outcome: str
    from_state: str | None
    to_state: str | None
    reason_code: str | None
    correlation_id: str | None
    details: dict[str, Any]


class AuditPage(BaseModel):
    items: list[AuditEventOut]
    next_cursor: str | None


@router.get("/audit-events", response_model=AuditPage)
def list_audit_events(
    session: Annotated[Session, Depends(get_session)],
    principal: Annotated[Principal, Depends(require(P.AUDIT_READ))],
    entity_type: Annotated[str | None, Query(max_length=64)] = None,
    entity_id: Annotated[str | None, Query(max_length=64)] = None,
    action: Annotated[str | None, Query(max_length=100)] = None,
    outcome: Annotated[str | None, Query(pattern="^(success|denied|failed)$")] = None,
    actor_id: Annotated[str | None, Query(max_length=64)] = None,
    correlation_id: Annotated[str | None, Query(max_length=64)] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = 50,
) -> AuditPage:
    stmt = select(AuditEvent).where(AuditEvent.tenant_id == principal.tenant_id)
    for col, val in (
        (AuditEvent.entity_type, entity_type),
        (AuditEvent.entity_id, entity_id),
        (AuditEvent.action, action),
        (AuditEvent.outcome, outcome),
        (AuditEvent.actor_id, actor_id),
        (AuditEvent.correlation_id, correlation_id),
    ):
        if val is not None:
            stmt = stmt.where(col == val)
    stmt = pagination.apply(stmt, AuditEvent.created_at, AuditEvent.id, cursor, limit)
    rows = list(session.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = pagination.encode(rows[-1].created_at, rows[-1].id)
    return AuditPage(
        items=[AuditEventOut.model_validate(r, from_attributes=True) for r in rows],
        next_cursor=next_cursor,
    )
