"""Intelligence domain (Phase 2): entities, append-only events and bitemporal facts.

Time semantics: *valid time* is when something was true/effective in the world; *recorded time* is
when IntakeFlow learned it. Events and facts are never edited; corrections are new rows linked to
the ones they replace, so any past state can be reconstructed "as of" a valid date and a known-at
date. Payloads hold IDs and non-sensitive values only (never source text).
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    Float,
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


class Entity(Base):
    """A resolved real-world party/thing, shared across cases (e.g. a borrower on two loans)."""

    __tablename__ = "entities"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    entity_type: Mapped[str] = mapped_column(String(24))  # borrower | property | organization
    display_name: Mapped[str] = mapped_column(String(200))  # sensitive: never log
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EntityIdentifier(Base):
    """Opaque keyed hash of an external identifier, used only for resolution; never returned."""

    __tablename__ = "entity_identifiers"
    __table_args__ = (UniqueConstraint("tenant_id", "scheme", "value_hash"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    entity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id"), index=True)
    scheme: Mapped[str] = mapped_column(String(32))
    value_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EntityRelationship(Base):
    __tablename__ = "entity_relationships"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    from_entity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id"), index=True)
    to_entity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id"), index=True)
    relationship_type: Mapped[str] = mapped_column(String(48))
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MortgageEvent(Base):
    """Append-only event. Only verification fields may change, and only via the guard trigger."""

    __tablename__ = "mortgage_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "chain_seq"),
        Index("ix_mortgage_events_case_valid", "case_id", "valid_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mortgage_cases.id"))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("entities.id"))
    event_type: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(32))  # manual | document | system
    valid_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str | None] = mapped_column(String(64))
    confidence: Mapped[float | None] = mapped_column(Float)
    uncertainty: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    supersedes_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("mortgage_events.id"))
    # Mutable via guard trigger only:
    verification_status: Mapped[str] = mapped_column(String(16), default="unverified")
    verified_by: Mapped[str | None] = mapped_column(String(64))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Tamper evidence: per-tenant hash chain over the immutable fields.
    chain_seq: Mapped[int] = mapped_column(Integer)
    prev_hash: Mapped[str] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64))


class EventEvidence(Base):
    """Where in which document an event is supported. Location only: never source text."""

    __tablename__ = "event_evidence"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mortgage_events.id"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"))
    page: Mapped[int | None] = mapped_column(Integer)
    region: Mapped[list[float] | None] = mapped_column(JSONB)  # [x0, y0, x1, y1]


class TemporalFact(Base):
    """A claim about an entity with valid-time range and the time we recorded it. Immutable."""

    __tablename__ = "temporal_facts"
    __table_args__ = (Index("ix_temporal_facts_entity_type", "entity_id", "fact_type"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    entity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("entities.id"))
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("mortgage_cases.id"))
    fact_type: Mapped[str] = mapped_column(String(64))  # e.g. income.monthly_gross
    value: Mapped[dict[str, Any]] = mapped_column(JSONB)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("mortgage_events.id"))
    actor_id: Mapped[str | None] = mapped_column(String(64))


class FactCorrection(Base):
    """`fact_id` stopped being believed at `recorded_at`; `replacement_id` (if any) replaces it."""

    __tablename__ = "fact_corrections"
    __table_args__ = (UniqueConstraint("fact_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    fact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("temporal_facts.id"))
    replacement_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("temporal_facts.id"))
    reason: Mapped[str] = mapped_column(String(300))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_id: Mapped[str | None] = mapped_column(String(64))
