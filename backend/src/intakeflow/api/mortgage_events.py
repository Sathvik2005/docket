"""Mortgage intelligence API: case timeline, events, bitemporal facts, chain integrity."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core.clock import utcnow
from intakeflow.core.db import get_session
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage import temporal
from intakeflow.mortgage.models import LoanParticipant, MortgageCase
from intakeflow.mortgage.taxonomy import FACT_TYPES
from intakeflow.mortgage.temporal_models import MortgageEvent, TemporalFact

router = APIRouter(prefix="/mortgage", tags=["mortgage-intelligence"])
DbSession = Annotated[Session, Depends(get_session)]
CasesRead = Annotated[Principal, Depends(require(P.CASES_READ))]
Record = Annotated[Principal, Depends(require(P.MORTGAGE_EVENTS_RECORD))]
Verify = Annotated[Principal, Depends(require(P.MORTGAGE_EVENTS_VERIFY))]
AuditRead = Annotated[Principal, Depends(require(P.AUDIT_READ))]


class EvidenceBody(BaseModel):
    document_id: uuid.UUID
    page: int | None = Field(default=None, ge=1)
    region: list[float] | None = Field(default=None, min_length=4, max_length=4)


class EventCreate(BaseModel):
    event_type: str = Field(max_length=64)
    valid_time: datetime
    entity_id: uuid.UUID | None = None
    evidence: list[EvidenceBody] = Field(default_factory=list, max_length=20)
    confidence: float | None = None
    uncertainty: dict[str, Any] = Field(default_factory=dict)
    payload: dict[str, Any] = Field(default_factory=dict)
    supersedes_event_id: uuid.UUID | None = None


class EvidenceOut(BaseModel):
    document_id: uuid.UUID
    page: int | None
    region: list[float] | None


class EventOut(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    entity_id: uuid.UUID | None
    event_type: str
    source: str
    valid_time: datetime
    recorded_at: datetime
    actor_id: str | None
    confidence: float | None
    uncertainty: dict[str, Any]
    payload: dict[str, Any]
    verification_status: str
    verified_by: str | None
    verified_at: datetime | None
    supersedes_event_id: uuid.UUID | None
    chain_seq: int
    evidence: list[EvidenceOut]


class VerifyRequest(BaseModel):
    status: str = Field(pattern=r"^(verified|disputed)$")


class FactCreate(BaseModel):
    entity_id: uuid.UUID
    fact_type: str = Field(max_length=64)
    value: dict[str, Any]
    valid_from: datetime
    valid_to: datetime | None = None
    source_event_id: uuid.UUID | None = None


class FactCorrect(BaseModel):
    reason: str = Field(min_length=3, max_length=300)
    value: dict[str, Any] | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None


class FactOut(BaseModel):
    id: uuid.UUID
    entity_id: uuid.UUID
    case_id: uuid.UUID | None
    fact_type: str
    value: dict[str, Any]
    valid_from: datetime
    valid_to: datetime | None
    recorded_at: datetime
    source_event_id: uuid.UUID | None


class FactsOut(BaseModel):
    as_of: datetime
    known_at: datetime
    facts: list[FactOut]


class IntegrityOut(BaseModel):
    ok: bool
    checked: int
    first_break_seq: int | None


def _event_out(e: MortgageEvent, evidence: list[Any]) -> EventOut:
    return EventOut(
        id=e.id,
        case_id=e.case_id,
        entity_id=e.entity_id,
        event_type=e.event_type,
        source=e.source,
        valid_time=e.valid_time,
        recorded_at=e.recorded_at,
        actor_id=e.actor_id,
        confidence=e.confidence,
        uncertainty=e.uncertainty,
        payload=e.payload,
        verification_status=e.verification_status,
        verified_by=e.verified_by,
        verified_at=e.verified_at,
        supersedes_event_id=e.supersedes_event_id,
        chain_seq=e.chain_seq,
        evidence=[
            EvidenceOut(document_id=x.document_id, page=x.page, region=x.region) for x in evidence
        ],
    )


def _fact_out(f: TemporalFact) -> FactOut:
    return FactOut(
        id=f.id,
        entity_id=f.entity_id,
        case_id=f.case_id,
        fact_type=f.fact_type,
        value=f.value,
        valid_from=f.valid_from,
        valid_to=f.valid_to,
        recorded_at=f.recorded_at,
        source_event_id=f.source_event_id,
    )


def _one(s: Session, principal: Principal, event: MortgageEvent) -> EventOut:
    case = get_owned(s, MortgageCase, event.case_id, principal)
    rows = temporal.timeline(s, principal, case, True)
    return next(_event_out(e, ev) for e, ev in rows if e.id == event.id)


@router.get("/cases/{case_id}/events", response_model=list[EventOut])
def case_timeline(case_id: uuid.UUID, s: DbSession, principal: CasesRead) -> list[EventOut]:
    case = get_owned(s, MortgageCase, case_id, principal)
    rows = temporal.timeline(s, principal, case, principal.has(P.MORTGAGE_EVENTS_READ_SENSITIVE))
    return [_event_out(e, ev) for e, ev in rows]


@router.post("/cases/{case_id}/events", response_model=EventOut, status_code=201)
def record_event(
    case_id: uuid.UUID, body: EventCreate, s: DbSession, principal: Record
) -> EventOut:
    case = get_owned(s, MortgageCase, case_id, principal)
    event = temporal.record_event(
        s,
        principal,
        case,
        event_type=body.event_type,
        valid_time=body.valid_time,
        entity_id=body.entity_id,
        evidence=[temporal.EvidenceIn(e.document_id, e.page, e.region) for e in body.evidence],
        confidence=body.confidence,
        uncertainty=body.uncertainty,
        payload=body.payload,
        supersedes_event_id=body.supersedes_event_id,
        can_record_sensitive=principal.has(P.MORTGAGE_EVENTS_RECORD_SENSITIVE),
    )
    return _one(s, principal, event)


@router.post("/events/{event_id}/verify", response_model=EventOut)
def verify_event(
    event_id: uuid.UUID, body: VerifyRequest, s: DbSession, principal: Verify
) -> EventOut:
    event = get_owned(s, MortgageEvent, event_id, principal)
    temporal.verify_event(s, principal, event, body.status)
    return _one(s, principal, event)


@router.get("/cases/{case_id}/facts", response_model=FactsOut)
def case_facts(
    case_id: uuid.UUID,
    s: DbSession,
    principal: CasesRead,
    as_of: datetime | None = None,
    known_at: datetime | None = None,
) -> FactsOut:
    case = get_owned(s, MortgageCase, case_id, principal)
    now = utcnow()
    as_of, known_at = as_of or now, known_at or now
    entity_ids = [
        e
        for e in s.scalars(
            select(LoanParticipant.entity_id).where(LoanParticipant.case_id == case.id)
        )
        if e is not None
    ]
    facts = (
        temporal.facts_as_of(s, principal.tenant_id, entity_ids, as_of, known_at)
        if entity_ids
        else []
    )
    sensitive_ok = principal.has(P.MORTGAGE_EVENTS_READ_SENSITIVE)
    return FactsOut(
        as_of=as_of,
        known_at=known_at,
        facts=[_fact_out(f) for f in facts if sensitive_ok or not FACT_TYPES.get(f.fact_type)],
    )


@router.post("/facts", response_model=FactOut, status_code=201)
def assert_fact(body: FactCreate, s: DbSession, principal: Record) -> FactOut:
    fact = temporal.assert_fact(
        s,
        principal,
        entity_id=body.entity_id,
        case=None,
        fact_type=body.fact_type,
        value=body.value,
        valid_from=body.valid_from,
        valid_to=body.valid_to,
        source_event_id=body.source_event_id,
        can_record_sensitive=principal.has(P.MORTGAGE_EVENTS_RECORD_SENSITIVE),
    )
    return _fact_out(fact)


@router.post("/facts/{fact_id}/correct", response_model=FactOut | None)
def correct_fact(
    fact_id: uuid.UUID, body: FactCorrect, s: DbSession, principal: Record
) -> FactOut | None:
    fact = get_owned(s, TemporalFact, fact_id, principal)
    replacement = temporal.correct_fact(
        s,
        principal,
        fact,
        reason=body.reason,
        value=body.value,
        valid_from=body.valid_from,
        valid_to=body.valid_to,
        can_record_sensitive=principal.has(P.MORTGAGE_EVENTS_RECORD_SENSITIVE),
    )
    return _fact_out(replacement) if replacement else None


@router.get("/integrity/events", response_model=IntegrityOut)
def event_integrity(s: DbSession, principal: AuditRead) -> IntegrityOut:
    return IntegrityOut(**temporal.verify_chain(s, principal.tenant_id))
