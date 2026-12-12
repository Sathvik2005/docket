"""Review workflow: tasks, corrections with revalidation, approval gates, decisions.

Every mutation takes the task row lock and checks `expected_version`
(optimistic concurrency for clients, pessimistic inside the transaction), so
two reviewers can never both win. Eligibility for approval is recomputed
from stored results plus corrections at decision time; nothing a client
sends is trusted for it.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.audit.service import Actor
from intakeflow.core.clock import utcnow
from intakeflow.core.correlation import get_correlation_id
from intakeflow.core.errors import AppError
from intakeflow.documents.lifecycle import record_transition
from intakeflow.documents.models import Document, DocumentVersion
from intakeflow.documents.states import ReviewState as RS
from intakeflow.extraction.models import ExtractedField, ExtractionResult
from intakeflow.reviews.models import FieldCorrection, ReviewDecision, ReviewTask
from intakeflow.schemas.models import SchemaVersion
from intakeflow.schemas.spec import SchemaSpec
from intakeflow.validation.engine import ValidationResult, validate

ACTIVE = ("open", "claimed")
# Field review reasons that a human must look at (correct or confirm) before approval.
NEEDS_CONFIRMATION = ("low_confidence", "ambiguous_value")
NEEDS_CONFIRMATION_PREFIX = "uncertain:"


# --------------------------------------------------------------------------- task creation


def on_new_result(
    s: Session,
    doc: Document,
    version: DocumentVersion,
    attempt_id: uuid.UUID,
    reasons: list[str],
    needs_review: bool,
    actor: Actor,
) -> ReviewTask | None:
    """Called in the processing success transaction. Supersedes any active task."""
    for old in s.scalars(
        select(ReviewTask)
        .where(ReviewTask.document_id == doc.id, ReviewTask.status.in_(ACTIVE))
        .with_for_update()
    ):
        old.status = "cancelled"
        old.outcome = "superseded"
        old.completed_at = utcnow()
        old.version += 1
        audit.record(
            s,
            actor,
            "review.task_cancelled",
            entity_type="review_task",
            entity_id=old.id,
            to_state="cancelled",
            reason_code="superseded",
        )
    if not needs_review:
        return None
    s.flush()
    task = ReviewTask(
        tenant_id=doc.tenant_id,
        document_id=doc.id,
        document_version_id=version.id,
        attempt_id=attempt_id,
        status="open",
        reasons=reasons[:50],
        correlation_id=get_correlation_id(),
    )
    s.add(task)
    s.flush()
    audit.record(
        s,
        actor,
        "review.task_created",
        entity_type="review_task",
        entity_id=task.id,
        to_state="open",
        details={"document_id": str(doc.id), "reasons": reasons[:20]},
    )
    return task


# --------------------------------------------------------------------------- evaluation


@dataclass
class Blocker:
    key: str
    code: str
    message: str
    instance_id: str | None = None
    field_id: uuid.UUID | None = None
    # none | reviews:decide | reviews:override_validation
    override_permission: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "code": self.code,
            "message": self.message,
            "instance_id": self.instance_id,
            "field_id": str(self.field_id) if self.field_id else None,
            "overridable": self.override_permission is not None,
            "override_permission": self.override_permission,
        }


@dataclass
class FieldView:
    field: ExtractedField
    correction: FieldCorrection | None
    current_value: str | None
    status: str
    normalized_value: Any
    findings: list[dict[str, Any]]


@dataclass
class ResultView:
    result: ExtractionResult
    schema: SchemaSpec | None
    fields: list[FieldView]
    validation: ValidationResult | None


@dataclass
class Evaluation:
    results: list[ResultView]
    blockers: list[Blocker] = field(default_factory=list)

    @property
    def eligible(self) -> bool:
        return not self.blockers


def _latest_corrections(s: Session, task: ReviewTask) -> dict[uuid.UUID, FieldCorrection]:
    latest: dict[uuid.UUID, FieldCorrection] = {}
    for c in s.scalars(
        select(FieldCorrection)
        .where(FieldCorrection.task_id == task.id)
        .order_by(FieldCorrection.created_at, FieldCorrection.id)
    ):
        latest[c.field_id] = c
    return latest


def task_results(s: Session, task: ReviewTask) -> list[ExtractionResult]:
    return list(
        s.scalars(
            select(ExtractionResult)
            .where(ExtractionResult.attempt_id == task.attempt_id)
            .order_by(ExtractionResult.instance_id)
        )
    )


def evaluate(s: Session, task: ReviewTask) -> Evaluation:
    version = s.get(DocumentVersion, task.document_version_id)
    assert version is not None
    received_on = version.created_at.date()
    corrections = _latest_corrections(s, task)
    ev = Evaluation(results=[])
    results = task_results(s, task)
    if not results:
        ev.blockers.append(
            Blocker("document:no_instances", "no_instances", "Nothing was classified")
        )
    for r in results:
        sv = s.get(SchemaVersion, r.schema_version_id) if r.schema_version_id else None
        spec = SchemaSpec.model_validate(sv.definition) if sv else None
        fields = list(
            s.scalars(
                select(ExtractedField)
                .where(ExtractedField.result_id == r.id)
                .order_by(ExtractedField.position)
            )
        )
        if r.routing == "hold":
            ev.blockers.append(
                Blocker(
                    f"{r.instance_id}:classification",
                    "classification_hold",
                    "Classification was held: "
                    + (", ".join(r.hold_reasons) or "contested decision"),
                    r.instance_id,
                    override_permission="reviews:decide",
                )
            )
        if spec is None:
            ev.blockers.append(
                Blocker(
                    f"{r.instance_id}:schema",
                    "no_schema",
                    f"No active schema for {r.document_type}; reject or request a correction",
                    r.instance_id,
                )
            )
            ev.results.append(ResultView(r, None, [], None))
            continue
        raw: dict[str, str | None] = {}
        for f in fields:
            c = corrections.get(f.id)
            raw[f.name] = c.corrected_value if c else f.raw_value
        validation = validate(spec, raw, received_on)
        views: list[FieldView] = []
        for f in fields:
            fr = validation.fields[f.name]
            c = corrections.get(f.id)
            views.append(
                FieldView(
                    f,
                    c,
                    raw[f.name],
                    "not_checked" if fr.status == "not_provided" else fr.status,
                    fr.normalized_value,
                    [x.as_dict() for x in fr.findings],
                )
            )
            if fr.status == "missing":
                ev.blockers.append(
                    Blocker(
                        f"{r.instance_id}:{f.name}:missing",
                        "missing_required",
                        f"{f.name} is required",
                        r.instance_id,
                        f.id,
                    )
                )
            elif fr.status == "invalid":
                ev.blockers.append(
                    Blocker(
                        f"{r.instance_id}:{f.name}:invalid",
                        "validation_failed",
                        "; ".join(x.message for x in fr.findings) or f"{f.name} is invalid",
                        r.instance_id,
                        f.id,
                        override_permission="reviews:override_validation",
                    )
                )
            needs_look = any(
                x in NEEDS_CONFIRMATION or x.startswith(NEEDS_CONFIRMATION_PREFIX)
                for x in f.review_reasons
            )
            if needs_look and c is None:
                ev.blockers.append(
                    Blocker(
                        f"{r.instance_id}:{f.name}:unconfirmed",
                        "unconfirmed_field",
                        f"{f.name} needs a reviewer to confirm or correct it",
                        r.instance_id,
                        f.id,
                    )
                )
        for finding in validation.record_findings:
            ev.blockers.append(
                Blocker(
                    f"{r.instance_id}:rule:{finding.rule_id or finding.code}",
                    "cross_field_contradiction"
                    if finding.layer == "cross_field"
                    else "business_rule",
                    finding.message,
                    r.instance_id,
                    override_permission="reviews:override_validation",
                )
            )
        ev.results.append(ResultView(r, spec, views, validation))
    return ev


def approved_record(ev: Evaluation) -> dict[str, Any]:
    return {
        "instances": [
            {
                "instance_id": rv.result.instance_id,
                "result_id": str(rv.result.id),
                "document_type": rv.result.document_type,
                "schema_version_id": str(rv.result.schema_version_id)
                if rv.result.schema_version_id
                else None,
                "pages": rv.result.pages,
                "values": {fv.field.name: fv.normalized_value for fv in rv.fields},
            }
            for rv in ev.results
        ]
    }


# --------------------------------------------------------------------------- mutations


def lock_task(
    s: Session, task_id: uuid.UUID, tenant_id: uuid.UUID, expected_version: int | None
) -> ReviewTask:
    task = s.get(ReviewTask, task_id, with_for_update=True)
    if task is None or task.tenant_id != tenant_id:
        raise AppError(404, "not_found", "Not found")
    if expected_version is not None and expected_version != task.version:
        raise AppError(
            409,
            "conflict_stale_version",
            "The review task changed since you loaded it",
            f"current version is {task.version}",
        )
    return task


def _doc(s: Session, task: ReviewTask) -> Document:
    doc = s.get(Document, task.document_id, with_for_update=True)
    assert doc is not None
    return doc


def _review_transition(s: Session, doc: Document, to: str, cause: str, actor: Actor) -> None:
    record_transition(
        s,
        tenant_id=doc.tenant_id,
        document_id=doc.id,
        entity_type="document",
        entity_id=doc.id,
        machine="review",
        from_state=doc.review_state,
        to_state=to,
        cause=cause,
        actor=actor,
    )
    doc.review_state = to
    doc.version += 1


def _require_active(task: ReviewTask) -> None:
    if task.status not in ACTIVE:
        raise AppError(409, "task_not_active", f"The review task is {task.status}")


def _require_assignee(task: ReviewTask, user_id: uuid.UUID) -> None:
    _require_active(task)
    if task.status != "claimed" or task.assignee_id != user_id:
        raise AppError(409, "not_assignee", "Claim the review task before changing it")


def claim(s: Session, task: ReviewTask, user_id: uuid.UUID, actor: Actor) -> None:
    _require_active(task)
    if task.status == "claimed":
        if task.assignee_id == user_id:
            return
        raise AppError(409, "already_claimed", "Another reviewer has claimed this task")
    doc = _doc(s, task)
    task.status = "claimed"
    task.assignee_id = user_id
    task.claimed_at = utcnow()
    task.version += 1
    _review_transition(s, doc, RS.IN_REVIEW, "reviewer_claimed", actor)
    audit.record(
        s, actor, "review.claimed", entity_type="review_task", entity_id=task.id, to_state="claimed"
    )


def release(s: Session, task: ReviewTask, user_id: uuid.UUID, actor: Actor, *, force: bool) -> None:
    _require_active(task)
    if task.status != "claimed":
        raise AppError(409, "not_claimed", "The review task is not claimed")
    if task.assignee_id != user_id and not force:
        raise AppError(409, "not_assignee", "Only the assignee can release this task")
    doc = _doc(s, task)
    previous = task.assignee_id
    task.status = "open"
    task.assignee_id = None
    task.claimed_at = None
    task.version += 1
    _review_transition(s, doc, RS.REVIEW_REQUIRED, "reviewer_released", actor)
    audit.record(
        s,
        actor,
        "review.released",
        entity_type="review_task",
        entity_id=task.id,
        to_state="open",
        details={"previous_assignee": str(previous), "forced": force and previous != user_id},
    )


def correct_field(
    s: Session,
    task: ReviewTask,
    field_id: uuid.UUID,
    value: str | None,
    reason: str | None,
    user_id: uuid.UUID,
    actor: Actor,
) -> FieldCorrection:
    _require_assignee(task, user_id)
    f = s.get(ExtractedField, field_id)
    result = s.get(ExtractionResult, f.result_id) if f else None
    if f is None or result is None or result.attempt_id != task.attempt_id:
        raise AppError(404, "not_found", "Field is not part of this review task")
    sv = s.get(SchemaVersion, result.schema_version_id) if result.schema_version_id else None
    if sv is None:
        raise AppError(422, "no_schema", "This instance has no schema to validate against")
    spec = SchemaSpec.model_validate(sv.definition)
    previous = _latest_corrections(s, task).get(f.id)
    original = previous.corrected_value if previous else f.raw_value
    value = value.strip() if isinstance(value, str) else None
    value = value or None
    kind = "confirmation" if value == f.raw_value else "correction"
    if kind == "correction" and f.name in spec.review_policy.reason_required_fields and not reason:
        raise AppError(422, "reason_required", f"A reason is required when correcting {f.name}")
    c = FieldCorrection(
        tenant_id=task.tenant_id,
        task_id=task.id,
        field_id=f.id,
        kind=kind,
        original_value=original,
        corrected_value=value,
        reason=reason,
        corrected_by=user_id,
        revalidation={},
        correlation_id=get_correlation_id(),
    )
    s.add(c)
    s.flush()
    ev = evaluate(s, task)
    fv = next(v for rv in ev.results for v in rv.fields if v.field.id == f.id)
    c.revalidation = {
        "status": fv.status,
        "normalized_value": fv.normalized_value,
        "findings": fv.findings,
        "eligible": ev.eligible,
    }
    task.version += 1
    audit.record(
        s,
        actor,
        "review.field_confirmed" if kind == "confirmation" else "review.field_corrected",
        entity_type="extracted_field",
        entity_id=f.id,
        reason_code="reason_given" if reason else None,
        details={"task_id": str(task.id), "field": f.name, "status": fv.status},
    )
    return c


@dataclass
class DecisionInput:
    decision: str
    reason_code: str | None
    comment: str | None
    overrides: list[dict[str, str]]


def decide(
    s: Session,
    task: ReviewTask,
    body: DecisionInput,
    user_id: uuid.UUID,
    permissions: frozenset[str],
    actor: Actor,
) -> ReviewDecision:
    _require_assignee(task, user_id)
    seen = task.version
    doc = _doc(s, task)
    # The task must still describe the current result of the current version.
    current = s.scalar(
        select(ExtractionResult.id).where(
            ExtractionResult.attempt_id == task.attempt_id, ExtractionResult.is_current
        )
    )
    if doc.current_version_id != task.document_version_id or (
        current is None and task_results(s, task)
    ):
        raise AppError(409, "superseded", "A newer processing result exists; reload the task")

    record: dict[str, Any] | None = None
    overrides_used: list[dict[str, Any]] = []
    if body.decision == "approve":
        ev = evaluate(s, task)
        given = {o["key"]: o.get("reason", "") for o in body.overrides}
        open_blockers: list[dict[str, Any]] = []
        for b in ev.blockers:
            reason = given.get(b.key)
            if (
                reason
                and b.override_permission is not None
                and b.override_permission in permissions
            ):
                overrides_used.append({"key": b.key, "code": b.code, "reason": reason[:500]})
            else:
                item = b.as_dict()
                if reason is not None and b.override_permission not in permissions:
                    item["override_denied"] = True
                open_blockers.append(item)
        if open_blockers:
            # Recorded independently: the request transaction rolls back with the 422.
            audit.record_independent(
                actor,
                "review.approval_blocked",
                outcome="denied",
                entity_type="review_task",
                entity_id=task.id,
                details={"blockers": [b["code"] for b in open_blockers][:20]},
            )
            raise NotEligible(open_blockers)
        record = approved_record(ev)
        to_state = RS.APPROVED
    elif body.decision in ("reject", "request_correction"):
        if not body.reason_code:
            raise AppError(422, "reason_required", "A reason code is required")
        to_state = RS.REJECTED if body.decision == "reject" else RS.REVIEW_REQUIRED
    else:
        raise AppError(422, "validation_failed", "Unknown decision")

    decision = ReviewDecision(
        tenant_id=task.tenant_id,
        task_id=task.id,
        document_id=doc.id,
        decision=body.decision,
        reason_code=body.reason_code,
        comment=body.comment,
        overrides=overrides_used,
        approved_record=record,
        decided_by=user_id,
        task_version_seen=seen,
        correlation_id=get_correlation_id(),
    )
    s.add(decision)
    task.status = "completed"
    task.outcome = body.decision
    task.completed_at = utcnow()
    task.version += 1
    _review_transition(s, doc, to_state, f"review_{body.decision}", actor)
    s.flush()
    if record is not None:
        # Same transaction as the approval: the transactional outbox (invariant 1).
        from intakeflow.delivery.service import on_approved

        on_approved(s, doc, decision.id, record, actor)
    audit.record(
        s,
        actor,
        f"review.{body.decision}",
        entity_type="document",
        entity_id=doc.id,
        from_state=RS.IN_REVIEW,
        to_state=to_state,
        reason_code=body.reason_code,
        details={
            "task_id": str(task.id),
            "decision_id": str(decision.id),
            "overrides": [o["key"] for o in overrides_used],
        },
    )
    return decision


class NotEligible(AppError):
    def __init__(self, blockers: list[dict[str, Any]]) -> None:
        super().__init__(
            422,
            "not_eligible",
            "Approval is blocked by unresolved conditions",
            None,
            {"blockers": blockers},
        )


def cancel_for_archive(s: Session, doc_id: uuid.UUID, actor: Actor) -> None:
    s.execute(
        update(ReviewTask)
        .where(ReviewTask.document_id == doc_id, ReviewTask.status.in_(ACTIVE))
        .values(status="cancelled", outcome="archived", completed_at=utcnow())
    )
