"""Governance API: legal holds and the retention review report (report only, no deletion)."""

import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core.clock import utcnow
from intakeflow.core.config import Settings, get_settings
from intakeflow.core.db import get_session
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage import service
from intakeflow.mortgage.models import LegalHold, MortgageCase

router = APIRouter(prefix="/mortgage", tags=["mortgage-governance"])
DbSession = Annotated[Session, Depends(get_session)]
Legal = Annotated[Principal, Depends(require(P.LEGAL_MANAGE))]
CasesRead = Annotated[Principal, Depends(require(P.CASES_READ))]
AuditRead = Annotated[Principal, Depends(require(P.AUDIT_READ))]
Config = Annotated[Settings, Depends(get_settings)]


class HoldCreate(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


class HoldOut(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    reason: str
    placed_at: datetime
    released_at: datetime | None


class RetentionRow(BaseModel):
    case_id: uuid.UUID
    case_number: str
    closed_at: datetime
    held: bool


class RetentionReport(BaseModel):
    retention_days: int
    cutoff: datetime
    eligible_for_review: list[RetentionRow]
    held_excluded: int
    note: str


def _out(h: LegalHold) -> HoldOut:
    return HoldOut(
        id=h.id,
        case_id=h.case_id,
        reason=h.reason,
        placed_at=h.placed_at,
        released_at=h.released_at,
    )


@router.get("/cases/{case_id}/legal-holds", response_model=list[HoldOut])
def list_holds(case_id: uuid.UUID, s: DbSession, principal: CasesRead) -> list[HoldOut]:
    case = get_owned(s, MortgageCase, case_id, principal)
    rows = s.scalars(
        select(LegalHold).where(LegalHold.case_id == case.id).order_by(LegalHold.placed_at.desc())
    )
    return [_out(h) for h in rows]


@router.post("/cases/{case_id}/legal-holds", response_model=HoldOut, status_code=201)
def place_hold(case_id: uuid.UUID, body: HoldCreate, s: DbSession, principal: Legal) -> HoldOut:
    case = get_owned(s, MortgageCase, case_id, principal)
    return _out(service.place_hold(s, principal, case, body.reason))


@router.post("/legal-holds/{hold_id}/release", response_model=HoldOut)
def release_hold(hold_id: uuid.UUID, s: DbSession, principal: Legal) -> HoldOut:
    return _out(service.release_hold(s, principal, get_owned(s, LegalHold, hold_id, principal)))


@router.get("/retention/report", response_model=RetentionReport)
def retention_report(s: DbSession, principal: AuditRead, config: Config) -> RetentionReport:
    cutoff = utcnow() - timedelta(days=config.retention_closed_case_days)
    cases = s.scalars(
        select(MortgageCase)
        .where(
            MortgageCase.tenant_id == principal.tenant_id,
            MortgageCase.status == "closed",
            MortgageCase.closed_at < cutoff,
        )
        .order_by(MortgageCase.closed_at)
        .limit(500)
    )
    rows, held = [], 0
    for c in cases:
        if service.has_active_hold(s, c.id):
            held += 1
            continue
        assert c.closed_at is not None
        rows.append(
            RetentionRow(case_id=c.id, case_number=c.case_number, closed_at=c.closed_at, held=False)
        )
    return RetentionReport(
        retention_days=config.retention_closed_case_days,
        cutoff=cutoff,
        eligible_for_review=rows,
        held_excluded=held,
        note="Report only. Events, audit rows and datasets are append-only; deletion needs a "
        "separate, approved archival procedure.",
    )
