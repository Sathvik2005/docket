"""Transactional outbox, delivery operations and delivery attempts.

- `outbox_messages` are written in the approval transaction. A relay turns
  them into delivery operations; the message is marked published in the same
  transaction, so a crash in between is retried, not lost.
- `delivery_operations` carry the exact request body and a stable
  idempotency key. Workers claim them with SKIP LOCKED and a lease; every
  claim increments `claim_token`, and all worker writes are fenced on it.
- `delivery_attempts` record every try, including whether the request was
  actually sent, so "unknown outcome" is distinguishable from "never sent".
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from intakeflow.core.db import Base
from intakeflow.core.jsontype import JSONB


class OutboxMessage(Base):
    __tablename__ = "outbox_messages"
    __table_args__ = (
        Index("ix_outbox_unpublished", "created_at", postgresql_where=text("published_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    aggregate_type: Mapped[str] = mapped_column(String(32))
    aggregate_id: Mapped[uuid.UUID]
    kind: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    publish_outcome: Mapped[str | None] = mapped_column(String(64))


class DeliveryOperation(Base):
    __tablename__ = "delivery_operations"
    __table_args__ = (
        Index(
            "ix_delivery_operations_due",
            "next_attempt_at",
            postgresql_where=text("state IN ('ready', 'retry_scheduled')"),
        ),
        Index("ix_delivery_operations_tenant_state", "tenant_id", "state", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    result_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("extraction_results.id"))
    decision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_decisions.id"))
    outbox_message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("outbox_messages.id"))
    partner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partners.id"))
    operation_kind: Mapped[str] = mapped_column(String(64))
    # sha256(tenant | partner | kind | document | result): same business operation, same key.
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # ready | in_flight | retry_scheduled | delivered | dead_lettered | cancelled | reconciled
    state: Mapped[str] = mapped_column(String(32), default="ready")
    attempts: Mapped[int] = mapped_column(Integer, default=0)  # since creation or last replay
    max_attempts: Mapped[int] = mapped_column(Integer)
    max_age_s: Mapped[int] = mapped_column(Integer)
    first_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(200))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[int] = mapped_column(BigInteger, default=0)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_outcome: Mapped[str | None] = mapped_column(String(32))
    last_error_category: Mapped[str | None] = mapped_column(String(32))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    receipt_reference: Mapped[str | None] = mapped_column(String(100))
    receipt: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    replay_count: Mapped[int] = mapped_column(Integer, default=0)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dead_lettered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class DeliveryAttempt(Base):
    __tablename__ = "delivery_attempts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    operation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("delivery_operations.id"), index=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer)  # over the operation's whole life
    claim_token: Mapped[int] = mapped_column(BigInteger)
    worker_id: Mapped[str] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    status_code: Mapped[int | None] = mapped_column(Integer)
    # running | success | transient | rate_limited | permanent | auth | unknown | abandoned | stale
    outcome: Mapped[str] = mapped_column(String(32), default="running")
    retry_after_s: Mapped[float | None] = mapped_column(Float)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error_category: Mapped[str | None] = mapped_column(String(32))
    error_code: Mapped[str | None] = mapped_column(String(64))
    response_excerpt_redacted: Mapped[str | None] = mapped_column(String(300))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
