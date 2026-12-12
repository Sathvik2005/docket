"""Outbox writes, relay to delivery operations, eligibility, replay and derived state.

Invariant 1 (no delivery before validation and approval) is enforced twice:
`on_approved` is the only writer of `claim.approved` outbox rows and is
called only from the approval transaction, and `still_eligible` is
re-checked by the worker immediately before every send.
"""

import hashlib
import os
import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.audit.service import Actor
from intakeflow.core.clock import utcnow
from intakeflow.core.config import Settings
from intakeflow.core.correlation import get_correlation_id
from intakeflow.core.errors import AppError
from intakeflow.delivery.models import DeliveryAttempt, DeliveryOperation, OutboxMessage
from intakeflow.documents.lifecycle import record_transition
from intakeflow.documents.models import Document
from intakeflow.documents.states import OP_CANCELLED
from intakeflow.documents.states import DeliveryState as DS
from intakeflow.documents.states import ReviewState as RS
from intakeflow.integrations.models import Partner
from intakeflow.jobs import queue

QUEUE = "delivery"
KIND_CLAIM_APPROVED = "claim.approved"
OP_SUBMIT_CLAIM = "claim.submit"
DELIVERABLE_TYPES = ("claim_form",)
SECRET_REF = re.compile(r"^[A-Z][A-Z0-9_]{2,99}$")


def _insert(s: Session) -> Any:
    return sqlite.insert if s.get_bind().dialect.name == "sqlite" else postgresql.insert


# --------------------------------------------------------------------------- approval side


def on_approved(
    s: Session, doc: Document, decision_id: uuid.UUID, record: dict[str, Any], actor: Actor
) -> int:
    """Write one outbox message per deliverable instance, in the approval transaction."""
    n = 0
    for inst in record.get("instances", []):
        if inst.get("document_type") not in DELIVERABLE_TYPES:
            continue
        s.add(
            OutboxMessage(
                tenant_id=doc.tenant_id,
                aggregate_type="document",
                aggregate_id=doc.id,
                kind=KIND_CLAIM_APPROVED,
                payload={
                    "document_id": str(doc.id),
                    "decision_id": str(decision_id),
                    "result_id": inst["result_id"],
                    "instance_id": inst["instance_id"],
                    "document_type": inst["document_type"],
                    "values": inst["values"],
                },
                correlation_id=get_correlation_id(),
            )
        )
        n += 1
    if n:
        s.flush()
        queue._notify_after_commit(s, QUEUE)
    doc.delivery_state = DS.READY if n else DS.NOT_READY
    audit.record(
        s,
        actor,
        "delivery.outbox_written",
        entity_type="document",
        entity_id=doc.id,
        details={"messages": n},
    )
    return n


# --------------------------------------------------------------------------- relay


def idempotency_key(
    tenant_id: uuid.UUID, partner_id: uuid.UUID, kind: str, document_id: uuid.UUID, result_id: str
) -> str:
    raw = f"{tenant_id}|{partner_id}|{kind}|{document_id}|{result_id}"
    return hashlib.sha256(raw.encode()).hexdigest()


def claim_payload(msg: dict[str, Any]) -> dict[str, Any]:
    """Map an approved claim-form record to the claims system's contract (exact field set)."""
    v = msg["values"]
    amount = v.get("claim_amount")
    try:
        amount_s = f"{Decimal(str(amount)):.2f}"
    except (InvalidOperation, ValueError, TypeError):
        amount_s = str(amount)
    return {
        "external_document_id": f"{msg['document_id']}.{msg['instance_id']}",
        "claim_reference": v.get("claim_reference"),
        "policy_reference": v.get("policy_reference"),
        "incident_date": v.get("incident_date"),
        "claim_amount": amount_s,
        "currency": v.get("currency"),
        "claimant_name": v.get("claimant_name"),
        "source_document_type": msg["document_type"],
    }


# Personal fields masked wherever an operator views a delivery payload.
SENSITIVE_PAYLOAD_FIELDS = ("claimant_name",)


def redact_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    out = dict(payload)
    hit = [k for k in SENSITIVE_PAYLOAD_FIELDS if out.get(k)]
    for k in hit:
        out[k] = "[REDACTED]"
    return out, hit


def destination(s: Session, tenant_id: uuid.UUID) -> Partner | None:
    return s.scalar(
        select(Partner)
        .where(
            Partner.tenant_id == tenant_id,
            Partner.is_enabled.is_(True),
            Partner.base_url.is_not(None),
        )
        .order_by(Partner.slug)
        .limit(1)
    )


def _op_transition(
    s: Session, op: DeliveryOperation, to: str, cause: str, actor: Actor, initial: bool = False
) -> None:
    record_transition(
        s,
        tenant_id=op.tenant_id,
        document_id=op.document_id,
        entity_type="delivery_operation",
        entity_id=op.id,
        machine="delivery_operation",
        from_state=None if initial else op.state,
        to_state=to,
        cause=cause,
        actor=actor,
    )
    op.state = to
    op.version += 1


def publish_pending(s: Session, settings: Settings, limit: int = 50) -> int:
    """Turn unpublished outbox messages into delivery operations (safe to run concurrently)."""
    msgs = list(
        s.scalars(
            select(OutboxMessage)
            .where(OutboxMessage.published_at.is_(None))
            .order_by(OutboxMessage.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )
    for msg in msgs:
        actor = Actor.system(msg.tenant_id)
        partner = destination(s, msg.tenant_id)
        msg.published_at = utcnow()
        if partner is None:
            msg.publish_outcome = "no_destination"
            refresh_document(s, msg.aggregate_id)
            continue
        key = idempotency_key(
            msg.tenant_id, partner.id, OP_SUBMIT_CLAIM, msg.aggregate_id, msg.payload["result_id"]
        )
        blocking = _supersede_earlier(s, msg, partner.id, key, actor)
        if blocking is not None:
            # The partner may already hold this claim instance: never submit it again
            # automatically (invariant 3). An amendment needs an explicit new operation.
            msg.publish_outcome = "already_submitted"
            audit.record(
                s,
                actor,
                "delivery.resubmission_blocked",
                entity_type="document",
                entity_id=msg.aggregate_id,
                reason_code="instance_already_submitted",
                details={
                    "outbox_message_id": str(msg.id),
                    "earlier_operation_id": str(blocking.id),
                    "earlier_state": blocking.state,
                },
            )
            refresh_document(s, msg.aggregate_id)
            continue
        op_id = uuid.uuid4()
        inserted = s.execute(
            _insert(s)(DeliveryOperation)
            .values(
                id=op_id,
                tenant_id=msg.tenant_id,
                document_id=msg.aggregate_id,
                result_id=uuid.UUID(msg.payload["result_id"]),
                decision_id=uuid.UUID(msg.payload["decision_id"]),
                outbox_message_id=msg.id,
                partner_id=partner.id,
                operation_kind=OP_SUBMIT_CLAIM,
                idempotency_key=key,
                payload=claim_payload(msg.payload),
                state=DS.READY,
                attempts=0,
                max_attempts=settings.delivery_max_attempts,
                max_age_s=settings.delivery_max_age_s,
                next_attempt_at=utcnow(),
                claim_token=0,
                replay_count=0,
                version=1,
                correlation_id=msg.correlation_id,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(DeliveryOperation.id)
        ).scalar()
        if inserted is None:
            # Same business operation already exists (e.g. re-approval of the same result).
            msg.publish_outcome = "existing_operation"
        else:
            msg.publish_outcome = "operation_created"
            op = s.get(DeliveryOperation, op_id)
            assert op is not None
            _op_transition(s, op, DS.READY, "outbox_published", actor, initial=True)
            op.version = 1
        refresh_document(s, msg.aggregate_id)
    if msgs:
        queue._notify_after_commit(s, QUEUE)
    return len(msgs)


POSSIBLY_RECEIVED = (DS.IN_FLIGHT, DS.DELIVERED, DS.RECONCILED)


def _supersede_earlier(
    s: Session, msg: OutboxMessage, partner_id: uuid.UUID, key: str, actor: Actor
) -> DeliveryOperation | None:
    """Handle earlier operations for the same document instance and destination.

    Returns the earlier operation that the partner may already hold (delivered, in
    flight, or an attempt that succeeded or ended with an unknown outcome); the new
    approval is then not submitted. Earlier operations the partner never accepted
    are cancelled as superseded, and the new approval gets its own operation.
    """
    ext_id = f"{msg.payload['document_id']}.{msg.payload['instance_id']}"
    earlier = list(
        s.scalars(
            select(DeliveryOperation)
            .where(
                DeliveryOperation.document_id == msg.aggregate_id,
                DeliveryOperation.partner_id == partner_id,
                DeliveryOperation.operation_kind == OP_SUBMIT_CLAIM,
                DeliveryOperation.idempotency_key != key,
                DeliveryOperation.state != OP_CANCELLED,
                DeliveryOperation.payload["external_document_id"].as_string() == ext_id,
            )
            .order_by(DeliveryOperation.created_at)
            .with_for_update()
        )
    )
    for op in earlier:
        maybe_received = op.state in POSSIBLY_RECEIVED or s.scalar(
            select(func.count())
            .select_from(DeliveryAttempt)
            .where(
                DeliveryAttempt.operation_id == op.id,
                DeliveryAttempt.outcome.in_(("success", "unknown")),
            )
        )
        if maybe_received:
            return op
    for op in earlier:
        _op_transition(s, op, OP_CANCELLED, "superseded_by_new_approval", actor)
    return None


# --------------------------------------------------------------------------- eligibility


def latest_approval(s: Session, document_id: uuid.UUID) -> uuid.UUID | None:
    from intakeflow.reviews.models import ReviewDecision

    return s.scalar(
        select(ReviewDecision.id)
        .where(ReviewDecision.document_id == document_id)
        .order_by(ReviewDecision.created_at.desc(), ReviewDecision.id.desc())
        .limit(1)
    )


def ineligibility(s: Session, op: DeliveryOperation) -> str | None:
    """Why this operation must not be sent now, or None when it may."""
    doc = s.get(Document, op.document_id)
    if doc is None or doc.archived_at is not None:
        return "document_archived"
    if doc.review_state != RS.APPROVED:
        return "document_not_approved"
    if latest_approval(s, doc.id) != op.decision_id:
        return "approval_superseded"
    return None


def resolve_secret(ref: str | None) -> str | None:
    if not ref or not SECRET_REF.match(ref):
        return None
    value = os.environ.get(ref)
    if not value or len(value) < 16 or value.startswith("change-me"):
        return None
    return value


# --------------------------------------------------------------------------- derived state


def refresh_document(s: Session, document_id: uuid.UUID) -> None:
    """Derive the document's delivery state from its latest approval's operations."""
    doc = s.get(Document, document_id, with_for_update=True)
    if doc is None:
        return
    decision = latest_approval(s, doc.id)
    states = list(
        s.scalars(
            select(DeliveryOperation.state).where(
                DeliveryOperation.document_id == doc.id,
                DeliveryOperation.decision_id == decision,
            )
        )
    )
    pending = s.scalar(
        select(func.count())
        .select_from(OutboxMessage)
        .where(OutboxMessage.aggregate_id == doc.id, OutboxMessage.published_at.is_(None))
    )
    live = [x for x in states if x != OP_CANCELLED]
    blocked = s.scalar(
        select(func.count())
        .select_from(OutboxMessage)
        .where(
            OutboxMessage.aggregate_id == doc.id,
            OutboxMessage.payload["decision_id"].as_string() == str(decision),
            OutboxMessage.publish_outcome == "already_submitted",
        )
    )
    if not live and blocked:
        # A re-approval that was not resubmitted: show what the partner already holds.
        live = [
            x
            for x in s.scalars(
                select(DeliveryOperation.state).where(
                    DeliveryOperation.document_id == doc.id,
                    DeliveryOperation.state.in_((DS.DELIVERED, DS.RECONCILED)),
                )
            )
        ]
    if DS.DEAD_LETTERED in live:
        new = DS.DEAD_LETTERED
    elif live and all(x in (DS.DELIVERED, DS.RECONCILED) for x in live) and not pending:
        new = DS.RECONCILED if all(x == DS.RECONCILED for x in live) else DS.DELIVERED
    elif DS.RETRY_SCHEDULED in live:
        new = DS.RETRY_SCHEDULED
    elif DS.IN_FLIGHT in live:
        new = DS.IN_FLIGHT
    elif DS.READY in live or pending:
        new = DS.READY
    else:
        new = DS.NOT_READY
    if doc.delivery_state != new:
        doc.delivery_state = new
        doc.version += 1


# --------------------------------------------------------------------------- replay


def replay(
    s: Session, op_id: uuid.UUID, tenant_id: uuid.UUID, reason: str, actor: Actor
) -> DeliveryOperation:
    op = s.get(DeliveryOperation, op_id, with_for_update=True)
    if op is None or op.tenant_id != tenant_id:
        raise AppError(404, "not_found", "Not found")
    if op.state != DS.DEAD_LETTERED:
        raise AppError(
            409, "not_replayable", f"Only dead-lettered deliveries can be replayed ({op.state})"
        )
    why = ineligibility(s, op)
    if why:
        raise AppError(409, "not_eligible", "This delivery is no longer eligible", why)
    _op_transition(s, op, DS.READY, "operator_replay", actor)
    op.attempts = 0
    op.first_attempt_at = None
    op.next_attempt_at = utcnow()
    op.replay_count += 1
    op.dead_lettered_at = None
    refresh_document(s, op.document_id)
    audit.record(
        s,
        actor,
        "delivery.replayed",
        entity_type="delivery_operation",
        entity_id=op.id,
        from_state=DS.DEAD_LETTERED,
        to_state=DS.READY,
        details={"reason": reason, "replay_count": op.replay_count},
    )
    queue._notify_after_commit(s, QUEUE)
    return op


# --------------------------------------------------------------------------- demo destination

DEMO_DESTINATION_SLUG = "northwind-claims-system"
DEMO_DESTINATION_TENANT = "acme-insurance"


def seed_demo_destination(s: Session, tenant_id: uuid.UUID, tenant_slug: str) -> None:
    """The simulated claims system as the demo tenant's delivery destination (local/test)."""
    if tenant_slug != DEMO_DESTINATION_TENANT:
        return
    if s.scalar(select(Partner).where(Partner.slug == DEMO_DESTINATION_SLUG)) is not None:
        return
    s.add(
        Partner(
            tenant_id=tenant_id,
            slug=DEMO_DESTINATION_SLUG,
            name="Northwind Mutual claims system (simulated)",
            base_url=os.environ.get(
                "INTAKEFLOW_DEMO_CLAIMS_API_URL", "http://localhost:8000/sim/partner"
            ),
            auth_secret_ref="INTAKEFLOW_PARTNER_SIM_API_TOKEN",  # noqa: S106 (env var name, not a secret)
            is_enabled=True,
        )
    )
    s.flush()
