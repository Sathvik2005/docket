"""Read-only views of classification and extraction results for a document."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core.db import get_session
from intakeflow.core.errors import AppError
from intakeflow.documents.models import Document, DocumentVersion, ProcessingAttempt
from intakeflow.extraction.models import ClassificationRun, ExtractedField, ExtractionResult
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned
from intakeflow.schemas.models import SchemaVersion

router = APIRouter(prefix="/documents", tags=["results"])
DbSession = Annotated[Session, Depends(get_session)]
Reader = Annotated[Principal, Depends(require(P.DOCUMENTS_READ))]


class FieldOut(BaseModel):
    id: uuid.UUID
    name: str
    raw_value: str | None
    normalized_value: Any
    confidence: float | None
    confidence_source: str | None
    page: int | None
    bbox: list[float] | None
    # Present only for callers allowed to see document content (documents:download).
    source_text: str | None
    method: str
    validation_status: str
    validation_messages: list[dict[str, Any]]
    review_required: bool
    review_reasons: list[str]


class ResultOut(BaseModel):
    id: uuid.UUID
    document_version_id: uuid.UUID
    attempt_id: uuid.UUID
    processing_version: str
    instance_id: str
    document_type: str
    identity_state: str
    pages: list[int]
    grades: dict[str, str]
    routing: str
    hold_reasons: list[str]
    completeness: str
    schema_version_id: uuid.UUID | None
    schema_version_number: int | None
    extractor_version: str | None
    confidence_source: str | None
    record_findings: list[dict[str, Any]]
    review_required: bool
    review_reasons: list[str]
    is_current: bool
    created_at: datetime
    fields: list[FieldOut]


def _version_id(s: Session, doc: Document, version_id: uuid.UUID | None) -> uuid.UUID:
    if version_id is None:
        if doc.current_version_id is None:
            raise AppError(404, "not_found", "Not found")
        return doc.current_version_id
    v = s.get(DocumentVersion, version_id)
    if v is None or v.document_id != doc.id:
        raise AppError(404, "not_found", "Not found")
    return v.id


@router.get("/{document_id}/results", response_model=list[ResultOut])
def list_results(
    document_id: uuid.UUID,
    s: DbSession,
    principal: Reader,
    version_id: uuid.UUID | None = None,
    attempt_id: Annotated[uuid.UUID | None, Query(description="a specific attempt")] = None,
) -> list[ResultOut]:
    """Current results of a version (default: the current version), or one attempt's."""
    doc = get_owned(s, Document, document_id, principal)
    vid = _version_id(s, doc, version_id)
    stmt = select(ExtractionResult).where(ExtractionResult.document_version_id == vid)
    stmt = (
        stmt.where(ExtractionResult.attempt_id == attempt_id)
        if attempt_id
        else stmt.where(ExtractionResult.is_current)
    )
    show_source = principal.has(P.DOCUMENTS_DOWNLOAD)
    out = []
    for r in s.scalars(stmt.order_by(ExtractionResult.instance_id)):
        attempt = s.get(ProcessingAttempt, r.attempt_id)
        assert attempt is not None
        sv = s.get(SchemaVersion, r.schema_version_id) if r.schema_version_id else None
        fields = s.scalars(
            select(ExtractedField)
            .where(ExtractedField.result_id == r.id)
            .order_by(ExtractedField.position)
        )
        out.append(
            ResultOut(
                id=r.id,
                document_version_id=r.document_version_id,
                attempt_id=r.attempt_id,
                processing_version=attempt.processing_version,
                instance_id=r.instance_id,
                document_type=r.document_type,
                identity_state=r.identity_state,
                pages=r.pages,
                grades=r.grades,
                routing=r.routing,
                hold_reasons=r.hold_reasons,
                completeness=r.completeness,
                schema_version_id=r.schema_version_id,
                schema_version_number=sv.version_number if sv else None,
                extractor_version=r.extractor_version,
                confidence_source=r.confidence_source,
                record_findings=r.record_findings,
                review_required=r.review_required,
                review_reasons=r.review_reasons,
                is_current=r.is_current,
                created_at=r.created_at,
                fields=[
                    FieldOut(
                        id=f.id,
                        name=f.name,
                        raw_value=f.raw_value,
                        normalized_value=f.normalized_value,
                        confidence=f.confidence,
                        confidence_source=r.confidence_source,
                        page=f.page,
                        bbox=f.bbox,
                        source_text=f.source_text if show_source else None,
                        method=f.method,
                        validation_status=f.validation_status,
                        validation_messages=f.validation_messages,
                        review_required=f.review_required,
                        review_reasons=f.review_reasons,
                    )
                    for f in fields
                ],
            )
        )
    return out


@router.get("/{document_id}/classification")
def get_classification(
    document_id: uuid.UUID,
    s: DbSession,
    principal: Reader,
    version_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """The six-decision inventory of the latest successful attempt (evidence is masked)."""
    doc = get_owned(s, Document, document_id, principal)
    vid = _version_id(s, doc, version_id)
    run = s.scalar(
        select(ClassificationRun)
        .join(ProcessingAttempt, ProcessingAttempt.id == ClassificationRun.attempt_id)
        .where(ClassificationRun.document_version_id == vid)
        .order_by(ProcessingAttempt.attempt_number.desc())
        .limit(1)
    )
    if run is None:
        raise AppError(404, "not_found", "No classification yet")
    return {
        "attempt_id": str(run.attempt_id),
        "engine_version": run.engine_version,
        "config_hash": run.config_hash,
        "hold_rate": run.hold_rate,
        "hold_rate_alarm": run.hold_rate_alarm,
        "inventory": run.inventory,
    }
