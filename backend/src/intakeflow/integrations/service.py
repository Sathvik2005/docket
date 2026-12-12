"""Inbound webhook receipt, normalization, replay and retention.

Receipt order (cheap checks before database work, docs/design/06 DoS row):
1. partner from the URL slug (unknown → 404, nothing stored);
2. body read with a hard size limit (the HTTP layer);
3. signature over `timestamp.body`, then the timestamp window;
4. envelope and per-type structure, attachment decoded and size-checked;
5. dedupe on (partner_id, partner_event_id): same body → 200 duplicate,
   different body → 409 conflict;
6. one transaction: event row, lifecycle rows, audit row and the processing
   job. It commits before the HTTP layer answers 202.

Every outcome after step 1 leaves an `inbound_events` row. Rejected rows
never keep the payload; accepted rows keep it until it is purged.

Webhook dedupe (same delivery twice) is deliberately separate from business
linking (two different events about the same claim), which happens in
`normalize` by `(partner_id, business_reference)`.
"""

import copy
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.audit.service import Actor
from intakeflow.core.clock import utcnow
from intakeflow.core.config import Settings
from intakeflow.core.correlation import get_correlation_id
from intakeflow.core.errors import AppError
from intakeflow.documents import service as documents
from intakeflow.documents.models import Document, DocumentVersion, LifecycleEvent, StoredFile
from intakeflow.documents.validation import validate_upload
from intakeflow.identity.deps import Principal
from intakeflow.identity.tenancy import get_owned
from intakeflow.integrations import contract, signing
from intakeflow.integrations.models import InboundEvent, Partner
from intakeflow.integrations.partners import PartnerSubmitter, by_slug, resolve_secret
from intakeflow.integrations.settings import WebhookSettings
from intakeflow.integrations.states import DEDUPE_STATES, FINISHED_STATES, check
from intakeflow.integrations.states import EventState as ES
from intakeflow.jobs import queue
from intakeflow.storage.base import Storage

log = logging.getLogger(__name__)

INBOUND_QUEUE = "inbound"
INBOUND_KIND = "process_inbound_event"
MACHINE = "inbound_event"


@dataclass(frozen=True)
class Delivery:
    """What the HTTP layer read from one request. `body` is None when it exceeded the limit."""

    body: bytes | None
    size_bytes: int
    timestamp: str | None
    signature: str | None
    event_id: str | None
    user_agent: str | None


@dataclass
class Receipt:
    status: int
    body: dict[str, Any]
    event_id: uuid.UUID | None = None
    headers: dict[str, str] = field(default_factory=dict)


class PermanentEventError(Exception):
    """Processing can never succeed for this payload; dead-letter it."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _problem(status: int, code: str, title: str, extra: dict[str, Any] | None = None) -> Receipt:
    return Receipt(
        status,
        {
            "type": f"https://intakeflow.local/problems/{code}",
            "title": title,
            "status": status,
            "code": code,
            "detail": None,
            "correlation_id": get_correlation_id(),
            **(extra or {}),
        },
    )


def transition(
    session: Session, ev: InboundEvent, to: str, cause: str, actor: Actor, *, initial: bool = False
) -> None:
    """Move an event to `to`, writing the lifecycle row in the same transaction."""
    from_state = None if initial else ev.state
    if from_state is not None:
        check(from_state, to)
    session.add(
        LifecycleEvent(
            tenant_id=ev.tenant_id,
            document_id=ev.document_id,
            entity_type="inbound_event",
            entity_id=ev.id,
            machine=MACHINE,
            from_state=from_state,
            to_state=to,
            cause=cause,
            actor_type=actor.type,
            actor_id=actor.id,
            correlation_id=get_correlation_id(),
            # Explicit, so several transitions in one transaction keep their order.
            created_at=utcnow(),
        )
    )
    ev.state = to


def _partner_actor(p: Partner) -> Actor:
    return Actor("partner", p.slug, p.tenant_id)


def _new_row(p: Partner, d: Delivery, now: datetime) -> InboundEvent:
    ev = InboundEvent(
        id=uuid.uuid4(),
        tenant_id=p.tenant_id,
        partner_id=p.id,
        partner_event_id=(d.event_id or "")[:128] or None,
        state=ES.RECEIVED,
        auth_outcome="not_checked",
        signature_valid=False,
        payload_size_bytes=d.size_bytes,
        payload_sha256=hashlib.sha256(d.body).hexdigest() if d.body is not None else None,
        http_status=0,
        delivery_metadata={
            "user_agent": (d.user_agent or "")[:200] or None,
            "signed_timestamp": (d.timestamp or "")[:20] or None,
            "content_length": d.size_bytes,
        },
        delivery_count=1,
        last_delivery_at=now,
        received_at=now,
        correlation_id=get_correlation_id(),
    )
    return ev


def _reject(
    session: Session,
    p: Partner,
    ev: InboundEvent,
    status: int,
    reason: str,
    title: str,
    *,
    extra: dict[str, Any] | None = None,
    audit_security: bool = False,
) -> Receipt:
    actor = _partner_actor(p)
    session.add(ev)
    session.flush()
    transition(session, ev, ES.RECEIVED, "http_received", actor, initial=True)
    if ev.signature_valid:
        transition(session, ev, ES.AUTHENTICATED, "signature_verified", actor)
    transition(session, ev, ES.REJECTED, reason, actor)
    ev.rejection_reason, ev.http_status, ev.payload = reason, status, None
    if audit_security:
        audit.record(
            session,
            actor,
            "inbound_event.rejected",
            outcome="denied",
            entity_type="inbound_event",
            entity_id=ev.id,
            to_state=ES.REJECTED,
            reason_code=reason,
            details={"partner": p.slug, "skew_s": ev.timestamp_skew_s},
        )
    log.warning(
        "webhook_rejected",
        extra={"partner": p.slug, "reason": reason, "status": status, "event_row": str(ev.id)},
    )
    receipt = _problem(status, reason, title, {**(extra or {}), "event_id": str(ev.id)})
    receipt.event_id = ev.id
    return receipt


def _view(ev: InboundEvent, *, duplicate: bool = False) -> dict[str, Any]:
    return contract.EventAccepted(
        id=str(ev.id),
        partner_event_id=ev.partner_event_id or "",
        event_type=ev.event_type or "",
        state=ev.state,
        duplicate=duplicate,
        document_id=str(ev.document_id) if ev.document_id else None,
        received_at=ev.received_at,
        correlation_id=ev.correlation_id,
    ).model_dump(mode="json")


def _validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    # Locations and messages only: input values are never echoed back.
    return [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()][:20]


class _Invalid(Exception):
    def __init__(self, status: int, code: str, title: str, **extra: Any) -> None:
        super().__init__(code)
        self.status, self.code, self.title, self.extra = status, code, title, extra


def _parse(d: Delivery, settings: Settings) -> tuple[contract.Envelope, BaseModel]:
    """Validate structure of an authenticated body. Raises _Invalid."""
    assert d.body is not None
    try:
        raw = json.loads(d.body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise _Invalid(422, "malformed_json", "Body is not valid JSON") from exc
    if not isinstance(raw, dict):
        raise _Invalid(422, "schema_invalid", "Body must be a JSON object")
    try:
        env = contract.Envelope.model_validate(raw)
    except ValidationError as exc:
        raise _Invalid(
            422, "schema_invalid", "Webhook envelope is invalid", errors=_validation_errors(exc)
        ) from exc
    if not d.event_id:
        raise _Invalid(422, "missing_event_id", "X-IntakeFlow-Event-Id header is required")
    if d.event_id != env.event_id:
        raise _Invalid(422, "event_id_mismatch", "Event ID header does not match the signed body")
    model = contract.DATA_MODELS.get(env.event_type)
    if model is None:
        raise _Invalid(
            422,
            "unsupported_event_type",
            "Unsupported event type",
            supported=sorted(contract.SUPPORTED_EVENT_TYPES),
        )
    try:
        data = model.model_validate(env.data)
    except ValidationError as exc:
        raise _Invalid(
            422, "schema_invalid", "Event data is invalid", errors=_validation_errors(exc)
        ) from exc
    if isinstance(data, contract.DocumentSubmitted):
        try:
            content = contract.decode_attachment(data.document)
        except contract.ContentError as exc:
            raise _Invalid(422, exc.code, "Attached document is invalid") from exc
        if len(content) > settings.max_upload_bytes:
            raise _Invalid(413, "payload_too_large", "Attached document is too large")
    return env, data


def _existing(session: Session, partner_id: uuid.UUID, event_id: str) -> InboundEvent | None:
    return session.scalar(
        select(InboundEvent)
        .where(
            InboundEvent.partner_id == partner_id,
            InboundEvent.partner_event_id == event_id,
            InboundEvent.state.in_(DEDUPE_STATES),
        )
        .with_for_update()
    )


def _repeat(
    session: Session, p: Partner, ev: InboundEvent, original: InboundEvent, now: datetime
) -> Receipt:
    """A second delivery of an event ID we already hold."""
    actor = _partner_actor(p)
    ev.duplicate_of_id = original.id
    ev.event_type = original.event_type
    session.add(ev)
    session.flush()
    transition(session, ev, ES.RECEIVED, "http_received", actor, initial=True)
    transition(session, ev, ES.AUTHENTICATED, "signature_verified", actor)
    if original.payload_sha256 == ev.payload_sha256:
        transition(session, ev, ES.DUPLICATE, "same_event_same_payload", actor)
        ev.http_status = 200
        original.delivery_count += 1
        original.last_delivery_at = now
        log.info("webhook_duplicate", extra={"partner": p.slug, "original": str(original.id)})
        return Receipt(
            200,
            _view(original, duplicate=True),
            original.id,
            {"Location": f"/api/v1/events/{original.id}"},
        )
    transition(session, ev, ES.CONFLICT, "same_event_different_payload", actor)
    ev.http_status, ev.rejection_reason = 409, "event_id_conflict"
    audit.record(
        session,
        actor,
        "inbound_event.conflict",
        outcome="denied",
        entity_type="inbound_event",
        entity_id=ev.id,
        to_state=ES.CONFLICT,
        reason_code="event_id_conflict",
        details={"original_event": str(original.id), "partner": p.slug},
    )
    log.warning(
        "webhook_event_id_conflict", extra={"partner": p.slug, "original": str(original.id)}
    )
    receipt = _problem(
        409,
        "event_id_conflict",
        "This event ID was already received with a different payload",
        {"event_id": str(ev.id), "original_event_id": str(original.id)},
    )
    receipt.event_id = ev.id
    return receipt


def receive(
    session: Session,
    slug: str,
    d: Delivery,
    settings: Settings,
    wh: WebhookSettings,
    now: datetime,
) -> Receipt:
    """Decide and persist the outcome of one webhook request. The caller commits."""
    p = by_slug(session, slug)
    if p is None:
        log.warning("webhook_unknown_partner", extra={"partner": slug[:64]})
        return _problem(404, "unknown_partner", "Unknown webhook endpoint")
    ev = _new_row(p, d, now)
    if not p.is_enabled:
        return _reject(session, p, ev, 403, "partner_disabled", "This partner is disabled")
    if d.body is None:
        return _reject(session, p, ev, 413, "payload_too_large", "Webhook body is too large")
    secret = resolve_secret(p.inbound_hmac_secret_ref, wh.min_secret_length)
    if secret is None:
        # Our misconfiguration, not the sender's: 503 so the partner retries later.
        return _reject(
            session, p, ev, 503, "secret_unavailable", "Webhook verification is unavailable"
        )
    ts = signing.parse_timestamp(d.timestamp)
    if ts is None or not d.signature:
        ev.auth_outcome = "missing_signature"
        return _reject(
            session,
            p,
            ev,
            401,
            "missing_signature",
            "Signature headers are required",
            audit_security=True,
        )
    if not signing.verify(secret, str(ts), d.body, d.signature):
        ev.auth_outcome = "invalid_signature"
        return _reject(
            session,
            p,
            ev,
            401,
            "invalid_signature",
            "Signature verification failed",
            audit_security=True,
        )
    ev.signature_valid = True
    ev.timestamp_skew_s = int(now.timestamp()) - ts
    if abs(ev.timestamp_skew_s) > wh.timestamp_tolerance_s:
        ev.auth_outcome = "stale_timestamp"
        return _reject(
            session,
            p,
            ev,
            401,
            "stale_timestamp",
            "Signed timestamp is outside the allowed window",
            audit_security=True,
        )
    ev.auth_outcome = "verified"

    try:
        env, data = _parse(d, settings)
    except _Invalid as exc:
        return _reject(session, p, ev, exc.status, exc.code, exc.title, extra=exc.extra)
    ev.partner_event_id, ev.event_type = env.event_id, env.event_type

    original = _existing(session, p.id, env.event_id)
    if original is not None:
        return _repeat(session, p, ev, original, now)
    actor = _partner_actor(p)
    try:
        with session.begin_nested():
            ev.business_reference = (
                data.claim_reference if isinstance(data, contract.DocumentSubmitted) else None
            )
            ev.payload = env.model_dump(mode="json")
            ev.http_status = 202
            session.add(ev)
            session.flush()
            transition(session, ev, ES.RECEIVED, "http_received", actor, initial=True)
            transition(session, ev, ES.AUTHENTICATED, "signature_verified", actor)
            transition(session, ev, ES.ACCEPTED, "new_event", actor)
            # Entering a dedupe state is what claims the unique slot; a concurrent
            # delivery of the same event ID fails here and is answered as a duplicate.
            session.flush()
    except IntegrityError:
        original = _existing(session, p.id, env.event_id)
        if original is None:
            raise
        ev = _new_row(p, d, now)
        ev.signature_valid, ev.auth_outcome = True, "verified"
        ev.timestamp_skew_s = int(now.timestamp()) - ts
        ev.partner_event_id, ev.event_type = env.event_id, env.event_type
        return _repeat(session, p, ev, original, now)
    job = queue.enqueue(
        session,
        queue=INBOUND_QUEUE,
        kind=INBOUND_KIND,
        payload={"inbound_event_id": str(ev.id)},
        max_attempts=wh.max_attempts,
        tenant_id=p.tenant_id,
        dedupe_key=f"inbound:{ev.id}:0",
    )
    ev.job_id = job.id
    transition(session, ev, ES.QUEUED, "job_created", actor)
    audit.record(
        session,
        actor,
        "inbound_event.accepted",
        entity_type="inbound_event",
        entity_id=ev.id,
        to_state=ES.QUEUED,
        details={"event_type": env.event_type, "job_id": str(job.id), "size": d.size_bytes},
    )
    log.info(
        "webhook_accepted",
        extra={"partner": p.slug, "event_row": str(ev.id), "event_type": env.event_type},
    )
    return Receipt(202, _view(ev), ev.id, {"Location": f"/api/v1/events/{ev.id}"})


# --- normalization (worker side) ----------------------------------------------------------


def _lock_reference(session: Session, partner_id: uuid.UUID, reference: str) -> None:
    """Serialize normalization of events about the same business object."""
    digest = hashlib.sha256(f"inbound|{partner_id}|{reference}".encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    if session.get_bind().dialect.name == "sqlite":
        return  # writers are already serialised
    session.execute(select(func.pg_advisory_xact_lock(key)))


def _linked_document(session: Session, ev: InboundEvent) -> Document | None:
    doc_id = session.scalar(
        select(InboundEvent.document_id)
        .where(
            InboundEvent.partner_id == ev.partner_id,
            InboundEvent.business_reference == ev.business_reference,
            InboundEvent.document_id.is_not(None),
            InboundEvent.id != ev.id,
        )
        .order_by(InboundEvent.received_at)
        .limit(1)
    )
    return session.get(Document, doc_id) if doc_id else None


def _version_with_hash(session: Session, doc: Document, sha256: str) -> DocumentVersion | None:
    return session.scalar(
        select(DocumentVersion)
        .join(StoredFile, StoredFile.id == DocumentVersion.stored_file_id)
        .where(DocumentVersion.document_id == doc.id, StoredFile.sha256 == sha256)
        .order_by(DocumentVersion.version_number)
        .limit(1)
    )


def normalize(
    session: Session, storage: Storage, settings: Settings, ev: InboundEvent, partner: Partner
) -> str:
    """Turn an accepted event into business state. Returns the normalized outcome.

    Raises PermanentEventError for payloads that can never succeed, AppError
    with a 5xx status (or database/storage errors) for transient failures.
    """
    if ev.payload is None:
        raise PermanentEventError("payload_purged")
    try:
        env = contract.Envelope.model_validate(ev.payload)
        if env.event_type == contract.PING:
            return "acknowledged"
        att = env.data.get("document")
        if isinstance(att, dict) and att.get("content_base64") is None:
            # Content was already moved into document storage by an earlier success.
            if ev.document_id is not None:
                return "linked_existing"
            raise PermanentEventError("payload_purged")
        data = contract.DocumentSubmitted.model_validate(env.data)
    except ValidationError as exc:
        raise PermanentEventError("payload_invalid") from exc
    try:
        content = contract.decode_attachment(data.document)
    except contract.ContentError as exc:
        raise PermanentEventError(exc.code) from exc
    try:
        upload = validate_upload(
            content,
            data.document.filename,
            data.document.content_type,
            max_bytes=settings.max_upload_bytes,
            max_pdf_pages=settings.max_pdf_pages,
            max_image_pixels=settings.max_image_pixels,
        )
    except AppError as exc:
        raise PermanentEventError(exc.code) from exc

    submitter = PartnerSubmitter(partner.tenant_id, partner.slug)
    _lock_reference(session, partner.id, data.claim_reference)
    doc = _linked_document(session, ev)
    if doc is None:
        result = documents.ingest(
            session,
            storage,
            settings,
            submitter,
            upload,
            data.claim_reference,
            None,
            source="webhook",
            inbound_event_id=ev.id,
        )
        ev.document_id, ev.document_version_id = result.document.id, result.version.id
        return "created_document"
    ev.document_id = doc.id
    same = _version_with_hash(session, doc, upload.sha256)
    if same is not None:
        # A different event about the same claim with content we already hold.
        ev.document_version_id = same.id
        return "linked_existing"
    if doc.archived_at is not None:
        raise PermanentEventError("document_archived")
    version = documents.add_version(
        session,
        storage,
        settings,
        submitter,
        doc,
        upload,
        source="webhook",
        inbound_event_id=ev.id,
    )
    ev.document_version_id = version.id
    return "new_version"


def strip_content(ev: InboundEvent) -> None:
    """After success the bytes live in document storage; drop the base64 copy."""
    if ev.payload is None:
        return
    payload = copy.deepcopy(ev.payload)
    att = payload.get("data", {}).get("document")
    if isinstance(att, dict) and att.get("content_base64"):
        att["content_base64"] = None
        att["content_stored_as_version"] = str(ev.document_version_id)
    ev.payload = payload


# --- operator actions -------------------------------------------------------------------


def _locked(session: Session, principal: Principal, event_id: uuid.UUID) -> InboundEvent:
    ev = get_owned(session, InboundEvent, event_id, principal)
    session.refresh(ev, with_for_update=True)
    return ev


def _check_version(ev: InboundEvent, expected_version: int | None) -> None:
    if expected_version is not None and expected_version != ev.version:
        raise AppError(409, "conflict_stale_version", "The event changed; reload and retry")


def replay(
    session: Session,
    principal: Principal,
    event_id: uuid.UUID,
    reason: str,
    expected_version: int | None,
    wh: WebhookSettings,
) -> InboundEvent:
    """Re-run normalization of a dead-lettered event. Linking by business reference
    makes this safe: a replay never creates a second document for the same claim."""
    ev = _locked(session, principal, event_id)
    _check_version(ev, expected_version)
    if ev.state != ES.DEAD_LETTERED:
        raise AppError(
            409, "not_eligible", "Only dead-lettered events can be replayed", f"state: {ev.state}"
        )
    if ev.payload is None:
        raise AppError(409, "payload_purged", "The payload is no longer retained")
    actor = principal.actor
    ev.replay_count += 1
    transition(session, ev, ES.REPLAYED, "operator_replay", actor)
    job = queue.enqueue(
        session,
        queue=INBOUND_QUEUE,
        kind=INBOUND_KIND,
        payload={"inbound_event_id": str(ev.id), "replay": ev.replay_count},
        max_attempts=wh.max_attempts,
        tenant_id=ev.tenant_id,
        dedupe_key=f"inbound:{ev.id}:replay:{ev.replay_count}",
    )
    ev.job_id = job.id
    transition(session, ev, ES.QUEUED, "job_created:replay", actor)
    audit.record(
        session,
        actor,
        "inbound_event.replayed",
        entity_type="inbound_event",
        entity_id=ev.id,
        from_state=ES.DEAD_LETTERED,
        to_state=ES.QUEUED,
        reason_code="operator_replay",
        details={"reason": reason, "job_id": str(job.id), "replay_count": ev.replay_count},
    )
    session.flush()
    return ev


def resolve(
    session: Session,
    principal: Principal,
    event_id: uuid.UUID,
    reason: str,
    expected_version: int | None,
) -> InboundEvent:
    """Close a dead-lettered (or processed) event without reprocessing it."""
    ev = _locked(session, principal, event_id)
    _check_version(ev, expected_version)
    if ev.state not in (ES.DEAD_LETTERED, ES.PROCESSED):
        raise AppError(
            409, "not_eligible", "Only dead-lettered or processed events can be resolved"
        )
    from_state = ev.state
    transition(session, ev, ES.RESOLVED, "manually_resolved", principal.actor)
    audit.record(
        session,
        principal.actor,
        "inbound_event.resolved",
        entity_type="inbound_event",
        entity_id=ev.id,
        from_state=from_state,
        to_state=ES.RESOLVED,
        reason_code="manual_resolution",
        details={"reason": reason},
    )
    session.flush()
    return ev


def purge_payloads(session: Session, now: datetime, retention_days: int) -> int:
    """Drop retained payloads of finished events older than the retention period.

    Dead-lettered events keep theirs (replay needs it) until resolved.
    """
    if retention_days <= 0:
        return 0
    purgeable = FINISHED_STATES - {ES.DEAD_LETTERED}
    result = session.execute(
        update(InboundEvent)
        .where(
            InboundEvent.payload.is_not(None),
            InboundEvent.state.in_(purgeable),
            InboundEvent.received_at < now - timedelta(days=retention_days),
        )
        .values(payload=None, payload_purged_at=now, version=InboundEvent.version + 1)
        .execution_options(synchronize_session=False)
    )
    count = int(result.rowcount)  # type: ignore[attr-defined]
    if count:
        log.info("inbound_payloads_purged", extra={"count": count})
    return count
