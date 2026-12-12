"""Controlled self-improvement (Phase 7): proposals, side-effect-free replay, release records.

An improvement proposal pairs a candidate rule version with the baseline it would replace. It can
only be released after a replay against historical cases and a second person's approval. Replays
never create evaluations, actions or events. Releases and rollbacks are append-only records.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from intakeflow.core.db import Base
from intakeflow.core.jsontype import JSONB


class ImprovementProposal(Base):
    __tablename__ = "improvement_proposals"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    title: Mapped[str] = mapped_column(String(200))
    rationale: Mapped[str] = mapped_column(String(1000))
    baseline_rule_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("rule_versions.id")
    )
    candidate_rule_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_versions.id"))
    # draft -> replayed -> released -> rolled_back (or rejected)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ReplayJob(Base):
    __tablename__ = "replay_jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("improvement_proposals.id"), index=True
    )
    as_of: Mapped[date] = mapped_column(Date)
    selection: Mapped[dict[str, Any]] = mapped_column(JSONB)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReplayCaseResult(Base):
    __tablename__ = "replay_case_results"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("replay_jobs.id"), index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mortgage_cases.id"))
    baseline_matched: Mapped[bool | None] = mapped_column(Boolean)
    candidate_matched: Mapped[bool] = mapped_column(Boolean)
    baseline_actions: Mapped[list[Any]] = mapped_column(JSONB)
    candidate_actions: Mapped[list[Any]] = mapped_column(JSONB)
    changed: Mapped[bool] = mapped_column(Boolean)


class ReleaseRecord(Base):
    """One release or rollback decision. Append-only."""

    __tablename__ = "release_records"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("improvement_proposals.id"), index=True
    )
    kind: Mapped[str] = mapped_column(String(12))  # release | rollback
    from_rule_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("rule_versions.id"))
    to_rule_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_versions.id"))
    replay_job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("replay_jobs.id"))
    approved_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
