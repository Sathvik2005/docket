import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Header, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.audit.models import AuditEvent
from intakeflow.core import pagination
from intakeflow.core.config import Settings, get_settings
from intakeflow.core.db import get_session
from intakeflow.core.errors import AppError
from intakeflow.core.idempotency import KEY_PATTERN
from intakeflow.documents import service
from intakeflow.documents.models import (
    Document,
    DocumentVersion,
    LifecycleEvent,
    ProcessingAttempt,
    StoredFile,
)
from intakeflow.documents.states import display_status
from intakeflow.documents.validation import validate_upload
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned
from intakeflow.storage.base import Storage, StorageError
from intakeflow.storage.deps import get_storage

router = APIRouter(prefix="/documents", tags=["documents"])

DbSession = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
StorageDep = Annotated[Storage, Depends(get_storage)]


class FileOut(BaseModel):
    sha256: str
    size_bytes: int
    mime_type: str
    original_filename: str
    page_count: int


class AttemptOut(BaseModel):
    id: uuid.UUID
    attempt_number: int
    status: str
    processing_version: str
    stage_reached: str | None
    error_category: str | None
    error_code: str | None
    error_detail_safe: str | None
    started_at: datetime
    finished_at: datetime | None


class VersionOut(BaseModel):
    id: uuid.UUID
    version_number: int
    processing_state: str
    source: str
    created_at: datetime
    file: FileOut
    attempts: list[AttemptOut] | None = None


class DocumentOut(BaseModel):
    id: uuid.UUID
    status: str = Field(description="Derived display status; see docs/design/02")
    processing_state: str
    review_state: str
    delivery_state: str
    title: str
    external_reference: str | None
    possible_duplicate_of: uuid.UUID | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    correlation_id: str | None
    current_version: VersionOut | None


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    next_cursor: str | None


def _version_out(s: Session, v: DocumentVersion, with_attempts: bool = False) -> VersionOut:
    f = s.get(StoredFile, v.stored_file_id)
    assert f is not None
    attempts = None
    if with_attempts:
        attempts = [
            AttemptOut.model_validate(a, from_attributes=True)
            for a in s.scalars(
                select(ProcessingAttempt)
                .where(ProcessingAttempt.document_version_id == v.id)
                .order_by(ProcessingAttempt.attempt_number)
            )
        ]
    return VersionOut(
        id=v.id,
        version_number=v.version_number,
        processing_state=v.processing_state,
        source=v.source,
        created_at=v.created_at,
        file=FileOut.model_validate(f, from_attributes=True),
        attempts=attempts,
    )


def _doc_out(s: Session, d: Document) -> DocumentOut:
    v = s.get(DocumentVersion, d.current_version_id) if d.current_version_id else None
    processing = v.processing_state if v else "received"
    return DocumentOut(
        id=d.id,
        status=display_status(
            processing, d.review_state, d.delivery_state, d.archived_at is not None
        ),
        processing_state=processing,
        review_state=d.review_state,
        delivery_state=d.delivery_state,
        title=d.title,
        external_reference=d.external_reference,
        possible_duplicate_of=d.possible_duplicate_of_id,
        archived_at=d.archived_at,
        created_at=d.created_at,
        updated_at=d.updated_at,
        correlation_id=d.correlation_id,
        current_version=_version_out(s, v) if v else None,
    )


async def _read_upload(request: Request, file: UploadFile, settings: Settings) -> bytes:
    declared_len = request.headers.get("content-length")
    if (
        declared_len
        and declared_len.isdigit()
        and int(declared_len) > settings.max_upload_bytes + 64 * 1024
    ):
        raise AppError(413, "payload_too_large", "File is too large")
    data = await file.read(settings.max_upload_bytes + 1)
    return data


def _accepted(s: Session, doc: Document, replayed: bool = False) -> JSONResponse:
    s.flush()
    s.refresh(doc)
    body = _doc_out(s, doc).model_dump(mode="json")
    return JSONResponse(
        body,
        status_code=200 if replayed else 202,
        headers={
            "Location": f"/api/v1/documents/{doc.id}",
            **({"Idempotent-Replayed": "true"} if replayed else {}),
        },
    )


@router.post(
    "",
    status_code=202,
    response_model=DocumentOut,
    responses={200: {"description": "Idempotent replay of an earlier request"}},
)
async def upload_document(
    request: Request,
    s: DbSession,
    settings: SettingsDep,
    storage: StorageDep,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_UPLOAD))],
    file: UploadFile,
    external_reference: Annotated[str | None, Form(max_length=100, pattern=r"^[\w./:#-]+$")] = None,
    idempotency_key: Annotated[str | None, Header(pattern=KEY_PATTERN)] = None,
) -> JSONResponse:
    """Accept a document. 202 means durably recorded and queued, not processed."""
    try:
        data = await _read_upload(request, file, settings)
        upload = validate_upload(
            data,
            file.filename,
            file.content_type,
            max_bytes=settings.max_upload_bytes,
            max_pdf_pages=settings.max_pdf_pages,
            max_image_pixels=settings.max_image_pixels,
        )
    except AppError as exc:
        # Counted for the upload acceptance rate; the file name and content are not recorded.
        audit.record_independent(
            principal.actor,
            "document.upload_rejected",
            outcome="failed",
            entity_type="document",
            reason_code=exc.code,
            details={"status": exc.status, "declared_mime_type": (file.content_type or "")[:100]},
        )
        raise
    result = service.ingest(
        s, storage, settings, principal, upload, external_reference, idempotency_key
    )
    return _accepted(s, result.document, result.replayed)


@router.get("", response_model=DocumentPage)
def list_documents(
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_READ))],
    status: Annotated[str | None, Query(max_length=32)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = 50,
) -> DocumentPage:
    stmt = select(Document).where(Document.tenant_id == principal.tenant_id)
    if not include_archived:
        stmt = stmt.where(Document.archived_at.is_(None))
    if q:
        like = f"%{q.replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(or_(Document.external_reference.ilike(like), Document.title.ilike(like)))
    if created_from:
        stmt = stmt.where(Document.created_at >= created_from)
    if created_to:
        stmt = stmt.where(Document.created_at < created_to)
    items: list[DocumentOut] = []
    next_cursor = None
    # Status is derived, so it is filtered after mapping; keep paging until the page fills.
    page_cursor = cursor
    while len(items) < limit:
        rows = list(
            s.scalars(pagination.apply(stmt, Document.created_at, Document.id, page_cursor, limit))
        )
        more = len(rows) > limit
        rows = rows[:limit]
        for d in rows:
            out = _doc_out(s, d)
            if status is None or out.status == status:
                items.append(out)
                if len(items) == limit:
                    next_cursor = pagination.encode(d.created_at, d.id)
                    break
        if not more or not rows:
            break
        page_cursor = pagination.encode(rows[-1].created_at, rows[-1].id)
        if len(items) < limit:
            continue
    return DocumentPage(items=items, next_cursor=next_cursor)


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(
    document_id: uuid.UUID,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_READ))],
) -> DocumentOut:
    return _doc_out(s, get_owned(s, Document, document_id, principal))


@router.get("/{document_id}/versions", response_model=list[VersionOut])
def list_versions(
    document_id: uuid.UUID,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_READ))],
) -> list[VersionOut]:
    doc = get_owned(s, Document, document_id, principal)
    versions = s.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.version_number)
    )
    return [_version_out(s, v, with_attempts=True) for v in versions]


@router.post("/{document_id}/versions", status_code=202, response_model=DocumentOut)
async def upload_version(
    document_id: uuid.UUID,
    request: Request,
    s: DbSession,
    settings: SettingsDep,
    storage: StorageDep,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_UPLOAD))],
    file: UploadFile,
) -> JSONResponse:
    doc = get_owned(s, Document, document_id, principal)
    data = await _read_upload(request, file, settings)
    upload = validate_upload(
        data,
        file.filename,
        file.content_type,
        max_bytes=settings.max_upload_bytes,
        max_pdf_pages=settings.max_pdf_pages,
        max_image_pixels=settings.max_image_pixels,
    )
    service.add_version(s, storage, settings, principal, doc, upload)
    return _accepted(s, doc)


@router.get("/{document_id}/versions/{version_id}/content")
def download_version(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    s: DbSession,
    storage: StorageDep,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_DOWNLOAD))],
) -> Response:
    doc = get_owned(s, Document, document_id, principal)
    v = s.get(DocumentVersion, version_id)
    if v is None or v.document_id != doc.id:
        raise AppError(404, "not_found", "Not found")
    f = s.get(StoredFile, v.stored_file_id)
    assert f is not None
    try:
        data = storage.read(f.storage_key)
    except StorageError as exc:
        raise AppError(
            503, "storage_unavailable", "Document storage is temporarily unavailable"
        ) from exc
    audit.record(
        s,
        principal.actor,
        "document.downloaded",
        entity_type="document",
        entity_id=doc.id,
        details={"version_id": str(v.id)},
    )
    return Response(
        data,
        media_type=f.mime_type,
        headers={
            "Content-Disposition": f'attachment; filename="{f.original_filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


class ReprocessRequest(BaseModel):
    version_id: uuid.UUID | None = None
    reason: str = Field(min_length=3, max_length=500)


@router.post("/{document_id}/process", status_code=202, response_model=DocumentOut)
def reprocess_document(
    document_id: uuid.UUID,
    body: ReprocessRequest,
    s: DbSession,
    settings: SettingsDep,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_REPROCESS))],
) -> JSONResponse:
    """Start a new processing attempt. Earlier attempts and results are preserved."""
    doc = get_owned(s, Document, document_id, principal)
    vid = body.version_id or doc.current_version_id
    v = s.get(DocumentVersion, vid, with_for_update=True) if vid else None
    if v is None or v.document_id != doc.id:
        raise AppError(404, "not_found", "Not found")
    service.reprocess(s, settings, principal, doc, v, body.reason)
    return _accepted(s, doc)


class ArchiveRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/{document_id}/archive", response_model=DocumentOut)
def archive_document(
    document_id: uuid.UUID,
    body: ArchiveRequest,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_ARCHIVE))],
) -> DocumentOut:
    doc = get_owned(s, Document, document_id, principal)
    service.archive(s, principal, doc, body.reason)
    s.flush()
    return _doc_out(s, doc)


class TimelineEntry(BaseModel):
    at: datetime
    kind: str  # lifecycle | audit
    entity_type: str | None
    entity_id: str | None
    machine: str | None = None
    action: str | None = None
    from_state: str | None
    to_state: str | None
    cause: str | None
    actor_type: str
    actor_id: str | None
    correlation_id: str | None
    outcome: str | None = None
    details: dict[str, Any] | None = None


@router.get("/{document_id}/timeline", response_model=list[TimelineEntry])
def document_timeline(
    document_id: uuid.UUID,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.DOCUMENTS_READ))],
) -> list[TimelineEntry]:
    doc = get_owned(s, Document, document_id, principal)
    entries = [
        TimelineEntry(
            at=e.created_at,
            kind="lifecycle",
            entity_type=e.entity_type,
            entity_id=str(e.entity_id),
            machine=e.machine,
            from_state=e.from_state,
            to_state=e.to_state,
            cause=e.cause,
            actor_type=e.actor_type,
            actor_id=e.actor_id,
            correlation_id=e.correlation_id,
        )
        for e in s.scalars(select(LifecycleEvent).where(LifecycleEvent.document_id == doc.id))
    ]
    entries += [
        TimelineEntry(
            at=a.created_at,
            kind="audit",
            entity_type=a.entity_type,
            entity_id=a.entity_id,
            action=a.action,
            from_state=a.from_state,
            to_state=a.to_state,
            cause=a.reason_code,
            actor_type=a.actor_type,
            actor_id=a.actor_id,
            correlation_id=a.correlation_id,
            outcome=a.outcome,
            details=a.details,
        )
        for a in s.scalars(
            select(AuditEvent).where(
                AuditEvent.tenant_id == principal.tenant_id,
                AuditEvent.entity_type == "document",
                AuditEvent.entity_id == str(doc.id),
            )
        )
    ]
    return sorted(entries, key=lambda e: (e.at, e.kind))
