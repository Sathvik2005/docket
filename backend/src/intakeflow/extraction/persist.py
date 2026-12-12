"""Persist a successful attempt's classification and extraction, and set review state.

Called only inside the fenced transaction that records success.
"""

import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from intakeflow.audit.service import Actor
from intakeflow.documents.lifecycle import record_transition
from intakeflow.documents.models import Document, DocumentVersion, ProcessingAttempt
from intakeflow.documents.states import ReviewState as RS
from intakeflow.extraction.models import ClassificationRun, ExtractedField, ExtractionResult
from intakeflow.processing.pipeline import PipelineContext
from intakeflow.reviews import service as reviews
from intakeflow.schemas.models import SchemaDefinition, SchemaVersion
from intakeflow.schemas.spec import SchemaSpec


def snapshot_schemas(s: Session, tenant_id: uuid.UUID) -> dict[str, tuple[uuid.UUID, SchemaSpec]]:
    rows = s.execute(
        select(SchemaDefinition.document_type, SchemaVersion.id, SchemaVersion.definition)
        .join(SchemaVersion, SchemaVersion.definition_id == SchemaDefinition.id)
        .where(SchemaDefinition.tenant_id == tenant_id, SchemaVersion.status == "active")
    )
    return {t: (vid, SchemaSpec.model_validate(d)) for t, vid, d in rows}


def document_review_reasons(ctx: PipelineContext) -> list[str]:
    assert ctx.inventory is not None
    reasons: list[str] = []
    if not ctx.inventory.instances:
        reasons.append("no_instances")
    if ctx.inventory.unassigned:
        reasons.append("unassigned_pages")
    if ctx.inventory.hold_rate_alarm:
        reasons.append("hold_rate_alarm")
    for o in ctx.outcomes:
        reasons += o.review_reasons
    return list(dict.fromkeys(reasons))


def persist(
    s: Session, v: DocumentVersion, attempt: ProcessingAttempt, ctx: PipelineContext, actor: Actor
) -> None:
    inv = ctx.inventory
    assert inv is not None
    s.add(
        ClassificationRun(
            tenant_id=v.tenant_id,
            attempt_id=attempt.id,
            document_version_id=v.id,
            engine_version=inv.engine_version,
            config_hash=inv.config_hash,
            profile_versions=dict(inv.profile_versions),
            hold_rate=inv.hold_rate,
            hold_rate_alarm=inv.hold_rate_alarm,
            inventory=inv.model_dump(mode="json"),
        )
    )
    # "current" moves only here, in the transaction that records the success.
    s.execute(
        update(ExtractionResult)
        .where(ExtractionResult.document_version_id == v.id, ExtractionResult.is_current)
        .values(is_current=False)
    )
    for o in ctx.outcomes:
        inst = o.instance
        pair = ctx.extractions.get(inst.instance_id)
        g = inst.grades
        result = ExtractionResult(
            tenant_id=v.tenant_id,
            document_id=v.document_id,
            document_version_id=v.id,
            attempt_id=attempt.id,
            instance_id=inst.instance_id,
            document_type=inst.document_type,
            identity_state=inst.identity_state,
            pages=list(inst.pages),
            grades={
                "identity": g.identity.level,
                "boundary": g.boundary.level,
                "instance": g.instance.level,
                "sequence": g.sequence.level,
                "completeness": g.completeness.level,
                "missing_page": g.missing_page.level,
            },
            routing=inst.routing,
            hold_reasons=list(inst.hold_reasons),
            completeness=inst.completeness.state,
            schema_version_id=o.schema_version_id,
            extractor_version=pair[0].extractor_version if pair else None,
            confidence_source=pair[0].confidence_source if pair else None,
            record_findings=o.record_findings,
            review_required=o.review_required,
            review_reasons=o.review_reasons,
            is_current=True,
        )
        s.add(result)
        s.flush()
        for position, f in enumerate(o.fields):
            s.add(
                ExtractedField(
                    tenant_id=v.tenant_id,
                    result_id=result.id,
                    name=f.name,
                    position=position,
                    raw_value=f.raw_value[:1000] if f.raw_value else None,
                    normalized_value=f.normalized_value,
                    confidence=f.confidence,
                    page=f.page,
                    bbox=list(f.bbox) if f.bbox else None,
                    source_text=f.source_text,
                    method=f.method,
                    validation_status=f.validation_status,
                    validation_messages=f.validation_messages,
                    review_required=f.review_required,
                    review_reasons=f.review_reasons,
                )
            )
    _set_review_state(s, v, attempt.id, ctx, actor)


def _set_review_state(
    s: Session, v: DocumentVersion, attempt_id: uuid.UUID, ctx: PipelineContext, actor: Actor
) -> None:
    doc = s.get(Document, v.document_id, with_for_update=True)
    assert doc is not None
    if doc.current_version_id != v.id:
        return  # a newer version exists; its own processing decides the review state
    reasons = document_review_reasons(ctx)
    current = doc.review_state
    # A new result always needs fresh review once a human has been involved.
    if not reasons and current in (RS.NOT_STARTED, RS.AUTO_APPROVABLE):
        target = RS.AUTO_APPROVABLE
    else:
        target = RS.REVIEW_REQUIRED
    if target == RS.REVIEW_REQUIRED and not reasons:
        reasons = ["new_result_after_review"]
    reviews.on_new_result(s, doc, v, attempt_id, reasons, target == RS.REVIEW_REQUIRED, actor)
    if target == current == RS.AUTO_APPROVABLE:
        return
    record_transition(
        s,
        tenant_id=doc.tenant_id,
        document_id=doc.id,
        entity_type="document",
        entity_id=doc.id,
        machine="review",
        from_state=current,
        to_state=target,
        cause="new_result",
        actor=actor,
    )
    doc.review_state = target
    doc.version += 1
