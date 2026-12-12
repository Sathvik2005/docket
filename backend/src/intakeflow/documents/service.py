"""Document ingestion and lifecycle operations.

Ordering for an upload (docs/design/06 F1, F2):
1. validate bytes (no side effects),
2. write to content-addressed storage (idempotent; failure → 503, no rows),
3. one DB transaction: stored file, document, version, job, lifecycle and
   audit rows, idempotency record. Failure → 503 and nothing is queued; the
   orphaned file is unreferenced and removed by `sweep_orphans`.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.audit.service import Actor
from intakeflow.core import idempotency
from intakeflow.core.clock import utcnow
from intakeflow.core.config import Settings
from intakeflow.core.correlation import get_correlation_id
from intakeflow.core.errors import AppError
from intakeflow.documents.lifecycle import record_transition
from intakeflow.documents.models import Document, DocumentVersion, StoredFile
from intakeflow.documents.states import ProcessingState as PS
from intakeflow.documents.validation import ValidatedUpload
from intakeflow.identity.deps import Principal
from intakeflow.jobs import queue
from intakeflow.jobs.models import ProcessingJob
from intakeflow.storage.base import Storage, StorageError, content_key

log = logging.getLogger(__name__)

PROCESS_QUEUE = "processing"
PROCESS_KIND = "process_document_version"


class Submitter(Protocol):
    """Who submits a version: a signed-in user (`Principal`) or a webhook partner,
    which has no user row (`user_id` None) and audits as actor type `partner`."""

    @property
    def tenant_id(self) -> uuid.UUID: ...
    @property
    def user_id(self) -> uuid.UUID | None: ...
    @property
    def actor(self) -> Actor: ...


@dataclass
class IngestResult:
    document: Document
    version: DocumentVersion
    replayed: bool = False


def _store(storage: Storage, tenant_id: uuid.UUID, upload: ValidatedUpload) -> str:
    key = content_key(str(tenant_id), upload.sha256)
    try:
        storage.put(key, upload.data)
    except StorageError as exc:
        log.error("storage_write_failed", extra={"error_type": str(exc)})
        raise AppError(
            503, "storage_unavailable", "Document storage is temporarily unavailable"
        ) from exc
    return key


def _find_duplicate(
    session: Session, tenant_id: uuid.UUID, sha256: str, window_days: int, exclude: uuid.UUID | None
) -> uuid.UUID | None:
    if window_days <= 0:
        return None
    since = utcnow() - timedelta(days=window_days)
    stmt = (
        select(Document.id)
        .join(DocumentVersion, DocumentVersion.document_id == Document.id)
        .join(StoredFile, StoredFile.id == DocumentVersion.stored_file_id)
        .where(
            Document.tenant_id == tenant_id,
            StoredFile.sha256 == sha256,
            Document.created_at >= since,
        )
        .order_by(Document.created_at)
        .limit(1)
    )
    if exclude is not None:
        stmt = stmt.where(Document.id != exclude)
    return session.scalar(stmt)


def _new_version(
    session: Session,
    principal: Submitter,
    document: Document,
    upload: ValidatedUpload,
    storage_key: str,
    storage_backend: str,
    settings: Settings,
    source: str,
    inbound_event_id: uuid.UUID | None = None,
) -> DocumentVersion:
    stored = StoredFile(
        tenant_id=principal.tenant_id,
        storage_backend=storage_backend,
        storage_key=storage_key,
        sha256=upload.sha256,
        size_bytes=upload.size_bytes,
        mime_type=upload.mime_type,
        declared_mime_type=upload.declared_mime_type,
        original_filename=upload.filename,
        page_count=upload.page_count,
    )
    session.add(stored)
    session.flush()
    number = (
        session.scalar(
            select(func.coalesce(func.max(DocumentVersion.version_number), 0)).where(
                DocumentVersion.document_id == document.id
            )
        )
        or 0
    ) + 1
    version = DocumentVersion(
        tenant_id=principal.tenant_id,
        document_id=document.id,
        version_number=number,
        stored_file_id=stored.id,
        processing_state=PS.RECEIVED,
        source=source,
        inbound_event_id=inbound_event_id,
        created_by=principal.user_id,
        correlation_id=get_correlation_id(),
    )
    session.add(version)
    session.flush()
    record_transition(
        session,
        tenant_id=principal.tenant_id,
        document_id=document.id,
        entity_type="document_version",
        entity_id=version.id,
        machine="processing",
        from_state=None,
        to_state=PS.RECEIVED,
        cause="upload_validated" if source == "upload" else f"{source}_validated",
        actor=principal.actor,
    )
    _enqueue_processing(session, principal, document, version, settings, cause="initial")
    document.current_version_id = version.id
    return version


def _enqueue_processing(
    session: Session,
    principal: Submitter,
    document: Document,
    version: DocumentVersion,
    settings: Settings,
    cause: str,
) -> ProcessingJob:
    try:
        with session.begin_nested():
            job = queue.enqueue(
                session,
                queue=PROCESS_QUEUE,
                kind=PROCESS_KIND,
                payload={"document_version_id": str(version.id), "cause": cause},
                max_attempts=settings.processing_max_attempts,
                tenant_id=principal.tenant_id,
                dedupe_key=f"process:{version.id}",
            )
    except IntegrityError as exc:
        raise AppError(
            409, "already_queued", "This version is already queued or being processed"
        ) from exc
    record_transition(
        session,
        tenant_id=principal.tenant_id,
        document_id=document.id,
        entity_type="document_version",
        entity_id=version.id,
        machine="processing",
        from_state=version.processing_state,
        to_state=PS.QUEUED,
        cause=f"job_created:{cause}",
        actor=principal.actor,
    )
    version.processing_state = PS.QUEUED
    return job


def request_hash(upload: ValidatedUpload, external_reference: str | None) -> str:
    return hashlib.sha256(f"{upload.sha256}|{external_reference or ''}".encode()).hexdigest()


def ingest(
    session: Session,
    storage: Storage,
    settings: Settings,
    principal: Submitter,
    upload: ValidatedUpload,
    external_reference: str | None,
    idempotency_key: str | None,
    *,
    source: str = "upload",
    inbound_event_id: uuid.UUID | None = None,
) -> IngestResult:
    req_hash = request_hash(upload, external_reference)
    if idempotency_key:
        prior = idempotency.lookup(
            session, principal.tenant_id, "documents.create", idempotency_key, req_hash
        )
        if prior is not None:
            doc = session.get(Document, prior.resource_id)
            assert doc is not None and doc.current_version_id is not None
            first = session.scalar(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == doc.id)
                .order_by(DocumentVersion.version_number)
                .limit(1)
            )
            assert first is not None
            return IngestResult(doc, first, replayed=True)

    key = _store(storage, principal.tenant_id, upload)
    duplicate_of = _find_duplicate(
        session, principal.tenant_id, upload.sha256, settings.duplicate_window_days, None
    )
    document = Document(
        tenant_id=principal.tenant_id,
        external_reference=external_reference,
        title=upload.filename,
        review_state="not_started",
        delivery_state="not_ready",
        possible_duplicate_of_id=duplicate_of,
        created_by=principal.user_id,
        correlation_id=get_correlation_id(),
    )
    session.add(document)
    session.flush()
    if idempotency_key:
        try:
            with session.begin_nested():
                session.add(
                    idempotency.IdempotencyRecord(
                        tenant_id=principal.tenant_id,
                        scope="documents.create",
                        key=idempotency_key,
                        request_hash=req_hash,
                        resource_id=document.id,
                        response_status=202,
                    )
                )
        except IntegrityError as exc:
            # A concurrent request with the same key won the race.
            raise AppError(
                409, "idempotency_in_progress", "A request with this Idempotency-Key is in progress"
            ) from exc
    version = _new_version(
        session,
        principal,
        document,
        upload,
        key,
        storage.backend,
        settings,
        source,
        inbound_event_id,
    )
    audit.record(
        session,
        principal.actor,
        "document.uploaded",
        entity_type="document",
        entity_id=document.id,
        to_state=PS.QUEUED,
        details={
            "version_id": str(version.id),
            "size_bytes": upload.size_bytes,
            "mime_type": upload.mime_type,
            "page_count": upload.page_count,
            "source": source,
            "inbound_event_id": str(inbound_event_id) if inbound_event_id else None,
            "possible_duplicate_of": str(duplicate_of) if duplicate_of else None,
        },
    )
    if duplicate_of:
        audit.record(
            session,
            principal.actor,
            "document.duplicate_flagged",
            entity_type="document",
            entity_id=document.id,
            reason_code="identical_content",
            details={"possible_duplicate_of": str(duplicate_of)},
        )
    return IngestResult(document, version)


def add_version(
    session: Session,
    storage: Storage,
    settings: Settings,
    principal: Submitter,
    document: Document,
    upload: ValidatedUpload,
    *,
    source: str = "upload",
    inbound_event_id: uuid.UUID | None = None,
) -> DocumentVersion:
    if document.archived_at is not None:
        raise AppError(409, "archived", "Document is archived")
    key = _store(storage, principal.tenant_id, upload)
    version = _new_version(
        session,
        principal,
        document,
        upload,
        key,
        storage.backend,
        settings,
        source,
        inbound_event_id,
    )
    audit.record(
        session,
        principal.actor,
        "document.version_added",
        entity_type="document",
        entity_id=document.id,
        to_state=PS.QUEUED,
        details={
            "version_id": str(version.id),
            "version_number": version.version_number,
            "source": source,
            "inbound_event_id": str(inbound_event_id) if inbound_event_id else None,
        },
    )
    return version


def reprocess(
    session: Session,
    settings: Settings,
    principal: Principal,
    document: Document,
    version: DocumentVersion,
    reason: str,
) -> ProcessingJob:
    if document.archived_at is not None:
        raise AppError(409, "archived", "Document is archived")
    if version.processing_state not in (PS.PROCESSED, PS.FAILED):
        raise AppError(409, "already_queued", "This version is already queued or being processed")
    job = _enqueue_processing(session, principal, document, version, settings, cause="reprocess")
    audit.record(
        session,
        principal.actor,
        "document.reprocess_requested",
        entity_type="document",
        entity_id=document.id,
        reason_code="operator_request",
        details={"version_id": str(version.id), "reason": reason, "job_id": str(job.id)},
    )
    return job


def archive(session: Session, principal: Principal, document: Document, reason: str) -> None:
    if document.archived_at is not None:
        return
    document.archived_at = utcnow()
    from intakeflow.reviews.service import cancel_for_archive

    cancel_for_archive(session, document.id, principal.actor)
    audit.record(
        session,
        principal.actor,
        "document.archived",
        entity_type="document",
        entity_id=document.id,
        to_state="archived",
        details={"reason": reason},
    )


def sweep_orphans(session: Session, storage: Storage, older_than: datetime) -> list[str]:
    """Delete stored objects that no database row references (e.g. after a failed upload tx)."""
    referenced = set(session.scalars(select(StoredFile.storage_key)))
    removed = []
    for key, modified in storage.iter_keys():
        if key not in referenced and modified < older_than:
            storage.delete(key)
            removed.append(key)
    if removed:
        log.info("storage_orphans_removed", extra={"count": len(removed)})
    return removed
