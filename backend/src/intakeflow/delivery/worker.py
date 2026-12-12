"""Delivery worker: relay the outbox, claim one due operation, send it, record the outcome.

Three short transactions around one HTTP request:
1. claim (SKIP LOCKED, lease, fencing token, attempt row, pre-send checks);
2. the request itself, outside any transaction, bounded by connect/read timeouts;
3. finish, fenced on the claim token: a worker whose lease expired and was
   re-claimed cannot overwrite the newer state; its attempt is recorded `stale`.

Outcome classification (design 02 §Retry rules):

| Response | Outcome | Next |
|---|---|---|
| 2xx with a receipt | success | delivered |
| 2xx without a parseable receipt | unknown (the partner probably committed) | retry, same key |
| 429 | rate_limited | retry after `Retry-After` (capped) or backoff |
| 408, 5xx | transient | retry (503 `Retry-After` honoured) |
| connect error / connect timeout | transient, request not sent | retry |
| read timeout, reset, protocol error | unknown, request sent | retry, same key |
| 401, 403, missing credentials | auth | dead letter (fix credentials, then replay) |
| other 4xx (incl. 409 key reuse, 422) | permanent | dead letter |

Retries stop at `max_attempts` or when the next try would exceed `max_age_s`.
"""

import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from intakeflow.audit.service import Actor
from intakeflow.core.clock import utcnow
from intakeflow.core.config import Settings
from intakeflow.core.correlation import HEADER as CORRELATION_HEADER
from intakeflow.core.correlation import _current as _correlation
from intakeflow.delivery import service
from intakeflow.delivery.models import DeliveryAttempt, DeliveryOperation
from intakeflow.documents.states import OP_CANCELLED
from intakeflow.documents.states import DeliveryState as DS
from intakeflow.integrations.models import Partner
from intakeflow.jobs.queue import backoff_s

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Outcome:
    kind: str  # success | transient | rate_limited | permanent | auth | unknown
    status_code: int | None
    request_sent: bool
    error_code: str | None = None
    retry_after_s: float | None = None
    receipt: dict[str, Any] | None = None
    excerpt: str | None = None

    @property
    def retryable(self) -> bool:
        return self.kind in ("transient", "rate_limited", "unknown")


@dataclass(frozen=True)
class Claimed:
    op_id: uuid.UUID
    attempt_id: uuid.UUID
    token: int
    url: str
    secret: str | None
    idempotency_key: str
    payload: dict[str, Any]
    correlation_id: str | None


def _retry_after(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None  # HTTP-date form is not used by our partners; fall back to backoff


def _excerpt(resp: httpx.Response) -> str:
    """Error code and title only; never the body, which may echo record data."""
    try:
        body = resp.json()
    except (json.JSONDecodeError, ValueError):
        return f"non-JSON body ({len(resp.content)} bytes)"
    if isinstance(body, dict):
        return f"{body.get('code', '')}: {body.get('title', '')}"[:300]
    return "unexpected JSON body"


def classify(resp: httpx.Response) -> Outcome:
    code = resp.status_code
    if 200 <= code < 300:
        try:
            body = resp.json()
        except (json.JSONDecodeError, ValueError):
            body = None
        if isinstance(body, dict) and body.get("claim_number"):
            receipt = {
                k: body.get(k)
                for k in ("claim_number", "status", "received_at", "external_document_id")
            }
            return Outcome("success", code, True, receipt=receipt)
        return Outcome("unknown", code, True, "unparseable_receipt", excerpt=_excerpt(resp))
    if code == 429:
        return Outcome(
            "rate_limited", code, True, "rate_limited", _retry_after(resp), excerpt=_excerpt(resp)
        )
    if code == 408 or code >= 500:
        return Outcome(
            "transient", code, True, f"http_{code}", _retry_after(resp), excerpt=_excerpt(resp)
        )
    if code in (401, 403):
        return Outcome("auth", code, True, f"http_{code}", excerpt=_excerpt(resp))
    return Outcome("permanent", code, True, f"http_{code}", excerpt=_excerpt(resp))


def send(c: Claimed, settings: Settings, client: httpx.Client | None = None) -> tuple[Outcome, int]:
    if c.secret is None:
        return Outcome("auth", None, False, "credentials_not_configured"), 0
    headers = {
        "Authorization": f"Bearer {c.secret}",
        "Idempotency-Key": c.idempotency_key,
        "Content-Type": "application/json",
    }
    if c.correlation_id:
        headers[CORRELATION_HEADER] = c.correlation_id
    timeout = httpx.Timeout(
        settings.delivery_read_timeout_s, connect=settings.delivery_connect_timeout_s
    )
    started = time.monotonic()
    own = client is None
    http = client or httpx.Client(timeout=timeout)
    try:
        resp = http.post(c.url, content=json.dumps(c.payload), headers=headers, timeout=timeout)
        outcome = classify(resp)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        outcome = Outcome("transient", None, False, type(exc).__name__)
    except httpx.TransportError as exc:  # read timeout, reset, protocol error: may have committed
        outcome = Outcome("unknown", None, True, type(exc).__name__)
    finally:
        if own:
            http.close()
    return outcome, int((time.monotonic() - started) * 1000)


# --------------------------------------------------------------------------- transactions


def _dead_letter(s: Session, op: DeliveryOperation, cause: str, actor: Actor) -> None:
    service._op_transition(s, op, DS.DEAD_LETTERED, cause, actor)
    op.dead_lettered_at = utcnow()
    op.last_error_code = op.last_error_code or cause
    op.lease_owner = None
    op.lease_expires_at = None


def claim(s: Session, worker_id: str, settings: Settings) -> Claimed | None:
    now = utcnow()
    op = s.scalar(
        select(DeliveryOperation)
        .where(
            or_(
                DeliveryOperation.state.in_((DS.READY, DS.RETRY_SCHEDULED))
                & (DeliveryOperation.next_attempt_at <= now),
                (DeliveryOperation.state == DS.IN_FLIGHT)
                & (DeliveryOperation.lease_expires_at < now),
            )
        )
        .order_by(DeliveryOperation.next_attempt_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if op is None:
        return None
    actor = Actor("system", "delivery-worker", op.tenant_id)
    if op.state == DS.IN_FLIGHT:
        # The previous worker's lease expired mid-request: its outcome is unknown.
        s.execute(
            update(DeliveryAttempt)
            .where(DeliveryAttempt.operation_id == op.id, DeliveryAttempt.outcome == "running")
            .values(outcome="abandoned", finished_at=now, error_code="lease_expired")
        )
    why = service.ineligibility(s, op)
    if why:
        service._op_transition(s, op, OP_CANCELLED, why, actor)
        op.last_error_code = why
        service.refresh_document(s, op.document_id)
        log.warning("delivery_cancelled", extra={"operation_id": str(op.id), "reason": why})
        return claim(s, worker_id, settings)
    if op.first_attempt_at and now - op.first_attempt_at > timedelta(seconds=op.max_age_s):
        op.last_error_code = "max_age_exceeded"
        _dead_letter(s, op, "max_age_exceeded", actor)
        service.refresh_document(s, op.document_id)
        return claim(s, worker_id, settings)
    service._op_transition(
        s,
        op,
        DS.IN_FLIGHT,
        "lease_expired" if op.state == DS.IN_FLIGHT else "worker_claimed",
        actor,
    )
    op.claim_token += 1
    op.attempts += 1
    op.first_attempt_at = op.first_attempt_at or now
    op.lease_owner = worker_id
    op.lease_expires_at = now + timedelta(seconds=settings.delivery_lease_s)
    number = (
        s.scalar(
            select(func.coalesce(func.max(DeliveryAttempt.attempt_number), 0)).where(
                DeliveryAttempt.operation_id == op.id
            )
        )
        or 0
    ) + 1
    attempt = DeliveryAttempt(
        tenant_id=op.tenant_id,
        operation_id=op.id,
        attempt_number=number,
        claim_token=op.claim_token,
        worker_id=worker_id,
        outcome="running",
        correlation_id=op.correlation_id,
    )
    s.add(attempt)
    partner = s.get(Partner, op.partner_id)
    assert partner is not None and partner.base_url
    service.refresh_document(s, op.document_id)
    s.flush()
    return Claimed(
        op.id,
        attempt.id,
        op.claim_token,
        partner.base_url.rstrip("/") + "/claims",
        service.resolve_secret(partner.auth_secret_ref),
        op.idempotency_key,
        op.payload,
        op.correlation_id,
    )


def finish(s: Session, c: Claimed, outcome: Outcome, latency_ms: int, settings: Settings) -> str:
    op = s.get(DeliveryOperation, c.op_id, with_for_update=True)
    attempt = s.get(DeliveryAttempt, c.attempt_id)
    assert op is not None and attempt is not None
    attempt.finished_at = utcnow()
    attempt.request_sent = outcome.request_sent
    attempt.status_code = outcome.status_code
    attempt.retry_after_s = outcome.retry_after_s
    attempt.latency_ms = latency_ms
    attempt.error_code = outcome.error_code
    attempt.error_category = None if outcome.kind == "success" else outcome.kind
    attempt.response_excerpt_redacted = outcome.excerpt
    if op.claim_token != c.token or op.state != DS.IN_FLIGHT:
        attempt.outcome = "stale"  # a newer claim owns the operation now
        log.warning("delivery_claim_stale", extra={"operation_id": str(op.id)})
        return "stale"
    attempt.outcome = outcome.kind
    actor = Actor("system", "delivery-worker", op.tenant_id)
    op.last_status_code = outcome.status_code
    op.last_outcome = outcome.kind
    op.last_error_category = attempt.error_category
    op.last_error_code = outcome.error_code
    op.lease_owner = None
    op.lease_expires_at = None
    if outcome.kind == "success":
        service._op_transition(s, op, DS.DELIVERED, "partner_accepted", actor)
        op.receipt = outcome.receipt
        op.receipt_reference = (outcome.receipt or {}).get("claim_number")
        op.delivered_at = utcnow()
        result = "delivered"
    elif not outcome.retryable:
        _dead_letter(s, op, f"{outcome.kind}_failure", actor)
        result = "dead_lettered"
    else:
        delay = backoff_s(
            op.attempts, settings.delivery_retry_base_s, settings.delivery_retry_cap_s
        )
        if outcome.retry_after_s is not None:
            delay = min(outcome.retry_after_s, settings.delivery_retry_after_cap_s)
        next_at = utcnow() + timedelta(seconds=delay)
        assert op.first_attempt_at is not None
        if op.attempts >= op.max_attempts:
            op.last_error_code = "retries_exhausted"
            _dead_letter(s, op, "retries_exhausted", actor)
            result = "dead_lettered"
        elif next_at > op.first_attempt_at + timedelta(seconds=op.max_age_s):
            op.last_error_code = "max_age_exceeded"
            _dead_letter(s, op, "max_age_exceeded", actor)
            result = "dead_lettered"
        else:
            service._op_transition(s, op, DS.RETRY_SCHEDULED, f"{outcome.kind}_retry", actor)
            op.next_attempt_at = next_at
            result = "retry_scheduled"
    service.refresh_document(s, op.document_id)
    log.info(
        "delivery_attempt_finished",
        extra={
            "operation_id": str(op.id),
            "attempt": attempt.attempt_number,
            "outcome": outcome.kind,
            "status_code": outcome.status_code,
            "result": result,
            "latency_ms": latency_ms,
        },
    )
    return result


def run_one(
    worker_id: str,
    sessions: sessionmaker[Session],
    settings: Settings,
    client: httpx.Client | None = None,
) -> bool:
    """Relay pending outbox rows, then deliver one due operation. False when idle."""
    with sessions.begin() as s:
        relayed = service.publish_pending(s, settings)
    with sessions.begin() as s:
        c = claim(s, worker_id, settings)
    if c is None:
        return relayed > 0
    token = _correlation.set(c.correlation_id)
    try:
        outcome, latency = send(c, settings, client)
        with sessions.begin() as s:
            finish(s, c, outcome, latency, settings)
    finally:
        _correlation.reset(token)
    return True
