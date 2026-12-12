"""Training eligibility, dataset snapshots and program-aware splits.

A reviewed field is training ground truth only when ALL of these hold; every exclusion is counted
by reason in the version's quality report:

- the review task was completed with an approve decision (no rejections, no cancellations);
- the decision used no validation overrides;
- the reviewer explicitly confirmed or corrected this field (approval alone is not review);
- the latest reviewer value re-validated as valid;
- a correction states a reason (unless disabled);
- the value is non-empty and not a duplicate within the dataset version.
"""

import hashlib
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.core.errors import AppError
from intakeflow.extraction.models import ExtractedField, ExtractionResult
from intakeflow.identity.deps import Principal
from intakeflow.mortgage.learning_models import AiDataset, AiDatasetExample, AiDatasetVersion
from intakeflow.mortgage.models import CaseDocument, LoanProduct, LoanProgram, MortgageCase
from intakeflow.reviews.models import FieldCorrection, ReviewDecision, ReviewTask

SPLITS = ("train", "val", "test")
MIN_HELD_OUT = 5  # fewer examples than this per program in val/test is reported as a warning


@dataclass(frozen=True)
class BuildParams:
    document_types: tuple[str, ...] = ()
    created_since: datetime | None = None
    train: float = 0.8
    val: float = 0.1
    seed: str = "intakeflow"
    require_correction_reason: bool = True

    def as_json(self) -> dict[str, Any]:
        return {
            "document_types": list(self.document_types),
            "created_since": self.created_since.isoformat() if self.created_since else None,
            "ratios": {
                "train": self.train,
                "val": self.val,
                "test": round(1 - self.train - self.val, 6),
            },
            "seed": self.seed,
            "require_correction_reason": self.require_correction_reason,
        }


def create_dataset(s: Session, p: Principal, *, name: str, description: str) -> AiDataset:
    ds = AiDataset(tenant_id=p.tenant_id, name=name, description=description, created_by=p.user_id)
    s.add(ds)
    try:
        s.flush()
    except IntegrityError as exc:
        raise AppError(409, "dataset_exists", "A dataset with this name exists") from exc
    audit.record(s, p.actor, "ai_dataset.created", entity_type="ai_dataset", entity_id=ds.id)
    return ds


def _split_for(group: str, seed: str, train: float, val: float) -> str:
    bucket = int(hashlib.sha256(f"{seed}|{group}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    if bucket < train:
        return "train"
    return "val" if bucket < train + val else "test"


def _content_hash(
    tenant: uuid.UUID, doc_type: str, field: str, value: str, page: int | None
) -> str:
    return hashlib.sha256(f"{tenant}|{doc_type}|{field}|{value}|{page}".encode()).hexdigest()


def _latest_corrections(s: Session, task_ids: list[uuid.UUID]) -> dict[uuid.UUID, FieldCorrection]:
    latest: dict[uuid.UUID, FieldCorrection] = {}
    rows = s.scalars(
        select(FieldCorrection)
        .where(FieldCorrection.task_id.in_(task_ids))
        .order_by(FieldCorrection.created_at, FieldCorrection.id)
    )
    for c in rows:
        latest[c.field_id] = c  # the latest row per field wins
    return latest


def _program_by_document(
    s: Session, tenant_id: uuid.UUID
) -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
    """document_id -> (case_id, program_code) for documents linked to cased loans."""
    out: dict[uuid.UUID, tuple[uuid.UUID, str]] = {}
    rows = s.execute(
        select(CaseDocument.document_id, MortgageCase.id, LoanProgram.code)
        .join(MortgageCase, MortgageCase.id == CaseDocument.case_id)
        .join(LoanProduct, LoanProduct.id == MortgageCase.product_id, isouter=True)
        .join(LoanProgram, LoanProgram.id == LoanProduct.program_id, isouter=True)
        .where(CaseDocument.tenant_id == tenant_id)
    )
    for doc_id, case_id, program in rows:
        out[doc_id] = (case_id, program or "unassigned")
    return out


def build_version(
    s: Session, p: Principal, dataset: AiDataset, params: BuildParams
) -> AiDatasetVersion:
    if not 0 < params.train < 1 or params.val < 0 or params.train + params.val >= 1:
        raise AppError(422, "invalid_ratios", "Split ratios must leave room for a test set")
    tasks = list(
        s.scalars(
            select(ReviewTask).where(
                ReviewTask.tenant_id == p.tenant_id,
                ReviewTask.status.in_(("completed", "cancelled")),
            )
        )
    )
    excluded: Counter[str] = Counter()
    decisions: dict[uuid.UUID, ReviewDecision] = {}
    for d in s.scalars(
        select(ReviewDecision).where(
            ReviewDecision.task_id.in_([t.id for t in tasks] or [uuid.uuid4()])
        )
    ):
        decisions[d.task_id] = d
    usable: list[ReviewTask] = []
    for t in tasks:
        dec = decisions.get(t.id)
        if t.status != "completed" or dec is None or dec.decision != "approve":
            excluded["task_not_approved"] += 1
        elif dec.overrides:
            excluded["decision_used_overrides"] += 1
        else:
            usable.append(t)

    corrections = _latest_corrections(s, [t.id for t in usable] or [uuid.uuid4()])
    programs = _program_by_document(s, p.tenant_id)
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    candidates = 0
    for t in usable:
        for f, r in s.execute(
            select(ExtractedField, ExtractionResult)
            .join(ExtractionResult, ExtractionResult.id == ExtractedField.result_id)
            .where(ExtractionResult.attempt_id == t.attempt_id)
            .order_by(ExtractionResult.instance_id, ExtractedField.position)
        ):
            if params.document_types and r.document_type not in params.document_types:
                continue
            if params.created_since and t.completed_at and t.completed_at < params.created_since:
                continue
            candidates += 1
            c = corrections.get(f.id)
            if c is None:
                excluded["not_explicitly_reviewed"] += 1
                continue
            reval = c.revalidation or {}
            if reval.get("status") != "valid":
                excluded["revalidation_not_valid"] += 1
                continue
            if c.kind == "correction" and params.require_correction_reason and not c.reason:
                excluded["correction_without_reason"] += 1
                continue
            final = reval.get("normalized_value")
            if final in (None, ""):
                excluded["empty_value"] += 1
                continue
            digest = _content_hash(p.tenant_id, r.document_type, f.name, str(final), f.page)
            if digest in seen:
                excluded["duplicate_content"] += 1
                continue
            seen.add(digest)
            case_id, program = programs.get(t.document_id, (None, "unassigned"))
            group = str(case_id or t.document_id)
            rows.append(
                {
                    "field": f,
                    "result": r,
                    "correction": c,
                    "task": t,
                    "decision": decisions[t.id],
                    "case_id": case_id,
                    "program": program,
                    "split": _split_for(group, params.seed, params.train, params.val),
                    "hash": digest,
                }
            )
    if not rows:
        raise AppError(
            422,
            "no_eligible_examples",
            "No eligible reviewed examples match",
            extra={"excluded": dict(excluded), "candidates": candidates},
        )

    latest = s.scalar(
        select(AiDatasetVersion.version_number)
        .where(AiDatasetVersion.dataset_id == dataset.id)
        .order_by(AiDatasetVersion.version_number.desc())
        .limit(1)
    )
    manifest = hashlib.sha256(
        "\n".join(sorted(f"{x['field'].id}:{x['hash']}:{x['split']}" for x in rows)).encode()
    ).hexdigest()
    by_split: Counter[str] = Counter(x["split"] for x in rows)
    by_program: dict[str, Counter[str]] = defaultdict(Counter)
    for x in rows:
        by_program[x["program"]][x["split"]] += 1
    warnings = [
        f"program {prog}: fewer than {MIN_HELD_OUT} examples in {split}"
        for prog, c in sorted(by_program.items())
        for split in ("val", "test")
        if c[split] < MIN_HELD_OUT
    ]
    report = {
        "candidates": candidates,
        "eligible": len(rows),
        "excluded": dict(excluded),
        "by_split": dict(by_split),
        "by_program": {k: dict(v) for k, v in sorted(by_program.items())},
        "by_document_type": dict(Counter(x["result"].document_type for x in rows)),
        "labels": dict(
            Counter(
                "corrected" if x["correction"].kind == "correction" else "confirmed" for x in rows
            )
        ),
        "warnings": warnings,
    }
    version = AiDatasetVersion(
        tenant_id=p.tenant_id,
        dataset_id=dataset.id,
        version_number=(latest or 0) + 1,
        params=params.as_json(),
        manifest_hash=manifest,
        report=report,
        created_by=p.user_id,
    )
    s.add(version)
    s.flush()
    for x in rows:
        r, c, t, d = x["result"], x["correction"], x["task"], x["decision"]
        s.add(
            AiDatasetExample(
                tenant_id=p.tenant_id,
                dataset_version_id=version.id,
                field_id=x["field"].id,
                correction_id=c.id,
                task_id=t.id,
                decision_id=d.id,
                label_kind="corrected" if c.kind == "correction" else "confirmed",
                split=x["split"],
                case_id=x["case_id"],
                program_code=x["program"],
                document_type=r.document_type,
                field_name=x["field"].name,
                content_hash=x["hash"],
                provenance={
                    "extractor_version": r.extractor_version,
                    "schema_version_id": str(r.schema_version_id) if r.schema_version_id else None,
                    "confidence_source": r.confidence_source,
                    "result_id": str(r.id),
                    "corrected_by": str(c.corrected_by),
                    "decided_by": str(d.decided_by),
                },
            )
        )
    s.flush()
    audit.record(
        s,
        p.actor,
        "ai_dataset_version.built",
        entity_type="ai_dataset_version",
        entity_id=version.id,
        details={"examples": len(rows), "manifest": manifest[:12]},
    )
    return version


def export_rows(s: Session, version: AiDatasetVersion, split: str | None) -> list[dict[str, Any]]:
    """Materialize examples (values included) from the frozen references."""
    stmt = (
        select(AiDatasetExample, FieldCorrection, ExtractedField)
        .join(FieldCorrection, FieldCorrection.id == AiDatasetExample.correction_id)
        .join(ExtractedField, ExtractedField.id == AiDatasetExample.field_id)
        .where(AiDatasetExample.dataset_version_id == version.id)
    )
    if split:
        stmt = stmt.where(AiDatasetExample.split == split)
    out = []
    for ex, c, f in s.execute(
        stmt.order_by(AiDatasetExample.split, AiDatasetExample.field_name, AiDatasetExample.id)
    ):
        out.append(
            {
                "example_id": str(ex.id),
                "split": ex.split,
                "program": ex.program_code,
                "document_type": ex.document_type,
                "field": ex.field_name,
                "value": (c.revalidation or {}).get("normalized_value"),
                "label": ex.label_kind,
                "page": f.page,
                "bbox": f.bbox,
                "provenance": ex.provenance,
            }
        )
    return out
