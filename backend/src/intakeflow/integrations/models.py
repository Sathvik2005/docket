import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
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

# Keep in sync with states.DEDUPE_STATES (asserted by tests/integrations/test_models.py).
DEDUPE_STATES_SQL = (
    "state IN ('accepted', 'queued', 'processing', 'processed', 'retry_scheduled', "
    "'dead_lettered', 'replayed', 'resolved')"
)


class Partner(Base):
    """An external system that sends us webhooks and/or receives deliveries.

    Secrets are never stored: `*_secret_ref` name an environment variable (or,
    in production, a secret-manager key) that holds the value.
    """

    __tablename__ = "partners"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    # Globally unique: it is the path segment of the webhook URL.
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    base_url: Mapped[str | None] = mapped_column(String(500))
    auth_secret_ref: Mapped[str | None] = mapped_column(String(100))
    inbound_hmac_secret_ref: Mapped[str | None] = mapped_column(String(100))
    rate_limit_per_sec: Mapped[int | None] = mapped_column(Integer)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012


class InboundEvent(Base):
    """One HTTP delivery of a partner webhook, accepted or not.

    Rejected, duplicate and conflicting deliveries are rows too (without a
    payload), so forged or misbehaving traffic stays visible. Only rows in a
    dedupe state hold the `(partner_id, partner_event_id)` slot.
    """

    __tablename__ = "inbound_events"
    __table_args__ = (
        Index(
            "uq_inbound_events_partner_event",
            "partner_id",
            "partner_event_id",
            unique=True,
            postgresql_where=text(DEDUPE_STATES_SQL),
        ),
        Index("ix_inbound_events_tenant_received", "tenant_id", "received_at"),
        Index("ix_inbound_events_partner_reference", "partner_id", "business_reference"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    partner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partners.id"))
    partner_event_id: Mapped[str | None] = mapped_column(String(128))
    event_type: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(32))
    # verified | missing_signature | invalid_signature | stale_timestamp | not_checked
    auth_outcome: Mapped[str] = mapped_column(String(32))
    signature_valid: Mapped[bool] = mapped_column(Boolean, default=False)
    timestamp_skew_s: Mapped[int | None] = mapped_column(Integer)
    payload_sha256: Mapped[str | None] = mapped_column(String(64))
    payload_size_bytes: Mapped[int | None] = mapped_column(Integer)
    # Retained only for accepted events, access-controlled, purged after retention.
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    payload_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(String(64))
    http_status: Mapped[int] = mapped_column(Integer)
    # user agent, signed timestamp, content length; never headers wholesale.
    delivery_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'")
    )
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inbound_events.id"))
    delivery_count: Mapped[int] = mapped_column(Integer, default=1)
    last_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Normalized business key (claim reference). Business linking, not webhook dedupe.
    business_reference: Mapped[str | None] = mapped_column(String(100))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    document_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_versions.id", use_alter=True, name="fk_inbound_events_version")
    )
    # created_document | new_version | linked_existing | acknowledged
    normalized_outcome: Mapped[str | None] = mapped_column(String(32))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error_category: Mapped[str | None] = mapped_column(String(32))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("processing_jobs.id"))
    replay_count: Mapped[int] = mapped_column(Integer, default=0)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012
