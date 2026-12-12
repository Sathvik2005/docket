import hashlib
import json
import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.audit.service import Actor
from intakeflow.core.clock import utcnow
from intakeflow.core.errors import AppError
from intakeflow.schemas.models import SchemaDefinition, SchemaVersion
from intakeflow.schemas.spec import SchemaSpec


def config_hash(spec: SchemaSpec) -> str:
    canonical = json.dumps(spec.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse_spec(definition: dict[str, Any]) -> SchemaSpec:
    try:
        return SchemaSpec.model_validate(definition)
    except ValidationError as exc:
        errors = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:10]
        )
        raise AppError(422, "invalid_schema", "Schema configuration is invalid", errors) from exc


def create_draft(
    s: Session, tenant_id: uuid.UUID, actor: Actor, user_id: uuid.UUID | None, spec: SchemaSpec
) -> SchemaVersion:
    definition = s.scalar(
        select(SchemaDefinition).where(
            SchemaDefinition.tenant_id == tenant_id,
            SchemaDefinition.document_type == spec.document_type,
        )
    )
    if definition is None:
        definition = SchemaDefinition(tenant_id=tenant_id, document_type=spec.document_type)
        s.add(definition)
        s.flush()
    number = (
        s.scalar(
            select(func.coalesce(func.max(SchemaVersion.version_number), 0)).where(
                SchemaVersion.definition_id == definition.id
            )
        )
        or 0
    ) + 1
    version = SchemaVersion(
        definition_id=definition.id,
        version_number=number,
        status="draft",
        definition=spec.model_dump(mode="json"),
        config_hash=config_hash(spec),
        created_by=user_id,
    )
    s.add(version)
    s.flush()
    audit.record(
        s,
        actor,
        "schema.draft_created",
        entity_type="schema_version",
        entity_id=version.id,
        to_state="draft",
        details={
            "document_type": spec.document_type,
            "version_number": number,
            "config_hash": version.config_hash,
        },
    )
    return version


def update_draft(s: Session, actor: Actor, version: SchemaVersion, spec: SchemaSpec) -> None:
    if version.status != "draft":
        raise AppError(409, "schema_immutable", "Only draft schema versions can be edited")
    definition = s.get(SchemaDefinition, version.definition_id)
    assert definition is not None
    if spec.document_type != definition.document_type:
        raise AppError(422, "invalid_schema", "document_type cannot change between versions")
    old_hash = version.config_hash
    version.definition = spec.model_dump(mode="json")
    version.config_hash = config_hash(spec)
    audit.record(
        s,
        actor,
        "schema.draft_updated",
        entity_type="schema_version",
        entity_id=version.id,
        details={"from_hash": old_hash, "to_hash": version.config_hash},
    )


def activate(
    s: Session, actor: Actor, user_id: uuid.UUID | None, version: SchemaVersion
) -> SchemaVersion | None:
    """Explicit activation. Re-validates the stored config first; retires the previous active."""
    if version.status != "draft":
        raise AppError(409, "schema_not_draft", "Only a draft version can be activated")
    spec = parse_spec(version.definition)  # rejects configs that became invalid
    if config_hash(spec) != version.config_hash:
        raise AppError(409, "schema_hash_mismatch", "Stored schema does not match its hash")
    previous = s.scalar(
        select(SchemaVersion)
        .where(
            SchemaVersion.definition_id == version.definition_id, SchemaVersion.status == "active"
        )
        .with_for_update()
    )
    now = utcnow()
    if previous is not None:
        previous.status = "retired"
        previous.retired_at = now
        s.flush()
    version.status = "active"
    version.activated_at = now
    version.activated_by = user_id
    s.flush()
    audit.record(
        s,
        actor,
        "schema.activated",
        entity_type="schema_version",
        entity_id=version.id,
        from_state="draft",
        to_state="active",
        details={
            "retired_version_id": str(previous.id) if previous else None,
            "config_hash": version.config_hash,
        },
    )
    return previous


def active_version(s: Session, tenant_id: uuid.UUID, document_type: str) -> SchemaVersion | None:
    return s.scalar(
        select(SchemaVersion)
        .join(SchemaDefinition, SchemaDefinition.id == SchemaVersion.definition_id)
        .where(
            SchemaDefinition.tenant_id == tenant_id,
            SchemaDefinition.document_type == document_type,
            SchemaVersion.status == "active",
        )
    )
