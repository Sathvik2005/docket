"""Improvement & governance API: proposals, replay, release, rollback, monitoring."""

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core.db import get_session
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage import improvement as svc
from intakeflow.mortgage.improvement_models import ImprovementProposal, ReleaseRecord, ReplayJob
from intakeflow.mortgage.rules_models import RuleDefinition, RuleVersion

router = APIRouter(prefix="/improvement", tags=["improvement"])
DbSession = Annotated[Session, Depends(get_session)]
Read = Annotated[Principal, Depends(require(P.IMPROVEMENT_READ))]
Propose = Annotated[Principal, Depends(require(P.IMPROVEMENT_PROPOSE))]
Approve = Annotated[Principal, Depends(require(P.IMPROVEMENT_APPROVE))]


class ProposalCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    rationale: str = Field(min_length=1, max_length=1000)
    candidate_rule_version_id: uuid.UUID
    baseline_rule_version_id: uuid.UUID | None = None


class ReplayBody(BaseModel):
    as_of: date | None = None
    stage: str | None = Field(default=None, max_length=40)
    limit: int = Field(default=200, ge=1, le=500)


class NoteBody(BaseModel):
    note: str = Field(default="", max_length=500)


class ReplayOut(BaseModel):
    id: uuid.UUID
    as_of: date
    selection: dict[str, Any]
    summary: dict[str, Any]
    created_at: datetime


class ReleaseOut(BaseModel):
    id: uuid.UUID
    kind: str
    from_rule_version_id: uuid.UUID | None
    to_rule_version_id: uuid.UUID
    approved_by: uuid.UUID
    note: str
    created_at: datetime


class ProposalOut(BaseModel):
    id: uuid.UUID
    title: str
    rationale: str
    status: str
    rule_code: str
    baseline_rule_version_id: uuid.UUID | None
    baseline_version: int | None
    candidate_rule_version_id: uuid.UUID
    candidate_version: int
    candidate_status: str
    created_by: uuid.UUID | None
    created_at: datetime
    replays: list[ReplayOut]
    releases: list[ReleaseOut]


def _out(s: Session, p: ImprovementProposal) -> ProposalOut:
    cand = s.get(RuleVersion, p.candidate_rule_version_id)
    assert cand is not None
    rule = s.get(RuleDefinition, cand.rule_id)
    assert rule is not None
    base = s.get(RuleVersion, p.baseline_rule_version_id) if p.baseline_rule_version_id else None
    replays = s.scalars(
        select(ReplayJob).where(ReplayJob.proposal_id == p.id).order_by(ReplayJob.created_at.desc())
    )
    releases = s.scalars(
        select(ReleaseRecord)
        .where(ReleaseRecord.proposal_id == p.id)
        .order_by(ReleaseRecord.created_at.desc())
    )
    return ProposalOut(
        id=p.id,
        title=p.title,
        rationale=p.rationale,
        status=p.status,
        rule_code=rule.code,
        baseline_rule_version_id=p.baseline_rule_version_id,
        baseline_version=base.version_number if base else None,
        candidate_rule_version_id=cand.id,
        candidate_version=cand.version_number,
        candidate_status=cand.status,
        created_by=p.created_by,
        created_at=p.created_at,
        replays=[
            ReplayOut(
                id=j.id,
                as_of=j.as_of,
                selection=j.selection,
                summary=j.summary,
                created_at=j.created_at,
            )
            for j in replays
        ],
        releases=[
            ReleaseOut(
                id=r.id,
                kind=r.kind,
                from_rule_version_id=r.from_rule_version_id,
                to_rule_version_id=r.to_rule_version_id,
                approved_by=r.approved_by,
                note=r.note,
                created_at=r.created_at,
            )
            for r in releases
        ],
    )


@router.get("/proposals", response_model=list[ProposalOut])
def list_proposals(s: DbSession, principal: Read) -> list[ProposalOut]:
    rows = s.scalars(
        select(ImprovementProposal)
        .where(ImprovementProposal.tenant_id == principal.tenant_id)
        .order_by(ImprovementProposal.created_at.desc())
    )
    return [_out(s, p) for p in rows]


@router.post("/proposals", response_model=ProposalOut, status_code=201)
def create_proposal(body: ProposalCreate, s: DbSession, principal: Propose) -> ProposalOut:
    p = svc.create_proposal(
        s,
        principal,
        title=body.title,
        rationale=body.rationale,
        candidate_id=body.candidate_rule_version_id,
        baseline_id=body.baseline_rule_version_id,
    )
    return _out(s, p)


@router.post("/proposals/{proposal_id}/replay", response_model=ProposalOut)
def replay(
    proposal_id: uuid.UUID, body: ReplayBody, s: DbSession, principal: Propose
) -> ProposalOut:
    p = get_owned(s, ImprovementProposal, proposal_id, principal)
    svc.replay(s, principal, p, as_of=body.as_of, stage=body.stage, limit=body.limit)
    return _out(s, p)


@router.post("/proposals/{proposal_id}/release", response_model=ProposalOut)
def release(
    proposal_id: uuid.UUID, body: NoteBody, s: DbSession, principal: Approve
) -> ProposalOut:
    p = get_owned(s, ImprovementProposal, proposal_id, principal)
    svc.release(s, principal, p, body.note)
    return _out(s, p)


@router.post("/proposals/{proposal_id}/rollback", response_model=ProposalOut)
def rollback(
    proposal_id: uuid.UUID, body: NoteBody, s: DbSession, principal: Approve
) -> ProposalOut:
    p = get_owned(s, ImprovementProposal, proposal_id, principal)
    svc.rollback(s, principal, p, body.note)
    return _out(s, p)


@router.get("/proposals/{proposal_id}/monitor")
def monitor(proposal_id: uuid.UUID, s: DbSession, principal: Read) -> dict[str, Any]:
    return svc.monitor(s, get_owned(s, ImprovementProposal, proposal_id, principal))
