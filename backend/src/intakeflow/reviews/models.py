"""Review tasks, field corrections and review decisions.

One active task (open or claimed) per document, created when a processing
result needs review and cancelled as `superseded` when a newer result
arrives. Corrections and decisions are append-only; the extracted fields
they refer to are never changed.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from intakeflow.core.db import Base
from intakeflow.core.jsontype import JSONB


class ReviewTask(Base):
    __tablename__ = "review_tasks"
    __table_args__ = (
        Index(
            "uq_review_tasks_one_active",
            "document_id",
            unique=True,
            postgresql_where=text("status in ('open', 'claimed')"),
        ),
        Index("ix_review_tasks_queue", "tenant_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    document_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id"))
    # The attempt whose (current) results this task reviews.
    attempt_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("processing_attempts.id"))
    status: Mapped[str] = mapped_column(
        String(16), default="open"
    )  # open|claimed|completed|cancelled
    reasons: Mapped[list[str]] = mapped_column(JSONB)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(32))  # decision, or cancel reason
    version: Mapped[int] = mapped_column(Integer, default=1)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class FieldCorrection(Base):
    """A reviewer's value for one extracted field. The latest row per field wins."""

    __tablename__ = "field_corrections"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    field_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("extracted_fields.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # correction | confirmation
    original_value: Mapped[str | None] = mapped_column(String(1000))
    corrected_value: Mapped[str | None] = mapped_column(String(1000))
    reason: Mapped[str | None] = mapped_column(String(500))
    corrected_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    revalidation: Mapped[dict[str, Any]] = mapped_column(JSONB)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReviewDecision(Base):
    __tablename__ = "review_decisions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    decision: Mapped[str] = mapped_column(String(32))  # approve | reject | request_correction
    reason_code: Mapped[str | None] = mapped_column(String(64))
    comment: Mapped[str | None] = mapped_column(String(1000))
    overrides: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # For approvals: the record as approved (normalized values after corrections).
    approved_record: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    decided_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    task_version_seen: Mapped[int] = mapped_column(Integer)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
