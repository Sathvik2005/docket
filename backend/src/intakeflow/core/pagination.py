"""Opaque keyset cursors over (created_at, id), newest first."""

import base64
import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, or_
from sqlalchemy.orm import InstrumentedAttribute

from intakeflow.core.errors import AppError

MAX_LIMIT = 200


def encode(created_at: datetime, id_: uuid.UUID) -> str:
    raw = json.dumps([created_at.isoformat(), str(id_)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        ts, id_ = json.loads(raw)
        return datetime.fromisoformat(ts), uuid.UUID(id_)
    except (ValueError, TypeError) as exc:
        raise AppError(400, "invalid_cursor", "Invalid pagination cursor") from exc


def apply(
    stmt: Select[Any],
    created_col: InstrumentedAttribute[Any],
    id_col: InstrumentedAttribute[Any],
    cursor: str | None,
    limit: int,
) -> Select[Any]:
    if cursor:
        ts, id_ = decode(cursor)
        stmt = stmt.where(or_(created_col < ts, and_(created_col == ts, id_col < id_)))
    return stmt.order_by(created_col.desc(), id_col.desc()).limit(min(limit, MAX_LIMIT) + 1)
