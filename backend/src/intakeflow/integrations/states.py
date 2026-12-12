"""Inbound event state machine (docs/design/02 §Integration event lifecycle).

The stored `state` is the latest state; every transition is also written to
`lifecycle_events` (machine `inbound_event`) in the same transaction.
"""

from enum import StrEnum

from intakeflow.core.errors import AppError


class EventState(StrEnum):
    RECEIVED = "received"
    REJECTED = "rejected"
    AUTHENTICATED = "authenticated"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"
    ACCEPTED = "accepted"
    QUEUED = "queued"
    PROCESSING = "processing"
    PROCESSED = "processed"
    RETRY_SCHEDULED = "retry_scheduled"
    DEAD_LETTERED = "dead_lettered"
    REPLAYED = "replayed"
    RESOLVED = "resolved"


ES = EventState

TRANSITIONS: dict[str, set[str]] = {
    ES.RECEIVED: {ES.REJECTED, ES.AUTHENTICATED},
    ES.AUTHENTICATED: {ES.REJECTED, ES.DUPLICATE, ES.CONFLICT, ES.ACCEPTED},
    ES.ACCEPTED: {ES.QUEUED},
    ES.QUEUED: {ES.PROCESSING},
    ES.PROCESSING: {ES.PROCESSED, ES.RETRY_SCHEDULED, ES.DEAD_LETTERED},
    ES.RETRY_SCHEDULED: {ES.PROCESSING, ES.DEAD_LETTERED},
    ES.DEAD_LETTERED: {ES.REPLAYED, ES.RESOLVED},
    ES.REPLAYED: {ES.QUEUED},
    ES.PROCESSED: {ES.RESOLVED},
}

# Rows in these states hold the (partner, partner_event_id) dedupe slot.
# Rejected, duplicate and conflict rows are evidence only and never block a retry.
DEDUPE_STATES = frozenset(
    {
        ES.ACCEPTED,
        ES.QUEUED,
        ES.PROCESSING,
        ES.PROCESSED,
        ES.RETRY_SCHEDULED,
        ES.DEAD_LETTERED,
        ES.REPLAYED,
        ES.RESOLVED,
    }
)
FINISHED_STATES = frozenset(
    {ES.REJECTED, ES.DUPLICATE, ES.CONFLICT, ES.PROCESSED, ES.RESOLVED, ES.DEAD_LETTERED}
)


def check(from_state: str, to_state: str) -> None:
    if to_state not in TRANSITIONS.get(from_state, set()):
        raise AppError(
            409,
            "invalid_transition",
            "Invalid state transition",
            f"inbound_event: {from_state} → {to_state}",
        )
