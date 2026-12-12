"""Learning data (Phase 5): immutable dataset snapshots built from governed review feedback.

Examples are references plus a content hash, not copies of values. A dataset version is built and
frozen in one transaction; it is never edited afterwards (append-only triggers).
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from intakeflow.core.db import Base
from intakeflow.core.jsontype import JSONB


class AiDataset(Base):
    __tablename__ = "ai_datasets"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiDatasetVersion(Base):
    __tablename__ = "ai_dataset_versions"
    __table_args__ = (UniqueConstraint("dataset_id", "version_number"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_datasets.id"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)  # filters, split ratios, seed
    manifest_hash: Mapped[str] = mapped_column(String(64))
    report: Mapped[dict[str, Any]] = mapped_column(JSONB)  # quality report (counts, exclusions)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiDatasetExample(Base):
    __tablename__ = "ai_dataset_examples"
    __table_args__ = (UniqueConstraint("dataset_version_id", "field_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai_dataset_versions.id"), index=True
    )
    field_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("extracted_fields.id"))
    correction_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("field_corrections.id"))
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_tasks.id"))
    decision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_decisions.id"))
    label_kind: Mapped[str] = mapped_column(String(12))  # confirmed | corrected
    split: Mapped[str] = mapped_column(String(8))  # train | val | test
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("mortgage_cases.id"))
    program_code: Mapped[str] = mapped_column(String(32))
    document_type: Mapped[str] = mapped_column(String(64))
    field_name: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB)
