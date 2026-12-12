"""Event and bitemporal-fact operations. Everything runs in the caller's transaction."""

import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.core.clock import utcnow
from intakeflow.core.config import get_settings
from intakeflow.core.errors import AppError
from intakeflow.documents.models import Document
from intakeflow.identity.deps import Principal
from intakeflow.identity.models import Tenant
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage.models import CaseDocument, MortgageCase
from intakeflow.mortgage.taxonomy import (
    ENTITY_TYPES,
    EVENT_TYPES,
    FACT_TYPES,
    IDENTIFIER_SCHEMES,
)
from intakeflow.mortgage.temporal_models import (
    Entity,
    EntityIdentifier,
    EventEvidence,
    FactCorrection,
    MortgageEvent,
    TemporalFact,
)

GENESIS = "0" * 64
_SENSITIVE = {e.code for e in EVENT_TYPES if e.sensitive}
_EVENT_CODES = {e.code for e in EVENT_TYPES}


# --- entities ---------------------------------------------------------------------------


def _identifier_hash(scheme: str, value: str) -> str:
    key = get_settings().auth_secret.get_secret_value().encode()
    return hmac.new(key, f"{scheme}|{value.strip().lower()}".encode(), hashlib.sha256).hexdigest()


def resolve_entity(
    s: Session,
    principal: Principal,
    *,
    entity_type: str,
    display_name: str,
    scheme: str | None = None,
    value: str | None = None,
) -> Entity:
    """Reuse the entity that owns this identifier in the tenant, or create one."""
    if entity_type not in ENTITY_TYPES:
        raise AppError(422, "invalid_entity_type", "Unknown entity type")
    digest = None
    if scheme or value:
        if scheme not in IDENTIFIER_SCHEMES or not value or not value.strip():
            raise AppError(422, "invalid_identifier", "Unknown identifier scheme or empty value")
        digest = _identifier_hash(scheme, value)
        found = s.scalar(
            select(Entity)
            .join(EntityIdentifier, EntityIdentifier.entity_id == Entity.id)
            .where(
                EntityIdentifier.tenant_id == principal.tenant_id,
                EntityIdentifier.scheme == scheme,
                EntityIdentifier.value_hash == digest,
            )
        )
        if found is not None:
            return found
    entity = Entity(
        tenant_id=principal.tenant_id, entity_type=entity_type, display_name=display_name
    )
    s.add(entity)
    s.flush()
    if digest is not None and scheme is not None:
        s.add(
            EntityIdentifier(
                tenant_id=principal.tenant_id,
                entity_id=entity.id,
                scheme=scheme,
                value_hash=digest,
            )
        )
        s.flush()
    return entity


# --- hash chain -------------------------------------------------------------------------


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _hash_event(prev_hash: str, e: MortgageEvent) -> str:
    body = {
        "prev": prev_hash,
        "seq": e.chain_seq,
        "tenant": str(e.tenant_id),
        "case": str(e.case_id),
        "entity": str(e.entity_id) if e.entity_id else None,
        "type": e.event_type,
        "source": e.source,
        "valid": _iso(e.valid_time),
        "recorded": _iso(e.recorded_at),
        "document": str(e.source_document_id) if e.source_document_id else None,
        "actor": [e.actor_type, e.actor_id],
        "confidence": e.confidence,
        "uncertainty": e.uncertainty,
        "payload": e.payload,
        "schema": e.schema_version,
        "supersedes": str(e.supersedes_event_id) if e.supersedes_event_id else None,
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _chain_head(s: Session, tenant_id: uuid.UUID) -> tuple[int, str]:
    # Serialise appenders per tenant: the tenant row lock is the chain's single writer lock.
    s.scalar(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
    last = s.execute(
        select(MortgageEvent.chain_seq, MortgageEvent.event_hash)
        .where(MortgageEvent.tenant_id == tenant_id)
        .order_by(MortgageEvent.chain_seq.desc())
        .limit(1)
    ).first()
    return (last[0], last[1]) if last else (0, GENESIS)


# --- events ----------------------------------------------------------------------------


@dataclass(frozen=True)
class EvidenceIn:
    document_id: uuid.UUID
    page: int | None = None
    region: list[float] | None = None


def record_event(
    s: Session,
    principal: Principal,
    case: MortgageCase,
    *,
    event_type: str,
    valid_time: datetime,
    source: str = "manual",
    entity_id: uuid.UUID | None = None,
    evidence: list[EvidenceIn] | None = None,
    confidence: float | None = None,
    uncertainty: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    supersedes_event_id: uuid.UUID | None = None,
    can_record_sensitive: bool = False,
) -> MortgageEvent:
    if event_type not in _EVENT_CODES:
        raise AppError(422, "unknown_event_type", "Unknown event type")
    evidence = evidence or []
    if event_type in _SENSITIVE:
        # Never inferred from weak signals: needs authorization and at least one cited document.
        if not can_record_sensitive:
            raise AppError(403, "sensitive_event_not_authorized", "Not authorized for this event")
        if not evidence:
            raise AppError(422, "evidence_required", "Sensitive events need supporting evidence")
    if confidence is not None and not 0 <= confidence <= 1:
        raise AppError(422, "invalid_confidence", "Confidence must be between 0 and 1")
    now = utcnow()
    if valid_time > now + timedelta(days=1):
        raise AppError(422, "future_valid_time", "Valid time is in the future")
    if entity_id is not None:
        get_owned(s, Entity, entity_id, principal)
    if supersedes_event_id is not None:
        old = get_owned(s, MortgageEvent, supersedes_event_id, principal)
        if old.case_id != case.id:
            raise AppError(422, "wrong_case", "Superseded event belongs to another case")
    linked = set(s.scalars(select(CaseDocument.document_id).where(CaseDocument.case_id == case.id)))
    for ev in evidence:
        get_owned(s, Document, ev.document_id, principal)
        if ev.document_id not in linked:
            raise AppError(
                422, "document_not_linked", "Evidence document is not linked to the case"
            )

    seq, prev = _chain_head(s, principal.tenant_id)
    event = MortgageEvent(
        tenant_id=principal.tenant_id,
        case_id=case.id,
        entity_id=entity_id,
        event_type=event_type,
        source=source,
        valid_time=valid_time,
        recorded_at=now,
        source_document_id=evidence[0].document_id if evidence else None,
        actor_type="user",
        actor_id=str(principal.user_id),
        confidence=confidence,
        uncertainty=uncertainty or {},
        payload=payload or {},
        schema_version=1,
        supersedes_event_id=supersedes_event_id,
        verification_status="unverified",
        chain_seq=seq + 1,
        prev_hash=prev,
        event_hash="",
    )
    event.event_hash = _hash_event(prev, event)
    s.add(event)
    s.flush()
    for ev in evidence:
        s.add(
            EventEvidence(
                tenant_id=principal.tenant_id,
                event_id=event.id,
                document_id=ev.document_id,
                page=ev.page,
                region=ev.region,
            )
        )
    s.flush()
    audit.record(
        s,
        principal.actor,
        "mortgage_event.recorded",
        entity_type="mortgage_event",
        entity_id=event.id,
        details={"event_type": event_type, "case_id": str(case.id), "seq": event.chain_seq},
    )
    return event


def verify_event(s: Session, principal: Principal, event: MortgageEvent, status: str) -> None:
    if status not in ("verified", "disputed"):
        raise AppError(422, "invalid_status", "Status must be verified or disputed")
    if event.actor_id == str(principal.user_id):
        raise AppError(409, "self_verification", "An event cannot be verified by its recorder")
    if event.verification_status == "verified":
        raise AppError(409, "already_verified", "The event is already verified")
    audit.record(
        s,
        principal.actor,
        "mortgage_event.verified",
        entity_type="mortgage_event",
        entity_id=event.id,
        from_state=event.verification_status,
        to_state=status,
    )
    event.verification_status = status
    event.verified_by = str(principal.user_id)
    event.verified_at = utcnow()
    s.flush()


def timeline(
    s: Session, principal: Principal, case: MortgageCase, include_sensitive: bool
) -> list[tuple[MortgageEvent, list[EventEvidence]]]:
    stmt = (
        select(MortgageEvent)
        .where(MortgageEvent.case_id == case.id, MortgageEvent.tenant_id == principal.tenant_id)
        .order_by(MortgageEvent.valid_time, MortgageEvent.chain_seq)
    )
    events = [e for e in s.scalars(stmt) if include_sensitive or e.event_type not in _SENSITIVE]
    by_event: dict[uuid.UUID, list[EventEvidence]] = {e.id: [] for e in events}
    if events:
        for ev in s.scalars(select(EventEvidence).where(EventEvidence.event_id.in_(by_event))):
            by_event[ev.event_id].append(ev)
    return [(e, by_event[e.id]) for e in events]


def verify_chain(s: Session, tenant_id: uuid.UUID) -> dict[str, Any]:
    """Recompute the tenant's hash chain; report the first break, if any."""
    prev, count = GENESIS, 0
    for e in s.scalars(
        select(MortgageEvent)
        .where(MortgageEvent.tenant_id == tenant_id)
        .order_by(MortgageEvent.chain_seq)
    ):
        count += 1
        if e.chain_seq != count or e.prev_hash != prev or e.event_hash != _hash_event(prev, e):
            return {"ok": False, "checked": count, "first_break_seq": e.chain_seq}
        prev = e.event_hash
    return {"ok": True, "checked": count, "first_break_seq": None}


# --- bitemporal facts --------------------------------------------------------------------


def assert_fact(
    s: Session,
    principal: Principal,
    *,
    entity_id: uuid.UUID,
    case: MortgageCase | None,
    fact_type: str,
    value: dict[str, Any],
    valid_from: datetime,
    valid_to: datetime | None,
    source_event_id: uuid.UUID | None,
    can_record_sensitive: bool,
) -> TemporalFact:
    if fact_type not in FACT_TYPES:
        raise AppError(422, "unknown_fact_type", "Unknown fact type")
    if FACT_TYPES[fact_type] and not can_record_sensitive:
        raise AppError(403, "sensitive_fact_not_authorized", "Not authorized for this fact")
    if not value:
        raise AppError(422, "empty_value", "A fact needs a value")
    if valid_to is not None and valid_to <= valid_from:
        raise AppError(422, "invalid_range", "valid_to must be after valid_from")
    get_owned(s, Entity, entity_id, principal)
    if source_event_id is not None:
        get_owned(s, MortgageEvent, source_event_id, principal)
    fact = TemporalFact(
        tenant_id=principal.tenant_id,
        entity_id=entity_id,
        case_id=case.id if case else None,
        fact_type=fact_type,
        value=value,
        valid_from=valid_from,
        valid_to=valid_to,
        recorded_at=utcnow(),
        source_event_id=source_event_id,
        actor_id=str(principal.user_id),
    )
    s.add(fact)
    s.flush()
    audit.record(
        s,
        principal.actor,
        "temporal_fact.asserted",
        entity_type="temporal_fact",
        entity_id=fact.id,
        details={"fact_type": fact_type},
    )
    return fact


def correct_fact(
    s: Session,
    principal: Principal,
    fact: TemporalFact,
    *,
    reason: str,
    value: dict[str, Any] | None,
    valid_from: datetime | None,
    valid_to: datetime | None,
    can_record_sensitive: bool,
) -> TemporalFact | None:
    """Stop believing `fact` as of now; optionally record a replacement. History is kept."""
    if s.scalar(select(FactCorrection.id).where(FactCorrection.fact_id == fact.id)) is not None:
        raise AppError(409, "already_corrected", "The fact was already corrected")
    if FACT_TYPES.get(fact.fact_type) and not can_record_sensitive:
        raise AppError(403, "sensitive_fact_not_authorized", "Not authorized for this fact")
    replacement = None
    if value is not None:
        start = valid_from or fact.valid_from
        if (valid_to or fact.valid_to) is not None and (valid_to or fact.valid_to) <= start:  # type: ignore[operator]
            raise AppError(422, "invalid_range", "valid_to must be after valid_from")
        replacement = TemporalFact(
            tenant_id=fact.tenant_id,
            entity_id=fact.entity_id,
            case_id=fact.case_id,
            fact_type=fact.fact_type,
            value=value,
            valid_from=start,
            valid_to=valid_to if valid_to is not None else fact.valid_to,
            recorded_at=utcnow(),
            source_event_id=fact.source_event_id,
            actor_id=str(principal.user_id),
        )
        s.add(replacement)
        s.flush()
    s.add(
        FactCorrection(
            tenant_id=fact.tenant_id,
            fact_id=fact.id,
            replacement_id=replacement.id if replacement else None,
            reason=reason,
            recorded_at=utcnow(),
            actor_id=str(principal.user_id),
        )
    )
    s.flush()
    audit.record(
        s,
        principal.actor,
        "temporal_fact.corrected",
        entity_type="temporal_fact",
        entity_id=fact.id,
        details={"replacement_id": str(replacement.id) if replacement else None},
    )
    return replacement


def facts_as_of(
    s: Session,
    tenant_id: uuid.UUID,
    entity_ids: list[uuid.UUID],
    as_of: datetime,
    known_at: datetime,
) -> list[TemporalFact]:
    """What was true at `as_of` according to what we knew at `known_at`."""
    corrected_by_then = exists().where(
        FactCorrection.fact_id == TemporalFact.id, FactCorrection.recorded_at <= known_at
    )
    stmt = (
        select(TemporalFact)
        .where(
            TemporalFact.tenant_id == tenant_id,
            TemporalFact.entity_id.in_(entity_ids),
            TemporalFact.recorded_at <= known_at,
            TemporalFact.valid_from <= as_of,
            (TemporalFact.valid_to.is_(None)) | (TemporalFact.valid_to > as_of),
            ~corrected_by_then,
        )
        .order_by(TemporalFact.fact_type, TemporalFact.valid_from)
    )
    return list(s.scalars(stmt))
