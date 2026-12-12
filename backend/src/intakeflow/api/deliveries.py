import hashlib
import uuid
from datetime import datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.audit.models import AuditEvent
from intakeflow.core import idempotency, pagination
from intakeflow.core.config import get_settings
from intakeflow.core.db import get_session
from intakeflow.core.errors import AppError
from intakeflow.core.idempotency import KEY_PATTERN
from intakeflow.delivery import service
from intakeflow.delivery.models import DeliveryAttempt, DeliveryOperation
from intakeflow.documents.models import LifecycleEvent
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.integrations.models import Partner

router = APIRouter(prefix="/deliveries", tags=["deliveries"])
demo_router = APIRouter(prefix="/demo", tags=["demo"])
DbSession = Annotated[Session, Depends(get_session)]
Reader = Annotated[Principal, Depends(require(P.DELIVERIES_READ))]


class OperationOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    result_id: uuid.UUID
    decision_id: uuid.UUID
    partner_slug: str
    operation_kind: str
    idempotency_key: str
    state: str
    attempts: int
    max_attempts: int
    max_age_s: int
    first_attempt_at: datetime | None
    next_attempt_at: datetime | None
    last_status_code: int | None
    last_outcome: str | None
    last_error_category: str | None
    last_error_code: str | None
    receipt_reference: str | None
    replay_count: int
    delivered_at: datetime | None
    dead_lettered_at: datetime | None
    correlation_id: str | None
    created_at: datetime
    updated_at: datetime


class OperationPage(BaseModel):
    items: list[OperationOut]
    next_cursor: str | None


def _out(s: Session, op: DeliveryOperation) -> OperationOut:
    partner = s.get(Partner, op.partner_id)
    waiting = op.state in ("ready", "retry_scheduled")
    return OperationOut(
        id=op.id,
        document_id=op.document_id,
        result_id=op.result_id,
        decision_id=op.decision_id,
        partner_slug=partner.slug if partner else "?",
        operation_kind=op.operation_kind,
        idempotency_key=op.idempotency_key,
        state=op.state,
        attempts=op.attempts,
        max_attempts=op.max_attempts,
        max_age_s=op.max_age_s,
        first_attempt_at=op.first_attempt_at,
        next_attempt_at=op.next_attempt_at if waiting else None,
        last_status_code=op.last_status_code,
        last_outcome=op.last_outcome,
        last_error_category=op.last_error_category,
        last_error_code=op.last_error_code,
        receipt_reference=op.receipt_reference,
        replay_count=op.replay_count,
        delivered_at=op.delivered_at,
        dead_lettered_at=op.dead_lettered_at,
        correlation_id=op.correlation_id,
        created_at=op.created_at,
        updated_at=op.updated_at,
    )


def _owned(s: Session, op_id: uuid.UUID, principal: Principal) -> DeliveryOperation:
    op = s.get(DeliveryOperation, op_id)
    if op is None or op.tenant_id != principal.tenant_id:
        raise AppError(404, "not_found", "Not found")
    return op


@router.get("", response_model=OperationPage)
def list_deliveries(
    s: DbSession,
    principal: Reader,
    state: Annotated[str | None, Query(max_length=32)] = None,
    document_id: uuid.UUID | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = 50,
) -> OperationPage:
    stmt = select(DeliveryOperation).where(DeliveryOperation.tenant_id == principal.tenant_id)
    if state:
        stmt = stmt.where(DeliveryOperation.state == state)
    if document_id:
        stmt = stmt.where(DeliveryOperation.document_id == document_id)
    rows = list(
        s.scalars(
            pagination.apply(
                stmt, DeliveryOperation.created_at, DeliveryOperation.id, cursor, limit
            )
        )
    )
    nxt = (
        pagination.encode(rows[limit - 1].created_at, rows[limit - 1].id)
        if len(rows) > limit
        else None
    )
    return OperationPage(items=[_out(s, o) for o in rows[:limit]], next_cursor=nxt)


@router.get("/{op_id}")
def get_delivery(op_id: uuid.UUID, s: DbSession, principal: Reader) -> dict[str, Any]:
    op = _owned(s, op_id, principal)
    attempts = s.scalars(
        select(DeliveryAttempt)
        .where(DeliveryAttempt.operation_id == op.id)
        .order_by(DeliveryAttempt.attempt_number)
    )
    why = service.ineligibility(s, op)
    replayable = op.state == "dead_lettered" and why is None
    history = [
        {
            "at": e.created_at.isoformat(),
            "kind": "transition",
            "from_state": e.from_state,
            "to_state": e.to_state,
            "cause": e.cause,
            "actor_type": e.actor_type,
            "actor_id": e.actor_id,
            "correlation_id": e.correlation_id,
        }
        for e in s.scalars(
            select(LifecycleEvent)
            .where(
                LifecycleEvent.entity_type == "delivery_operation",
                LifecycleEvent.entity_id == op.id,
            )
            .order_by(LifecycleEvent.created_at, LifecycleEvent.id)
        )
    ] + [
        {
            "at": a.created_at.isoformat(),
            "kind": "operator_action",
            "action": a.action,
            "outcome": a.outcome,
            "actor_type": a.actor_type,
            "actor_id": a.actor_id,
            "reason_code": a.reason_code,
            "correlation_id": a.correlation_id,
        }
        for a in s.scalars(
            select(AuditEvent)
            .where(AuditEvent.tenant_id == op.tenant_id, AuditEvent.entity_id == str(op.id))
            .order_by(AuditEvent.created_at, AuditEvent.id)
        )
    ]
    history.sort(key=lambda h: str(h["at"]))
    payload, redacted = service.redact_payload(op.payload)
    return {
        "operation": _out(s, op).model_dump(mode="json"),
        # The record sent to the partner (approved values only, no source text), with
        # personal fields masked; the partner received them unmasked.
        "payload": payload,
        "redacted_fields": redacted,
        "receipt": op.receipt,
        "history": history,
        "replay": {
            "eligible": replayable,
            "reason": None
            if replayable
            else (why or f"only dead-lettered deliveries can be replayed ({op.state})"),
        },
        "attempts": [
            {
                "attempt_number": a.attempt_number,
                "started_at": a.started_at.isoformat(),
                "finished_at": a.finished_at.isoformat() if a.finished_at else None,
                "request_sent": a.request_sent,
                "status_code": a.status_code,
                "outcome": a.outcome,
                "retry_after_s": a.retry_after_s,
                "latency_ms": a.latency_ms,
                "error_category": a.error_category,
                "error_code": a.error_code,
                "response_excerpt": a.response_excerpt_redacted,
                "worker_id": a.worker_id,
            }
            for a in attempts
        ],
    }


class ReplayBody(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/{op_id}/replay", status_code=202)
def replay_delivery(
    op_id: uuid.UUID,
    body: ReplayBody,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.DELIVERIES_REPLAY))],
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", pattern=KEY_PATTERN)
    ] = None,
) -> dict[str, Any]:
    """Re-queue a dead-lettered delivery. It reuses the operation's idempotency key."""
    req_hash = hashlib.sha256(f"{op_id}|{body.reason}".encode()).hexdigest()
    if idempotency_key:
        existing = idempotency.lookup(
            s, principal.tenant_id, "delivery_replay", idempotency_key, req_hash
        )
        if existing is not None:
            return {
                "operation": _out(s, _owned(s, existing.resource_id, principal)),
                "replayed": True,
            }
    op = service.replay(s, op_id, principal.tenant_id, body.reason, principal.actor)
    if idempotency_key:
        s.add(
            idempotency.IdempotencyRecord(
                tenant_id=principal.tenant_id,
                scope="delivery_replay",
                key=idempotency_key,
                request_hash=req_hash,
                resource_id=op.id,
                response_status=202,
            )
        )
    s.flush()
    return {"operation": _out(s, op), "replayed": False}


# --------------------------------------------------------------------------- demo proxy


Demo = Annotated[Principal, Depends(require(P.DEMO_MANAGE))]


def _sim(s: Session, principal: Principal) -> tuple[str, str]:
    if get_settings().environment not in ("local", "test"):
        raise AppError(404, "not_found", "Not found")
    partner = service.destination(s, principal.tenant_id)
    secret = service.resolve_secret(partner.auth_secret_ref) if partner else None
    if partner is None or not partner.base_url or secret is None:
        raise AppError(503, "partner_not_configured", "No configured delivery partner")
    return partner.base_url.rstrip("/"), secret


def _relay(resp: httpx.Response) -> Any:
    if resp.status_code >= 400:
        raise AppError(
            502, "partner_error", "The partner returned an error", f"HTTP {resp.status_code}"
        )
    return resp.json()


@demo_router.get("/partner-status")
def partner_status(s: DbSession, principal: Demo) -> Any:
    """The simulated partner's receipts and active scenario; the sim token stays server-side."""
    base, secret = _sim(s, principal)
    try:
        with httpx.Client(timeout=5) as c:
            return _relay(c.get(f"{base}/_status", headers={"Authorization": f"Bearer {secret}"}))
    except httpx.HTTPError as exc:
        raise AppError(502, "partner_unreachable", "The partner could not be reached") from exc


@demo_router.put("/partner-scenario")
def partner_scenario(body: dict[str, Any], s: DbSession, principal: Demo) -> Any:
    base, secret = _sim(s, principal)
    try:
        with httpx.Client(timeout=5) as c:
            resp = c.put(
                f"{base}/_scenario", json=body, headers={"Authorization": f"Bearer {secret}"}
            )
    except httpx.HTTPError as exc:
        raise AppError(502, "partner_unreachable", "The partner could not be reached") from exc
    if resp.status_code == 422:
        raise AppError(422, "validation_failed", "Scenario rejected by the partner")
    if resp.status_code == 404:
        raise AppError(404, "fault_injection_disabled", "Fault injection is not enabled")
    out = _relay(resp)
    from intakeflow.audit import service as audit

    audit.record(
        s, principal.actor, "demo.partner_scenario_set", details={"mode": body.get("mode")}
    )
    return out
