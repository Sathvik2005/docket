"""Operations: metrics and reconciliation (design 02 §Reconciliation)."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core import pagination
from intakeflow.core.config import get_settings
from intakeflow.core.db import get_session
from intakeflow.core.errors import AppError
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.operations import metrics
from intakeflow.operations.models import ReconciliationFinding, ReconciliationRun
from intakeflow.operations.reconcile import request_run

router = APIRouter(prefix="/operations", tags=["operations"])
DbSession = Annotated[Session, Depends(get_session)]
Reader = Annotated[Principal, Depends(require(P.OPERATIONS_READ))]


class FindingOut(BaseModel):
    id: uuid.UUID
    kind: str
    severity: str
    entity_type: str
    entity_id: uuid.UUID
    document_id: uuid.UUID | None
    evidence: dict[str, Any]
    recommended_action: str
    resolution: str
    seen_count: int
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    first_run_id: uuid.UUID
    last_run_id: uuid.UUID


class RunOut(BaseModel):
    id: uuid.UUID
    triggered_by: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    stats: dict[str, Any]
    correlation_id: str | None


def _finding(f: ReconciliationFinding) -> FindingOut:
    return FindingOut.model_validate(f, from_attributes=True)


def _run(r: ReconciliationRun) -> RunOut:
    return RunOut.model_validate(r, from_attributes=True)


@router.get("/metrics")
def get_metrics(
    s: DbSession, principal: Reader, window: Literal["1h", "24h", "7d"] = "24h"
) -> dict[str, Any]:
    return metrics.collect(s, principal.tenant_id, window)


@router.post("/reconciliation", status_code=202)
def reconcile(
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.OPERATIONS_RECONCILE))],
) -> dict[str, Any]:
    """Queue a reconciliation run; the `reconciliation` worker queue runs it."""
    run = request_run(s, principal.tenant_id, principal.actor, get_settings())
    return {"run": _run(run)}


@router.get("/reconciliation/runs")
def list_runs(
    s: DbSession,
    principal: Reader,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = 20,
) -> dict[str, Any]:
    stmt = select(ReconciliationRun).where(ReconciliationRun.tenant_id == principal.tenant_id)
    rows = list(
        s.scalars(
            pagination.apply(
                stmt, ReconciliationRun.started_at, ReconciliationRun.id, cursor, limit
            )
        )
    )
    nxt = (
        pagination.encode(rows[limit - 1].started_at, rows[limit - 1].id)
        if len(rows) > limit
        else None
    )
    return {"items": [_run(r) for r in rows[:limit]], "next_cursor": nxt}


@router.get("/reconciliation/runs/{run_id}")
def get_run(run_id: uuid.UUID, s: DbSession, principal: Reader) -> dict[str, Any]:
    run = s.get(ReconciliationRun, run_id)
    if run is None or run.tenant_id != principal.tenant_id:
        raise AppError(404, "not_found", "Not found")
    findings = s.scalars(
        select(ReconciliationFinding)
        .where(ReconciliationFinding.last_run_id == run.id)
        .order_by(ReconciliationFinding.kind, ReconciliationFinding.entity_id)
    )
    return {"run": _run(run), "findings": [_finding(f) for f in findings]}


@router.get("/reconciliation/findings")
def list_findings(
    s: DbSession,
    principal: Reader,
    resolution: Annotated[Literal["open", "cleared", "auto_resolved", "all"], Query()] = "open",
    kind: Annotated[str | None, Query(max_length=64)] = None,
    document_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = 100,
) -> dict[str, Any]:
    stmt = select(ReconciliationFinding).where(
        ReconciliationFinding.tenant_id == principal.tenant_id
    )
    if resolution != "all":
        stmt = stmt.where(ReconciliationFinding.resolution == resolution)
    if kind:
        stmt = stmt.where(ReconciliationFinding.kind == kind)
    if document_id:
        stmt = stmt.where(ReconciliationFinding.document_id == document_id)
    rows = s.scalars(
        stmt.order_by(ReconciliationFinding.last_seen_at.desc(), ReconciliationFinding.id).limit(
            limit
        )
    )
    return {"items": [_finding(f) for f in rows]}
