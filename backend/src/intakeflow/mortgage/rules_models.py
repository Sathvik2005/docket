"""Knowledge and rules domain (Phase 4): guideline sources, versioned rules, evaluations, actions.

A rule is data (a validated JSON condition tree plus a list of actions), never code. It can only
be approved with a cited guideline section, passing test cases and an approver who is not its
author. Evaluations and action outcomes are append-only.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from intakeflow.core.db import Base
from intakeflow.core.jsontype import JSONB


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class GuidelineSource(Base):
    __tablename__ = "guideline_sources"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    code: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    authority: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = _now()


class GuidelineVersion(Base):
    __tablename__ = "guideline_versions"
    __table_args__ = (UniqueConstraint("source_id", "label"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("guideline_sources.id"), index=True)
    label: Mapped[str] = mapped_column(String(64))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft|approved|retired
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _now()


class GuidelineSection(Base):
    """A reference into a guideline version with a short human-written summary (no copied text)."""

    __tablename__ = "guideline_sections"
    __table_args__ = (UniqueConstraint("version_id", "section_ref"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("guideline_versions.id"), index=True)
    section_ref: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(String(600))


class RuleDefinition(Base):
    __tablename__ = "rule_definitions"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = _now()


class RuleVersion(Base):
    __tablename__ = "rule_versions"
    __table_args__ = (UniqueConstraint("rule_id", "version_number"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    rule_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_definitions.id"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    # draft -> pending_approval -> approved -> retired. Content is frozen once not draft.
    status: Mapped[str] = mapped_column(String(20), default="draft")
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    config_hash: Mapped[str] = mapped_column(String(64))
    guideline_section_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("guideline_sections.id")
    )
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class RuleApplicability(Base):
    """Explicit applicability. A null column means "any". All non-null columns must match."""

    __tablename__ = "rule_applicability"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    rule_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_versions.id"), index=True)
    program_code: Mapped[str | None] = mapped_column(String(32))
    product_code: Mapped[str | None] = mapped_column(String(64))
    lifecycle_stage: Mapped[str | None] = mapped_column(String(40))
    jurisdiction: Mapped[str | None] = mapped_column(String(32))


class RuleTestCase(Base):
    __tablename__ = "rule_test_cases"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    rule_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_versions.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    context: Mapped[dict[str, Any]] = mapped_column(JSONB)
    expect_match: Mapped[bool] = mapped_column(Boolean)


class RuleEvaluation(Base):
    """Append-only record of one rule version evaluated against one case context."""

    __tablename__ = "rule_evaluations"
    __table_args__ = (Index("ix_rule_evaluations_case", "case_id", "evaluated_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    rule_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_versions.id"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mortgage_cases.id"))
    trigger_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("mortgage_events.id"))
    effective_date: Mapped[date] = mapped_column(Date)
    context: Mapped[dict[str, Any]] = mapped_column(JSONB)
    matched: Mapped[bool] = mapped_column(Boolean)
    trace: Mapped[list[Any]] = mapped_column(JSONB)
    evaluated_by: Mapped[str | None] = mapped_column(String(64))
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WorkflowExecution(Base):
    """An action proposed by a matched rule. Nothing runs until an authorized person executes it."""

    __tablename__ = "workflow_executions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    evaluation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_evaluations.id"), index=True)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mortgage_cases.id"), index=True)
    rule_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_versions.id"))
    action_type: Mapped[str] = mapped_column(String(32))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(
        String(16), default="proposed"
    )  # proposed|executed|dismissed
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _now()


class WorkflowOutcome(Base):
    __tablename__ = "workflow_outcomes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_executions.id"), unique=True
    )
    outcome: Mapped[str] = mapped_column(String(16))  # executed | dismissed
    note: Mapped[str] = mapped_column(String(300))
    actor_id: Mapped[str | None] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
