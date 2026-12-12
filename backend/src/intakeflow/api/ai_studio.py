"""AI Studio API (Phase 5): governed datasets. Models/experiments arrive in later phases."""

import json
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.core.db import get_session
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage import learning
from intakeflow.mortgage.learning_models import AiDataset, AiDatasetVersion

router = APIRouter(prefix="/ai", tags=["ai-studio"])
DbSession = Annotated[Session, Depends(get_session)]
Read = Annotated[Principal, Depends(require(P.AI_READ))]
Build = Annotated[Principal, Depends(require(P.AI_BUILD_DATASETS))]
Export = Annotated[Principal, Depends(require(P.AI_EXPORT_DATA))]


class DatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=300)


class BuildBody(BaseModel):
    document_types: list[str] = Field(default_factory=list, max_length=20)
    created_since: datetime | None = None
    train: float = Field(default=0.8, gt=0, lt=1)
    val: float = Field(default=0.1, ge=0, lt=1)
    seed: str = Field(default="intakeflow", max_length=64)
    require_correction_reason: bool = True


class VersionOut(BaseModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    version_number: int
    params: dict[str, Any]
    manifest_hash: str
    report: dict[str, Any]
    created_at: datetime


class DatasetOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    created_at: datetime
    versions: list[VersionOut]


def _version(v: AiDatasetVersion) -> VersionOut:
    return VersionOut(
        id=v.id,
        dataset_id=v.dataset_id,
        version_number=v.version_number,
        params=v.params,
        manifest_hash=v.manifest_hash,
        report=v.report,
        created_at=v.created_at,
    )


def _dataset(s: Session, d: AiDataset) -> DatasetOut:
    versions = s.scalars(
        select(AiDatasetVersion)
        .where(AiDatasetVersion.dataset_id == d.id)
        .order_by(AiDatasetVersion.version_number.desc())
    )
    return DatasetOut(
        id=d.id,
        name=d.name,
        description=d.description,
        created_at=d.created_at,
        versions=[_version(v) for v in versions],
    )


@router.get("/datasets", response_model=list[DatasetOut])
def list_datasets(s: DbSession, principal: Read) -> list[DatasetOut]:
    rows = s.scalars(
        select(AiDataset).where(AiDataset.tenant_id == principal.tenant_id).order_by(AiDataset.name)
    )
    return [_dataset(s, d) for d in rows]


@router.post("/datasets", response_model=DatasetOut, status_code=201)
def create_dataset(body: DatasetCreate, s: DbSession, principal: Build) -> DatasetOut:
    return _dataset(s, learning.create_dataset(s, principal, **body.model_dump()))


@router.post("/datasets/{dataset_id}/versions", response_model=VersionOut, status_code=201)
def build_version(
    dataset_id: uuid.UUID, body: BuildBody, s: DbSession, principal: Build
) -> VersionOut:
    d = get_owned(s, AiDataset, dataset_id, principal)
    params = learning.BuildParams(
        document_types=tuple(body.document_types),
        created_since=body.created_since,
        train=body.train,
        val=body.val,
        seed=body.seed,
        require_correction_reason=body.require_correction_reason,
    )
    return _version(learning.build_version(s, principal, d, params))


@router.get("/dataset-versions/{version_id}", response_model=VersionOut)
def get_version(version_id: uuid.UUID, s: DbSession, principal: Read) -> VersionOut:
    return _version(get_owned(s, AiDatasetVersion, version_id, principal))


@router.get("/dataset-versions/{version_id}/examples")
def examples_summary(
    version_id: uuid.UUID,
    s: DbSession,
    principal: Read,
    split: Annotated[str | None, Query(pattern="^(train|val|test)$")] = None,
) -> dict[str, Any]:
    """Counts only: values are available through the audited export."""
    v = get_owned(s, AiDatasetVersion, version_id, principal)
    from intakeflow.mortgage.learning_models import AiDatasetExample as Ex

    stmt = select(Ex.split, func.count()).where(Ex.dataset_version_id == v.id).group_by(Ex.split)
    return {
        "version_id": str(v.id),
        "counts": {k: n for k, n in s.execute(stmt) if not split or k == split},
    }


@router.get("/dataset-versions/{version_id}/export")
def export_version(
    version_id: uuid.UUID,
    s: DbSession,
    principal: Export,
    split: Annotated[str | None, Query(pattern="^(train|val|test)$")] = None,
) -> Response:
    v = get_owned(s, AiDatasetVersion, version_id, principal)
    rows = learning.export_rows(s, v, split)
    audit.record(
        s,
        principal.actor,
        "ai_dataset_version.exported",
        entity_type="ai_dataset_version",
        entity_id=v.id,
        details={"rows": len(rows), "split": split},
    )
    body = "\n".join(json.dumps(r, sort_keys=True) for r in rows)
    return Response(body, media_type="application/x-ndjson")
