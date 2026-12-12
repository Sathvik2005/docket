import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core import pagination
from intakeflow.core.db import get_session
from intakeflow.core.errors import AppError
from intakeflow.documents.models import Document
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.reviews import service
from intakeflow.reviews.models import FieldCorrection, ReviewDecision, ReviewTask

router = APIRouter(prefix="/reviews", tags=["reviews"])
DbSession = Annotated[Session, Depends(get_session)]
Reader = Annotated[Principal, Depends(require(P.REVIEWS_READ))]
Decider = Annotated[Principal, Depends(require(P.REVIEWS_DECIDE))]


class TaskSummary(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    external_reference: str | None
    status: str
    outcome: str | None
    reasons: list[str]
    assignee_id: uuid.UUID | None
    version: int
    created_at: datetime
    claimed_at: datetime | None
    completed_at: datetime | None


class TaskPage(BaseModel):
    items: list[TaskSummary]
    next_cursor: str | None


def _summary(s: Session, t: ReviewTask) -> TaskSummary:
    doc = s.get(Document, t.document_id)
    assert doc is not None
    return TaskSummary(
        id=t.id,
        document_id=t.document_id,
        document_title=doc.title,
        external_reference=doc.external_reference,
        status=t.status,
        outcome=t.outcome,
        reasons=t.reasons,
        assignee_id=t.assignee_id,
        version=t.version,
        created_at=t.created_at,
        claimed_at=t.claimed_at,
        completed_at=t.completed_at,
    )


@router.get("", response_model=TaskPage)
def list_tasks(
    s: DbSession,
    principal: Reader,
    status: Literal["active", "open", "claimed", "completed", "cancelled"] = "active",
    assignee: Literal["me", "any"] = "any",
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = 50,
) -> TaskPage:
    stmt = select(ReviewTask).where(ReviewTask.tenant_id == principal.tenant_id)
    stmt = stmt.where(
        ReviewTask.status.in_(service.ACTIVE) if status == "active" else ReviewTask.status == status
    )
    if assignee == "me":
        stmt = stmt.where(ReviewTask.assignee_id == principal.user_id)
    rows = list(
        s.scalars(pagination.apply(stmt, ReviewTask.created_at, ReviewTask.id, cursor, limit))
    )
    nxt = (
        pagination.encode(rows[limit - 1].created_at, rows[limit - 1].id)
        if len(rows) > limit
        else None
    )
    return TaskPage(items=[_summary(s, t) for t in rows[:limit]], next_cursor=nxt)


def _detail(s: Session, task: ReviewTask, principal: Principal) -> dict[str, Any]:
    ev = service.evaluate(s, task)
    show_source = principal.has(P.DOCUMENTS_DOWNLOAD)
    corrections = s.scalars(
        select(FieldCorrection)
        .where(FieldCorrection.task_id == task.id)
        .order_by(FieldCorrection.created_at, FieldCorrection.id)
    )
    decisions = s.scalars(
        select(ReviewDecision)
        .where(ReviewDecision.task_id == task.id)
        .order_by(ReviewDecision.created_at)
    )
    return {
        "task": _summary(s, task).model_dump(mode="json"),
        "eligible": ev.eligible,
        "blockers": [b.as_dict() for b in ev.blockers],
        "results": [
            {
                "result_id": str(rv.result.id),
                "instance_id": rv.result.instance_id,
                "document_type": rv.result.document_type,
                "pages": rv.result.pages,
                "grades": rv.result.grades,
                "routing": rv.result.routing,
                "hold_reasons": rv.result.hold_reasons,
                "completeness": rv.result.completeness,
                "schema_version_id": str(rv.result.schema_version_id)
                if rv.result.schema_version_id
                else None,
                "confidence_source": rv.result.confidence_source,
                "record_findings": [f.as_dict() for f in rv.validation.record_findings]
                if rv.validation
                else [],
                "fields": [
                    {
                        "field_id": str(fv.field.id),
                        "name": fv.field.name,
                        "extracted_value": fv.field.raw_value,
                        "current_value": fv.current_value,
                        "corrected": fv.correction is not None
                        and fv.correction.kind == "correction",
                        "confirmed": fv.correction is not None,
                        "normalized_value": fv.normalized_value,
                        "status": fv.status,
                        "findings": fv.findings,
                        "confidence": fv.field.confidence,
                        "page": fv.field.page,
                        "bbox": fv.field.bbox,
                        "source_text": fv.field.source_text if show_source else None,
                        "method": fv.field.method,
                        "review_reasons": fv.field.review_reasons,
                    }
                    for fv in rv.fields
                ],
            }
            for rv in ev.results
        ],
        "history": {
            "corrections": [
                {
                    "id": str(c.id),
                    "field_id": str(c.field_id),
                    "kind": c.kind,
                    "original_value": c.original_value,
                    "corrected_value": c.corrected_value,
                    "reason": c.reason,
                    "corrected_by": str(c.corrected_by),
                    "revalidation": c.revalidation,
                    "created_at": c.created_at.isoformat(),
                }
                for c in corrections
            ],
            "decisions": [
                {
                    "id": str(d.id),
                    "decision": d.decision,
                    "reason_code": d.reason_code,
                    "comment": d.comment,
                    "overrides": d.overrides,
                    "decided_by": str(d.decided_by),
                    "task_version_seen": d.task_version_seen,
                    "created_at": d.created_at.isoformat(),
                }
                for d in decisions
            ],
        },
    }


def _task(s: Session, task_id: uuid.UUID, principal: Principal) -> ReviewTask:
    task = s.get(ReviewTask, task_id)
    if task is None or task.tenant_id != principal.tenant_id:
        raise AppError(404, "not_found", "Not found")
    return task


@router.get("/{task_id}")
def get_task(task_id: uuid.UUID, s: DbSession, principal: Reader) -> dict[str, Any]:
    return _detail(s, _task(s, task_id, principal), principal)


class VersionedBody(BaseModel):
    expected_version: int


@router.post("/{task_id}/claim")
def claim_task(
    task_id: uuid.UUID, body: VersionedBody, s: DbSession, principal: Decider
) -> dict[str, Any]:
    task = service.lock_task(s, task_id, principal.tenant_id, body.expected_version)
    service.claim(s, task, principal.user_id, principal.actor)
    s.flush()
    return _detail(s, task, principal)


@router.post("/{task_id}/release")
def release_task(
    task_id: uuid.UUID, body: VersionedBody, s: DbSession, principal: Decider
) -> dict[str, Any]:
    task = service.lock_task(s, task_id, principal.tenant_id, body.expected_version)
    service.release(
        s, task, principal.user_id, principal.actor, force=principal.has(P.REVIEWS_ASSIGN)
    )
    s.flush()
    return _detail(s, task, principal)


class FieldBody(BaseModel):
    value: str | None = Field(default=None, max_length=1000)
    reason: str | None = Field(default=None, max_length=500)
    expected_version: int


@router.patch("/{task_id}/fields/{field_id}")
def correct_field(
    task_id: uuid.UUID, field_id: uuid.UUID, body: FieldBody, s: DbSession, principal: Decider
) -> dict[str, Any]:
    """Set (or confirm, by sending the extracted value) a field; returns the revalidated task."""
    task = service.lock_task(s, task_id, principal.tenant_id, body.expected_version)
    service.correct_field(
        s, task, field_id, body.value, body.reason, principal.user_id, principal.actor
    )
    s.flush()
    return _detail(s, task, principal)


class Override(BaseModel):
    key: str = Field(max_length=200)
    reason: str = Field(min_length=3, max_length=500)


class DecisionBody(BaseModel):
    decision: Literal["approve", "reject", "request_correction"]
    reason_code: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,63}$")
    comment: str | None = Field(default=None, max_length=1000)
    overrides: list[Override] = Field(default_factory=list, max_length=50)
    expected_version: int


@router.post("/{task_id}/decision")
def decide(
    task_id: uuid.UUID, body: DecisionBody, s: DbSession, principal: Decider
) -> dict[str, Any]:
    task = service.lock_task(s, task_id, principal.tenant_id, body.expected_version)
    decision = service.decide(
        s,
        task,
        service.DecisionInput(
            body.decision,
            body.reason_code,
            body.comment,
            [o.model_dump() for o in body.overrides],
        ),
        principal.user_id,
        principal.permissions,
        principal.actor,
    )
    s.flush()
    out = _detail(s, task, principal)
    out["decision"] = {"id": str(decision.id), "approved_record": decision.approved_record}
    return out
