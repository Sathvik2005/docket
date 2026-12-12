"""Recording audit events.

`record` writes inside the caller's transaction, so the audit row commits or
rolls back together with the state change it describes. `record_independent`
uses its own transaction for events that must survive the caller's rollback,
such as authorization denials.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.orm import Session

from intakeflow.audit.models import AuditEvent
from intakeflow.core.correlation import get_correlation_id
from intakeflow.core.db import get_sessionmaker
from intakeflow.core.logging import redact

log = logging.getLogger(__name__)

ActorType = Literal["user", "system", "partner"]
Outcome = Literal["success", "denied", "failed"]


@dataclass(frozen=True)
class Actor:
    type: ActorType
    id: str | None
    tenant_id: uuid.UUID | None

    @staticmethod
    def system(tenant_id: uuid.UUID | None = None) -> "Actor":
        return Actor("system", None, tenant_id)


def _build(
    actor: Actor,
    action: str,
    outcome: Outcome,
    entity_type: str | None,
    entity_id: str | uuid.UUID | None,
    from_state: str | None,
    to_state: str | None,
    reason_code: str | None,
    details: dict[str, Any] | None,
) -> AuditEvent:
    return AuditEvent(
        tenant_id=actor.tenant_id,
        actor_type=actor.type,
        actor_id=actor.id,
        action=action,
        outcome=outcome,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        from_state=from_state,
        to_state=to_state,
        reason_code=reason_code,
        correlation_id=get_correlation_id(),
        details=redact(details or {}),
    )


def record(
    session: Session,
    actor: Actor,
    action: str,
    *,
    outcome: Outcome = "success",
    entity_type: str | None = None,
    entity_id: str | uuid.UUID | None = None,
    from_state: str | None = None,
    to_state: str | None = None,
    reason_code: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    event = _build(
        actor, action, outcome, entity_type, entity_id, from_state, to_state, reason_code, details
    )
    session.add(event)
    return event


def record_independent(
    actor: Actor,
    action: str,
    *,
    outcome: Outcome,
    entity_type: str | None = None,
    entity_id: str | uuid.UUID | None = None,
    reason_code: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    try:
        with get_sessionmaker().begin() as session:
            session.add(
                _build(
                    actor, action, outcome, entity_type, entity_id, None, None, reason_code, details
                )
            )
    except Exception:
        # Never turn a denial into a 500, but make the gap visible.
        log.exception("audit_write_failed", extra={"action": action, "outcome": outcome})
