"""Tenant scoping helpers. Every tenant-owned read goes through these."""

import uuid
from typing import Any

from sqlalchemy import Select
from sqlalchemy.orm import InstrumentedAttribute, Session

from intakeflow.core.errors import AppError
from intakeflow.identity.deps import Principal


def scoped(
    stmt: Select[Any], column: InstrumentedAttribute[Any], principal: Principal
) -> Select[Any]:
    return stmt.where(column == principal.tenant_id)


def get_owned[T](session: Session, model: type[T], entity_id: uuid.UUID, principal: Principal) -> T:
    """Fetch by ID within the principal's tenant.

    Another tenant's row is reported as 404, exactly like a missing row, so
    IDs from other tenants can't be probed.
    """
    obj = session.get(model, entity_id)
    if obj is None or getattr(obj, "tenant_id", None) != principal.tenant_id:
        raise AppError(404, "not_found", "Not found")
    return obj
