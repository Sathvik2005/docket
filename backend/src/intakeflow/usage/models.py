"""Provider usage, one row per pipeline stage per processing attempt.

`usage_kind` keeps the three kinds of numbers apart:
- `actual`: units the provider reported for this call;
- `estimated`: units we estimated for a hosted provider that reported none;
- `synthetic`: a local deterministic provider, which has no bill.
Estimated tokens are always labelled as estimates (`estimated_input_tokens`,
characters / 4), and `estimated_cost` is an estimate from the versioned
pricing file, never a provider invoice.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from intakeflow.core.db import Base
from intakeflow.core.jsontype import JSONB


class ProviderUsageRecord(Base):
    __tablename__ = "provider_usage_records"
    __table_args__ = (Index("ix_provider_usage_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    attempt_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("processing_attempts.id"), index=True)
    document_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id"))
    stage: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(64))
    provider_version: Mapped[str] = mapped_column(String(64))
    usage_kind: Mapped[str] = mapped_column(String(16))  # actual | estimated | synthetic
    units: Mapped[dict[str, Any]] = mapped_column(JSONB)
    estimated_input_tokens: Mapped[int | None] = mapped_column(Integer)
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    currency: Mapped[str] = mapped_column(String(3))
    cost_basis: Mapped[str] = mapped_column(String(32))  # local_no_charge | priced | no_pricing
    pricing_version: Mapped[str] = mapped_column(String(64))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
