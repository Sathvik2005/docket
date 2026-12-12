"""Idempotency keys for client-initiated creates (e.g. `POST /documents`).

Same key + same request hash → the original result. Same key + different
request → 409. Scoped per tenant and operation.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from intakeflow.core.db import Base
from intakeflow.core.errors import AppError

KEY_PATTERN = r"^[A-Za-z0-9._:-]{8,128}$"


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (UniqueConstraint("tenant_id", "scope", "key"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    scope: Mapped[str] = mapped_column(String(64))
    key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[uuid.UUID]
    response_status: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def lookup(
    session: Session, tenant_id: uuid.UUID, scope: str, key: str, request_hash: str
) -> IdempotencyRecord | None:
    rec = session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.tenant_id == tenant_id,
            IdempotencyRecord.scope == scope,
            IdempotencyRecord.key == key,
        )
    )
    if rec is not None and rec.request_hash != request_hash:
        raise AppError(
            409, "idempotency_conflict", "Idempotency-Key was already used for a different request"
        )
    return rec
