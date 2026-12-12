"""HTTP surface of inbound integrations.

- `webhooks_router`: `POST /webhooks/{partner_slug}`, authenticated by HMAC only.
- `events_router`: the event explorer (`/events`, list/detail/replay/resolve).
- `partners_router`: read-only partner list (`/integrations`), secrets as references.

The main app mounts all three under `/api/v1`.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from docket.audit import service as audit
from docket.core import pagination
from docket.core.clock import utcnow
from docket.core.config import Settings, get_settings
from docket.core.db import get_session, get_sessionmaker
from docket.core.errors import AppError
from docket.core.ratelimit import RateLimiter
from docket.documents.models import LifecycleEvent
from docket.identity.deps import Principal, require
from docket.identity.permissions import Permission as P
from docket.identity.tenancy import get_owned
from docket.integrations import service
from docket.integrations.models import InboundEvent, Partner
from docket.integrations.partners import SECRET_REF_PATTERN
from docket.integrations.settings import WebhookSettings, get_webhook_settings
from docket.integrations.states import EventState as ES
from docket.jobs.models import ProcessingJob

webhooks_router = APIRouter(tags=["webhooks"])
events_router = APIRouter(prefix="/events", tags=["events"])
partners_router = APIRouter(prefix="/integrations", tags=["integrations"])

_limiters: dict[int, RateLimiter] = {}


def _limiter(per_min: int) -> RateLimiter:
    return _limiters.setdefault(per_min, RateLimiter(per_min))


DbSession = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
WebhookSettingsDep = Annotated[WebhookSettings, Depends(get_webhook_settings)]


async def _read_body(request: Request, limit: int) -> tuple[bytes | None, int]:
    """Read at most `limit` bytes; (None, size seen) when the body is larger."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        return None, int(declared)
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            return None, len(buf)
    return bytes(buf), len(buf)


def _persist(
    slug: str, delivery: service.Delivery, settings: Settings, wh: WebhookSettings
) -> service.Receipt:
    # Own transaction, committed before this returns: the 202 is only sent after
    # the event and its job are durable. A commit failure propagates as 503.
    with get_sessionmaker().begin() as s:
        return service.receive(s, slug, delivery, settings, wh, utcnow())


@webhooks_router.post(
    "/webhooks/{partner_slug}",
    status_code=202,
    responses={
        200: {"description": "Duplicate delivery; the original event is returned"},
        401: {"description": "Missing/invalid signature or stale timestamp"},
        404: {"description": "Unknown partner"},
        409: {"description": "Event ID reused with a different payload"},
        413: {"description": "Body or attached document too large"},
        422: {"description": "Malformed or unsupported event"},
        503: {"description": "Not durably recorded; retry later"},
    },
)
async def receive_webhook(
    partner_slug: Annotated[str, Path(min_length=1, max_length=64)],
    request: Request,
    settings: SettingsDep,
    wh: WebhookSettingsDep,
) -> JSONResponse:
    """Accept a signed partner event. 202 means durably recorded and queued, not processed."""
    wait = _limiter(wh.rate_limit_per_min).check(partner_slug)
    if wait:
        return JSONResponse(
            {
                "type": "https://docket.local/problems/rate_limited",
                "title": "Too many webhook requests",
                "status": 429,
                "code": "rate_limited",
            },
            status_code=429,
            headers={"Retry-After": str(int(wait) + 1)},
            media_type="application/problem+json",
        )
    body, size = await _read_body(request, wh.max_body_bytes)
    h = request.headers
    delivery = service.Delivery(
        body=body,
        size_bytes=size,
        timestamp=h.get("x-docket-timestamp"),
        signature=h.get("x-docket-signature"),
        event_id=h.get("x-docket-event-id"),
        user_agent=h.get("user-agent"),
    )
    receipt = await run_in_threadpool(_persist, partner_slug, delivery, settings, wh)
    media = "application/json" if receipt.status < 300 else "application/problem+json"
    return JSONResponse(
        receipt.body, status_code=receipt.status, headers=receipt.headers, media_type=media
    )


# --- event explorer ---------------------------------------------------------------------


class EventOut(BaseModel):
    id: uuid.UUID
    partner_id: uuid.UUID
    partner_slug: str
    partner_event_id: str | None
    event_type: str | None
    state: str
    auth_outcome: str
    signature_valid: bool
    timestamp_skew_s: int | None
    payload_sha256: str | None
    payload_size_bytes: int | None
    payload_retained: bool
    rejection_reason: str | None
    http_status: int
    duplicate_of_id: uuid.UUID | None
    delivery_count: int
    last_delivery_at: datetime | None
    business_reference: str | None
    document_id: uuid.UUID | None
    document_version_id: uuid.UUID | None
    normalized_outcome: str | None
    attempts: int
    last_error_category: str | None
    last_error_code: str | None
    replay_count: int
    replay_eligible: bool
    correlation_id: str | None
    received_at: datetime
    processed_at: datetime | None
    version: int


class TransitionOut(BaseModel):
    from_state: str | None
    to_state: str
    cause: str
    actor_type: str
    actor_id: str | None
    correlation_id: str | None
    created_at: datetime


class JobOut(BaseModel):
    id: uuid.UUID
    status: str
    attempts: int
    max_attempts: int
    run_after: datetime
    last_error_category: str | None
    last_error_code: str | None


class RelatedOut(BaseModel):
    id: uuid.UUID
    state: str
    http_status: int
    received_at: datetime


class EventDetailOut(EventOut):
    delivery_metadata: dict[str, Any]
    payload_visible: bool
    payload: dict[str, Any] | None
    payload_purged_at: datetime | None
    job: JobOut | None
    history: list[TransitionOut]
    repeat_deliveries: list[RelatedOut]


class EventPage(BaseModel):
    items: list[EventOut]
    next_cursor: str | None


class ActionIn(BaseModel):
    reason: Annotated[str, Field(min_length=3, max_length=500)]
    expected_version: int | None = None


def _out(ev: InboundEvent, partner_slug: str) -> EventOut:
    return EventOut(
        id=ev.id,
        partner_id=ev.partner_id,
        partner_slug=partner_slug,
        partner_event_id=ev.partner_event_id,
        event_type=ev.event_type,
        state=ev.state,
        auth_outcome=ev.auth_outcome,
        signature_valid=ev.signature_valid,
        timestamp_skew_s=ev.timestamp_skew_s,
        payload_sha256=ev.payload_sha256,
        payload_size_bytes=ev.payload_size_bytes,
        payload_retained=ev.payload is not None,
        rejection_reason=ev.rejection_reason,
        http_status=ev.http_status,
        duplicate_of_id=ev.duplicate_of_id,
        delivery_count=ev.delivery_count,
        last_delivery_at=ev.last_delivery_at,
        business_reference=ev.business_reference,
        document_id=ev.document_id,
        document_version_id=ev.document_version_id,
        normalized_outcome=ev.normalized_outcome,
        attempts=ev.attempts,
        last_error_category=ev.last_error_category,
        last_error_code=ev.last_error_code,
        replay_count=ev.replay_count,
        replay_eligible=ev.state == ES.DEAD_LETTERED and ev.payload is not None,
        correlation_id=ev.correlation_id,
        received_at=ev.received_at,
        processed_at=ev.processed_at,
        version=ev.version,
    )


def _slug(s: Session, partner_id: uuid.UUID) -> str:
    return s.scalar(select(Partner.slug).where(Partner.id == partner_id)) or ""


def _detail(s: Session, ev: InboundEvent, principal: Principal) -> EventDetailOut:
    visible = principal.has(P.EVENTS_READ_PAYLOAD)
    if visible and ev.payload is not None:
        audit.record(
            s,
            principal.actor,
            "inbound_event.payload_viewed",
            entity_type="inbound_event",
            entity_id=ev.id,
        )
    job = s.get(ProcessingJob, ev.job_id) if ev.job_id else None
    history = s.scalars(
        select(LifecycleEvent)
        .where(LifecycleEvent.entity_type == "inbound_event", LifecycleEvent.entity_id == ev.id)
        .order_by(LifecycleEvent.created_at, LifecycleEvent.id)
    )
    repeats = s.scalars(
        select(InboundEvent)
        .where(InboundEvent.duplicate_of_id == ev.id)
        .order_by(InboundEvent.received_at)
        .limit(50)
    )
    return EventDetailOut(
        **_out(ev, _slug(s, ev.partner_id)).model_dump(),
        delivery_metadata=ev.delivery_metadata,
        payload_visible=visible,
        payload=ev.payload if visible else None,
        payload_purged_at=ev.payload_purged_at,
        job=JobOut.model_validate(job, from_attributes=True) if job else None,
        history=[TransitionOut.model_validate(h, from_attributes=True) for h in history],
        repeat_deliveries=[RelatedOut.model_validate(r, from_attributes=True) for r in repeats],
    )


@events_router.get("", response_model=EventPage)
def list_events(
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.EVENTS_READ))],
    state: Annotated[str | None, Query(max_length=32)] = None,
    partner: Annotated[str | None, Query(max_length=64, description="partner slug")] = None,
    event_type: Annotated[str | None, Query(max_length=64)] = None,
    q: Annotated[str | None, Query(max_length=128, description="partner event ID")] = None,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = 50,
    cursor: str | None = None,
) -> EventPage:
    slugs = dict(
        s.execute(select(Partner.id, Partner.slug).where(Partner.tenant_id == principal.tenant_id))
        .tuples()
        .all()
    )
    stmt = select(InboundEvent).where(InboundEvent.tenant_id == principal.tenant_id)
    if state:
        stmt = stmt.where(InboundEvent.state == state)
    if partner:
        ids = [pid for pid, slug in slugs.items() if slug == partner]
        stmt = stmt.where(InboundEvent.partner_id.in_(ids))
    if event_type:
        stmt = stmt.where(InboundEvent.event_type == event_type)
    if q:
        stmt = stmt.where(InboundEvent.partner_event_id == q)
    rows = list(
        s.scalars(pagination.apply(stmt, InboundEvent.created_at, InboundEvent.id, cursor, limit))
    )
    items, more = rows[:limit], len(rows) > limit
    return EventPage(
        items=[_out(ev, slugs.get(ev.partner_id, "")) for ev in items],
        next_cursor=(
            pagination.encode(items[-1].created_at, items[-1].id) if more and items else None
        ),
    )


@events_router.get("/{event_id}", response_model=EventDetailOut)
def get_event(
    event_id: uuid.UUID,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.EVENTS_READ))],
) -> EventDetailOut:
    return _detail(s, get_owned(s, InboundEvent, event_id, principal), principal)


@events_router.post("/{event_id}/replay", status_code=202, response_model=EventDetailOut)
def replay_event(
    event_id: uuid.UUID,
    body: ActionIn,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.EVENTS_REPLAY))],
    wh: WebhookSettingsDep,
) -> EventDetailOut:
    """Requeue a dead-lettered event. 202: queued again, not yet processed."""
    ev = service.replay(s, principal, event_id, body.reason, body.expected_version, wh)
    return _detail(s, ev, principal)


@events_router.post("/{event_id}/resolve", response_model=EventDetailOut)
def resolve_event(
    event_id: uuid.UUID,
    body: ActionIn,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.EVENTS_REPLAY))],
) -> EventDetailOut:
    """Close a dead-lettered or processed event manually, with a reason."""
    ev = service.resolve(s, principal, event_id, body.reason, body.expected_version)
    return _detail(s, ev, principal)


# --- partners -------------------------------------------------------


class PartnerOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    base_url: str | None
    auth_secret_ref: str | None
    inbound_hmac_secret_ref: str | None
    rate_limit_per_sec: int | None
    is_enabled: bool
    version: int
    webhook_url: str


@partners_router.get("", response_model=list[PartnerOut])
def list_partners(
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.INTEGRATIONS_READ))],
) -> list[PartnerOut]:
    rows = s.scalars(
        select(Partner).where(Partner.tenant_id == principal.tenant_id).order_by(Partner.slug)
    )
    return [_partner_out(p) for p in rows]


_SLUG = r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$"


def _check_refs(*refs: str | None) -> None:
    for ref in refs:
        if ref is not None and not SECRET_REF_PATTERN.match(ref):
            raise AppError(
                422,
                "invalid_secret_ref",
                "Secret references must be environment-variable names such as MY_PARTNER_SECRET",
            )


def _partner_out(p: Partner) -> PartnerOut:
    return PartnerOut.model_validate(
        {
            **{k: getattr(p, k) for k in PartnerOut.model_fields if hasattr(p, k)},
            "webhook_url": f"/api/v1/webhooks/{p.slug}",
        }
    )


class PartnerCreate(BaseModel):
    slug: str = Field(pattern=_SLUG)
    name: str = Field(min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=500)
    auth_secret_ref: str | None = None
    inbound_hmac_secret_ref: str | None = None
    rate_limit_per_sec: int | None = Field(default=None, ge=1, le=10_000)
    is_enabled: bool = True


class PartnerUpdate(BaseModel):
    expected_version: int
    name: str | None = Field(default=None, min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=500)
    auth_secret_ref: str | None = None
    inbound_hmac_secret_ref: str | None = None
    rate_limit_per_sec: int | None = Field(default=None, ge=1, le=10_000)
    is_enabled: bool | None = None


@partners_router.post("", response_model=PartnerOut, status_code=201)
def create_partner(
    body: PartnerCreate,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.INTEGRATIONS_MANAGE))],
) -> PartnerOut:
    """Register a partner. Secrets are named by reference (an environment variable), never sent."""
    _check_refs(body.auth_secret_ref, body.inbound_hmac_secret_ref)
    if s.scalar(select(Partner.id).where(Partner.slug == body.slug)) is not None:
        raise AppError(409, "partner_slug_taken", "A partner with this slug already exists")
    p = Partner(tenant_id=principal.tenant_id, **body.model_dump())
    s.add(p)
    s.flush()
    audit.record(s, principal.actor, "partner.created", entity_type="partner", entity_id=p.id)
    return _partner_out(p)


@partners_router.patch("/{partner_id}", response_model=PartnerOut)
def update_partner(
    partner_id: uuid.UUID,
    body: PartnerUpdate,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.INTEGRATIONS_MANAGE))],
) -> PartnerOut:
    """Change a partner. Send the current `expected_version`; a stale one answers 409."""
    p = get_owned(s, Partner, partner_id, principal)
    if p.version != body.expected_version:
        raise AppError(409, "version_conflict", "The partner changed; reload and retry")
    changes = body.model_dump(exclude_unset=True, exclude={"expected_version"})
    _check_refs(changes.get("auth_secret_ref"), changes.get("inbound_hmac_secret_ref"))
    for key, value in changes.items():
        setattr(p, key, value)
    s.flush()
    audit.record(
        s,
        principal.actor,
        "partner.updated",
        entity_type="partner",
        entity_id=p.id,
        details={"fields": sorted(changes)},
    )
    return _partner_out(p)
