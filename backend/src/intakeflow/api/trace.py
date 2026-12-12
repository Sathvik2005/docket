"""End-to-end trace of one document (Prompt 12 §Correlation).

Follows the persisted identifiers from the inbound webhook through versions,
jobs, attempts, classification and extraction, review, approval, outbox,
delivery operations and attempts to the partner's receipt. Each step shows
its own correlation ID: one HTTP request or job carries one ID, and the IDs
that link the steps are the foreign keys shown under `links`. IDs and states
only; payloads and field values stay behind their own endpoints.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core.db import get_session
from intakeflow.delivery.models import DeliveryAttempt, DeliveryOperation, OutboxMessage
from intakeflow.documents.models import Document, DocumentVersion, ProcessingAttempt
from intakeflow.extraction.models import ClassificationRun, ExtractionResult
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned
from intakeflow.integrations.models import InboundEvent
from intakeflow.jobs.models import ProcessingJob
from intakeflow.reviews.models import ReviewDecision, ReviewTask
from intakeflow.usage.models import ProviderUsageRecord

router = APIRouter(prefix="/documents", tags=["trace"])
DbSession = Annotated[Session, Depends(get_session)]


def _step(
    stage: str,
    entity_type: str,
    entity_id: uuid.UUID | str,
    at: datetime | None,
    state: str | None,
    correlation_id: str | None,
    **links: Any,
) -> dict[str, Any]:
    return {
        "stage": stage,
        "entity_type": entity_type,
        "entity_id": str(entity_id),
        "at": at.isoformat() if at else None,
        "state": state,
        "correlation_id": correlation_id,
        "links": {k: str(v) if isinstance(v, uuid.UUID) else v for k, v in links.items()},
    }


@router.get("/{document_id}/trace")
def trace(
    document_id: uuid.UUID,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_READ))],
) -> dict[str, Any]:
    doc = get_owned(s, Document, document_id, principal)
    steps: list[dict[str, Any]] = []
    versions = list(
        s.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == doc.id)
            .order_by(DocumentVersion.version_number)
        )
    )
    for v in versions:
        if v.inbound_event_id:
            ev = s.get(InboundEvent, v.inbound_event_id)
            if ev is not None:
                steps.append(
                    _step(
                        "inbound_webhook",
                        "inbound_event",
                        ev.id,
                        ev.received_at,
                        ev.state,
                        ev.correlation_id,
                        partner_event_id=ev.partner_event_id,
                        job_id=ev.job_id,
                    )
                )
    steps.append(
        _step(
            "document",
            "document",
            doc.id,
            doc.created_at,
            None,
            doc.correlation_id,
            review_state=doc.review_state,
            delivery_state=doc.delivery_state,
        )
    )
    for v in versions:
        steps.append(
            _step(
                "document_version",
                "document_version",
                v.id,
                v.created_at,
                v.processing_state,
                v.correlation_id,
                version_number=v.version_number,
                source=v.source,
                inbound_event_id=v.inbound_event_id,
            )
        )
        attempts = list(
            s.scalars(
                select(ProcessingAttempt)
                .where(ProcessingAttempt.document_version_id == v.id)
                .order_by(ProcessingAttempt.attempt_number)
            )
        )
        for job_id in dict.fromkeys(a.job_id for a in attempts):
            job = s.get(ProcessingJob, job_id)
            if job is not None:
                steps.append(
                    _step(
                        "processing_job",
                        "processing_job",
                        job.id,
                        job.created_at,
                        job.status,
                        job.correlation_id,
                        queue=job.queue,
                        attempts=job.attempts,
                    )
                )
        for a in attempts:
            run = s.scalar(select(ClassificationRun.id).where(ClassificationRun.attempt_id == a.id))
            results = list(
                s.scalars(select(ExtractionResult.id).where(ExtractionResult.attempt_id == a.id))
            )
            usage = list(
                s.scalars(
                    select(ProviderUsageRecord.id).where(ProviderUsageRecord.attempt_id == a.id)
                )
            )
            steps.append(
                _step(
                    "processing_attempt",
                    "processing_attempt",
                    a.id,
                    a.started_at,
                    a.status,
                    a.correlation_id,
                    job_id=a.job_id,
                    attempt_number=a.attempt_number,
                    processing_version=a.processing_version,
                    stage_reached=a.stage_reached,
                    error_code=a.error_code,
                    classification_run_id=run,
                    extraction_result_ids=[str(r) for r in results],
                    usage_record_ids=[str(u) for u in usage],
                )
            )
    for task in s.scalars(
        select(ReviewTask).where(ReviewTask.document_id == doc.id).order_by(ReviewTask.created_at)
    ):
        steps.append(
            _step(
                "review_task",
                "review_task",
                task.id,
                task.created_at,
                task.status,
                task.correlation_id,
                attempt_id=task.attempt_id,
                outcome=task.outcome,
            )
        )
        for d in s.scalars(
            select(ReviewDecision)
            .where(ReviewDecision.task_id == task.id)
            .order_by(ReviewDecision.created_at)
        ):
            steps.append(
                _step(
                    "approval" if d.decision == "approve" else "review_decision",
                    "review_decision",
                    d.id,
                    d.created_at,
                    d.decision,
                    d.correlation_id,
                    task_id=task.id,
                    decided_by=d.decided_by,
                )
            )
    for m in s.scalars(
        select(OutboxMessage)
        .where(OutboxMessage.aggregate_id == doc.id)
        .order_by(OutboxMessage.created_at)
    ):
        steps.append(
            _step(
                "outbox_event",
                "outbox_message",
                m.id,
                m.created_at,
                "published" if m.published_at else "pending",
                m.correlation_id,
                decision_id=m.payload.get("decision_id"),
                publish_outcome=m.publish_outcome,
            )
        )
    for op in s.scalars(
        select(DeliveryOperation)
        .where(DeliveryOperation.document_id == doc.id)
        .order_by(DeliveryOperation.created_at)
    ):
        steps.append(
            _step(
                "delivery_operation",
                "delivery_operation",
                op.id,
                op.created_at,
                op.state,
                op.correlation_id,
                decision_id=op.decision_id,
                result_id=op.result_id,
                idempotency_key=op.idempotency_key,
            )
        )
        sent_cid = None
        for at in s.scalars(
            select(DeliveryAttempt)
            .where(DeliveryAttempt.operation_id == op.id)
            .order_by(DeliveryAttempt.attempt_number)
        ):
            if at.outcome == "success":
                sent_cid = at.correlation_id
            steps.append(
                _step(
                    "delivery_attempt",
                    "delivery_attempt",
                    at.id,
                    at.started_at,
                    at.outcome,
                    at.correlation_id,
                    operation_id=op.id,
                    attempt_number=at.attempt_number,
                    status_code=at.status_code,
                )
            )
        if op.receipt_reference:
            steps.append(
                _step(
                    "downstream_receipt",
                    "partner_receipt",
                    op.receipt_reference,
                    op.delivered_at,
                    op.state,
                    # The partner's response carries no correlation ID; this is the
                    # X-Correlation-ID the accepted request was sent with.
                    sent_cid,
                    operation_id=op.id,
                    correlation_source="x_correlation_id_sent",
                )
            )
    stages = {st["stage"] for st in steps}
    gaps = []
    if doc.review_state == "approved" and "outbox_event" not in stages:
        gaps.append("approved but no outbox event")
    if "outbox_event" in stages and "delivery_operation" not in stages:
        gaps.append("outbox event without a delivery operation")
    if doc.delivery_state in ("delivered", "reconciled") and "downstream_receipt" not in stages:
        gaps.append("delivered without a receipt")
    return {
        "document_id": str(doc.id),
        "steps": steps,
        "correlation_ids": list(
            dict.fromkeys(st["correlation_id"] for st in steps if st["correlation_id"])
        ),
        "gaps": gaps,
    }
