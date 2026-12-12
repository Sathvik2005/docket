import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core.clock import utcnow
from intakeflow.core.db import get_session
from intakeflow.core.errors import AppError
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.schemas import service
from intakeflow.schemas.models import SchemaDefinition, SchemaVersion
from intakeflow.validation.engine import validate

router = APIRouter(prefix="/schemas", tags=["schemas"])
DbSession = Annotated[Session, Depends(get_session)]


class SchemaVersionOut(BaseModel):
    id: uuid.UUID
    document_type: str
    version_number: int
    status: str
    config_hash: str
    definition: dict[str, Any]
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime


class SchemaSummary(BaseModel):
    id: uuid.UUID
    document_type: str
    active_version: int | None
    versions: list[int]


def _out(d: SchemaDefinition, v: SchemaVersion) -> SchemaVersionOut:
    return SchemaVersionOut(
        id=v.id,
        document_type=d.document_type,
        version_number=v.version_number,
        status=v.status,
        config_hash=v.config_hash,
        definition=v.definition,
        activated_at=v.activated_at,
        retired_at=v.retired_at,
        created_at=v.created_at,
    )


def _definition(s: Session, schema_id: uuid.UUID, principal: Principal) -> SchemaDefinition:
    d = s.get(SchemaDefinition, schema_id)
    if d is None or d.tenant_id != principal.tenant_id:
        raise AppError(404, "not_found", "Not found")
    return d


def _version(s: Session, d: SchemaDefinition, number: int, lock: bool = False) -> SchemaVersion:
    stmt = select(SchemaVersion).where(
        SchemaVersion.definition_id == d.id, SchemaVersion.version_number == number
    )
    v = s.scalar(stmt.with_for_update() if lock else stmt)
    if v is None:
        raise AppError(404, "not_found", "Not found")
    return v


@router.get("", response_model=list[SchemaSummary])
def list_schemas(
    s: DbSession, principal: Annotated[Principal, Depends(require(P.SCHEMAS_READ))]
) -> list[SchemaSummary]:
    out = []
    for d in s.scalars(
        select(SchemaDefinition)
        .where(SchemaDefinition.tenant_id == principal.tenant_id)
        .order_by(SchemaDefinition.document_type)
    ):
        versions = list(
            s.scalars(
                select(SchemaVersion)
                .where(SchemaVersion.definition_id == d.id)
                .order_by(SchemaVersion.version_number)
            )
        )
        active = next((v.version_number for v in versions if v.status == "active"), None)
        out.append(
            SchemaSummary(
                id=d.id,
                document_type=d.document_type,
                active_version=active,
                versions=[v.version_number for v in versions],
            )
        )
    return out


class DraftRequest(BaseModel):
    definition: dict[str, Any]


@router.post("", status_code=201, response_model=SchemaVersionOut)
def create_schema_draft(
    body: DraftRequest,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.SCHEMAS_MANAGE))],
) -> SchemaVersionOut:
    """Create a new draft version (and the definition, for a new document type)."""
    spec = service.parse_spec(body.definition)
    v = service.create_draft(s, principal.tenant_id, principal.actor, principal.user_id, spec)
    d = s.get(SchemaDefinition, v.definition_id)
    assert d is not None
    return _out(d, v)


@router.get("/{schema_id}/versions/{number}", response_model=SchemaVersionOut)
def get_schema_version(
    schema_id: uuid.UUID,
    number: int,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.SCHEMAS_READ))],
) -> SchemaVersionOut:
    d = _definition(s, schema_id, principal)
    return _out(d, _version(s, d, number))


@router.put("/{schema_id}/versions/{number}", response_model=SchemaVersionOut)
def update_schema_draft(
    schema_id: uuid.UUID,
    number: int,
    body: DraftRequest,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.SCHEMAS_MANAGE))],
) -> SchemaVersionOut:
    d = _definition(s, schema_id, principal)
    v = _version(s, d, number, lock=True)
    service.update_draft(s, principal.actor, v, service.parse_spec(body.definition))
    s.flush()
    return _out(d, v)


@router.post("/{schema_id}/versions/{number}/activate", response_model=SchemaVersionOut)
def activate_schema_version(
    schema_id: uuid.UUID,
    number: int,
    s: DbSession,
    principal: Annotated[Principal, Depends(require(P.SCHEMAS_MANAGE))],
) -> SchemaVersionOut:
    d = _definition(s, schema_id, principal)
    v = _version(s, d, number, lock=True)
    service.activate(s, principal.actor, principal.user_id, v)
    return _out(d, v)


class DryRunRequest(BaseModel):
    definition: dict[str, Any]
    values: dict[str, str | None] = Field(default_factory=dict)
    received_on: date | None = None


@router.post("/dry-run")
def dry_run_validation(
    body: DryRunRequest, principal: Annotated[Principal, Depends(require(P.SCHEMAS_READ))]
) -> dict[str, Any]:
    """Validate sample values against a (possibly draft) schema without storing anything."""
    spec = service.parse_spec(body.definition)
    result = validate(spec, body.values, body.received_on or utcnow().date())
    return {
        "is_valid": result.is_valid,
        "fields": {
            n: {
                "status": r.status,
                "normalized_value": r.normalized_value,
                "findings": [f.as_dict() for f in r.findings],
            }
            for n, r in result.fields.items()
        },
        "record_findings": [f.as_dict() for f in result.record_findings],
    }
