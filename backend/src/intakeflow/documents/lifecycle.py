import uuid

from sqlalchemy.orm import Session

from intakeflow.audit.service import Actor
from intakeflow.core.correlation import get_correlation_id
from intakeflow.documents.models import LifecycleEvent
from intakeflow.documents.states import check_transition


def record_transition(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    document_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    machine: str,
    from_state: str | None,
    to_state: str,
    cause: str,
    actor: Actor,
) -> None:
    """Validate a transition and persist it in the caller's transaction.

    `from_state=None` records the initial state of a new entity.
    """
    if from_state is not None:
        check_transition(machine, from_state, to_state)
    session.add(
        LifecycleEvent(
            tenant_id=tenant_id,
            document_id=document_id,
            entity_type=entity_type,
            entity_id=entity_id,
            machine=machine,
            from_state=from_state,
            to_state=to_state,
            cause=cause,
            actor_type=actor.type,
            actor_id=actor.id,
            correlation_id=get_correlation_id(),
        )
    )
