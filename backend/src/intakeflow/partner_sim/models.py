"""Tables of the simulated partner. Prefix `sim_`; the main app never reads them directly,
only through the sim's HTTP endpoints (docs/design/03 §partner_sim)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from intakeflow.core.db import Base
from intakeflow.core.jsontype import JSONB


class SimClaim(Base):
    """A business record the partner accepted. Exactly one per stored idempotency key."""

    __tablename__ = "sim_claims"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    claim_number: Mapped[str] = mapped_column(String(32), unique=True)
    # Not unique: a real partner accepts the same document twice under two different keys.
    # That is exactly the duplicate business effect reconciliation must be able to detect.
    external_document_id: Mapped[str] = mapped_column(String(128), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class SimIdempotencyRecord(Base):
    __tablename__ = "sim_idempotency_records"

    idempotency_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    request_sha256: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int] = mapped_column(Integer)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sim_claims.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SimScenario(Base):
    """The active fault-injection scenario. One row named `active`; absent means success."""

    __tablename__ = "sim_scenarios"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    mode: Mapped[str] = mapped_column(String(32))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # NULL = applies until changed; otherwise decremented atomically per faulted request.
    remaining_failures: Mapped[int | None] = mapped_column(Integer)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SimRequestLog(Base):
    """Every POST /claims the partner saw and what it did with it: the evidence trail for
    attempt counts in the failure laboratory. Never stores the request body."""

    __tablename__ = "sim_request_log"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), Identity(), primary_key=True
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), index=True)
    request_sha256: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32))
    status_code: Mapped[int | None] = mapped_column(Integer)
    scenario_mode: Mapped[str | None] = mapped_column(String(32))
    claim_number: Mapped[str | None] = mapped_column(String(32))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
