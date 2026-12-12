"""Classification runs, extraction results and extracted fields.

All three are append-only per attempt. `extraction_results.is_current` marks
the results of the latest *successful* attempt for a document version; it
moves only in the transaction that records a success, so a failed
reprocessing never displaces the last good result.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from intakeflow.core.db import Base
from intakeflow.core.jsontype import JSONB


class ClassificationRun(Base):
    """The six-decision inventory for one attempt (evidence snippets are masked)."""

    __tablename__ = "classification_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    attempt_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("processing_attempts.id"), unique=True)
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_versions.id"), index=True
    )
    engine_version: Mapped[str] = mapped_column(String(64))
    config_hash: Mapped[str] = mapped_column(String(64))
    profile_versions: Mapped[dict[str, Any]] = mapped_column(JSONB)
    hold_rate: Mapped[float] = mapped_column(Float)
    hold_rate_alarm: Mapped[bool] = mapped_column(Boolean)
    inventory: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExtractionResult(Base):
    """One classified instance of a document version and what was extracted from it."""

    __tablename__ = "extraction_results"
    __table_args__ = (
        Index(
            "ix_extraction_results_current",
            "document_version_id",
            postgresql_where=text("is_current"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    document_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id"))
    attempt_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("processing_attempts.id"), index=True)
    instance_id: Mapped[str] = mapped_column(String(32))
    document_type: Mapped[str] = mapped_column(String(64))
    identity_state: Mapped[str] = mapped_column(String(32))
    pages: Mapped[list[int]] = mapped_column(JSONB)
    grades: Mapped[dict[str, str]] = mapped_column(JSONB)  # decision -> grade level
    routing: Mapped[str] = mapped_column(String(32))
    hold_reasons: Mapped[list[str]] = mapped_column(JSONB)
    completeness: Mapped[str] = mapped_column(String(32))
    schema_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("schema_versions.id"))
    extractor_version: Mapped[str | None] = mapped_column(String(64))
    confidence_source: Mapped[str | None] = mapped_column(
        String(32)
    )  # synthetic | provider_reported
    record_findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    review_required: Mapped[bool] = mapped_column(Boolean)
    review_reasons: Mapped[list[str]] = mapped_column(JSONB)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExtractedField(Base):
    __tablename__ = "extracted_fields"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    result_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("extraction_results.id"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    position: Mapped[int] = mapped_column(Integer)
    raw_value: Mapped[str | None] = mapped_column(String(1000))
    normalized_value: Mapped[Any] = mapped_column(JSONB, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float)
    page: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list[float] | None] = mapped_column(JSONB)
    # Access-controlled (documents:download) and never logged.
    source_text: Mapped[str | None] = mapped_column(String(300))
    method: Mapped[str] = mapped_column(String(64))
    validation_status: Mapped[str] = mapped_column(String(16))
    validation_messages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    review_required: Mapped[bool] = mapped_column(Boolean)
    review_reasons: Mapped[list[str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
