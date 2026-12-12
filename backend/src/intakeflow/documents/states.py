"""Document state machines (docs/design/02) and the derived display status.

Processing, review and delivery are separate machines so that combinations
like "approved but delivery retrying" are representable. The inbox status is
derived by `display_status`; it is never stored.
"""

from enum import StrEnum

from intakeflow.core.errors import AppError


class ProcessingState(StrEnum):
    RECEIVED = "received"
    QUEUED = "queued"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED = "failed"


class ReviewState(StrEnum):
    NOT_STARTED = "not_started"
    REVIEW_REQUIRED = "review_required"
    IN_REVIEW = "in_review"
    AUTO_APPROVABLE = "auto_approvable"
    APPROVED = "approved"
    REJECTED = "rejected"


class DeliveryState(StrEnum):
    NOT_READY = "not_ready"
    READY = "ready"
    IN_FLIGHT = "in_flight"
    RETRY_SCHEDULED = "retry_scheduled"
    DELIVERED = "delivered"
    DEAD_LETTERED = "dead_lettered"
    RECONCILED = "reconciled"


PS, RS, DS = ProcessingState, ReviewState, DeliveryState

PROCESSING_TRANSITIONS: dict[str, set[str]] = {
    PS.RECEIVED: {PS.QUEUED},
    PS.QUEUED: {PS.PROCESSING},
    PS.PROCESSING: {PS.PROCESSED, PS.QUEUED, PS.FAILED},
    PS.PROCESSED: {PS.QUEUED},
    PS.FAILED: {PS.QUEUED},
}
REVIEW_TRANSITIONS: dict[str, set[str]] = {
    RS.NOT_STARTED: {RS.REVIEW_REQUIRED, RS.AUTO_APPROVABLE},
    RS.REVIEW_REQUIRED: {RS.IN_REVIEW, RS.REVIEW_REQUIRED},
    RS.IN_REVIEW: {RS.REVIEW_REQUIRED, RS.APPROVED, RS.REJECTED},
    RS.AUTO_APPROVABLE: {RS.APPROVED, RS.REVIEW_REQUIRED},
    RS.APPROVED: {RS.REVIEW_REQUIRED},
    RS.REJECTED: {RS.REVIEW_REQUIRED},
}
DELIVERY_TRANSITIONS: dict[str, set[str]] = {
    DS.NOT_READY: {DS.READY},
    DS.READY: {DS.IN_FLIGHT, DS.NOT_READY},
    DS.IN_FLIGHT: {DS.DELIVERED, DS.RETRY_SCHEDULED, DS.DEAD_LETTERED},
    DS.RETRY_SCHEDULED: {DS.IN_FLIGHT, DS.DEAD_LETTERED},
    DS.DEAD_LETTERED: {DS.READY},
    DS.DELIVERED: {DS.RECONCILED, DS.NOT_READY},
    DS.RECONCILED: {DS.NOT_READY},
}
# One delivery operation (per approved claim instance and destination). The document's
# `delivery_state` is derived from its operations (`delivery.service.refresh_document`).
OP_CANCELLED = "cancelled"
OPERATION_TRANSITIONS: dict[str, set[str]] = {
    DS.READY: {DS.IN_FLIGHT, OP_CANCELLED, DS.DEAD_LETTERED},
    DS.IN_FLIGHT: {DS.DELIVERED, DS.RETRY_SCHEDULED, DS.DEAD_LETTERED, DS.IN_FLIGHT, OP_CANCELLED},
    DS.RETRY_SCHEDULED: {DS.IN_FLIGHT, DS.DEAD_LETTERED, OP_CANCELLED},
    DS.DEAD_LETTERED: {DS.READY, OP_CANCELLED},
    DS.DELIVERED: {DS.RECONCILED},
    DS.RECONCILED: set(),
    OP_CANCELLED: set(),
}
MACHINES = {
    "processing": PROCESSING_TRANSITIONS,
    "review": REVIEW_TRANSITIONS,
    "delivery": DELIVERY_TRANSITIONS,
    "delivery_operation": OPERATION_TRANSITIONS,
}


class InvalidTransition(AppError):
    def __init__(self, machine: str, from_state: str, to_state: str) -> None:
        super().__init__(
            409,
            "invalid_transition",
            "Invalid state transition",
            f"{machine}: {from_state} → {to_state}",
        )


def check_transition(machine: str, from_state: str, to_state: str) -> None:
    if to_state not in MACHINES[machine].get(from_state, set()):
        raise InvalidTransition(machine, from_state, to_state)


def display_status(processing: str, review: str, delivery: str, archived: bool) -> str:
    """The single documented mapping from the three machines to the inbox status."""
    if archived:
        return "archived"
    if processing in (PS.RECEIVED, PS.QUEUED):
        return str(processing)
    if processing == PS.PROCESSING:
        return "processing"
    if processing == PS.FAILED:
        return "failed"
    # processed
    if review in (RS.REVIEW_REQUIRED, RS.IN_REVIEW):
        return "review_required"
    if review == RS.REJECTED:
        return "rejected"
    if review == RS.APPROVED:
        if delivery == DS.DELIVERED or delivery == DS.RECONCILED:
            return "delivered"
        if delivery == DS.DEAD_LETTERED:
            return "failed"
        if delivery in (DS.READY, DS.IN_FLIGHT, DS.RETRY_SCHEDULED):
            return "ready_for_delivery"
        return "approved"
    return "processed"
