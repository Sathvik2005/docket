"""Guidelines, rule lifecycle, case evaluation and workflow actions (caller's transaction)."""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.core.clock import utcnow
from intakeflow.core.errors import AppError
from intakeflow.identity.deps import Principal
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage import rules_engine as engine
from intakeflow.mortgage import service as case_service
from intakeflow.mortgage import temporal
from intakeflow.mortgage.models import (
    CaseDocument,
    LoanParticipant,
    LoanProduct,
    LoanProgram,
    MortgageCase,
)
from intakeflow.mortgage.rules_models import (
    GuidelineSection,
    GuidelineSource,
    GuidelineVersion,
    RuleApplicability,
    RuleDefinition,
    RuleEvaluation,
    RuleTestCase,
    RuleVersion,
    WorkflowExecution,
    WorkflowOutcome,
)
from intakeflow.mortgage.taxonomy import EVENT_TYPES, FACT_TYPES, LifecycleStage
from intakeflow.mortgage.temporal_models import MortgageEvent

_CATEGORY = {e.code: e.category for e in EVENT_TYPES}
RULE_CATEGORIES = {"document_requirement", "validation", "workflow_trigger", "exception"}


def _conflict(exc: IntegrityError, code: str, msg: str) -> AppError:
    return AppError(409, code, msg)


# --- guidelines ----------------------------------------------------------------------------


def create_source(
    s: Session, p: Principal, *, code: str, title: str, authority: str
) -> GuidelineSource:
    src = GuidelineSource(tenant_id=p.tenant_id, code=code, title=title, authority=authority)
    s.add(src)
    try:
        s.flush()
    except IntegrityError as exc:
        raise _conflict(exc, "source_exists", "A source with this code exists") from exc
    audit.record(
        s,
        p.actor,
        "guideline_source.created",
        entity_type="guideline_source",
        entity_id=src.id,
        details={"code": code},
    )
    return src


def create_guideline_version(
    s: Session,
    p: Principal,
    *,
    source_id: uuid.UUID,
    label: str,
    effective_from: date,
    effective_to: date | None,
) -> GuidelineVersion:
    get_owned(s, GuidelineSource, source_id, p)
    if effective_to is not None and effective_to <= effective_from:
        raise AppError(422, "invalid_dates", "effective_to must be after effective_from")
    v = GuidelineVersion(
        tenant_id=p.tenant_id,
        source_id=source_id,
        label=label,
        effective_from=effective_from,
        effective_to=effective_to,
        created_by=p.user_id,
    )
    s.add(v)
    try:
        s.flush()
    except IntegrityError as exc:
        raise _conflict(exc, "version_exists", "This version label exists") from exc
    audit.record(
        s,
        p.actor,
        "guideline_version.created",
        entity_type="guideline_version",
        entity_id=v.id,
        details={"label": label},
    )
    return v


def add_section(
    s: Session,
    p: Principal,
    version: GuidelineVersion,
    *,
    section_ref: str,
    title: str,
    summary: str,
) -> GuidelineSection:
    if version.status != "draft":
        raise AppError(409, "version_frozen", "Only draft guideline versions can be edited")
    sec = GuidelineSection(
        tenant_id=p.tenant_id,
        version_id=version.id,
        section_ref=section_ref,
        title=title,
        summary=summary,
    )
    s.add(sec)
    try:
        s.flush()
    except IntegrityError as exc:
        raise _conflict(exc, "section_exists", "This section reference exists") from exc
    return sec


def set_guideline_status(s: Session, p: Principal, version: GuidelineVersion, status: str) -> None:
    allowed = {("draft", "approved"), ("approved", "retired")}
    if (version.status, status) not in allowed:
        raise AppError(409, "invalid_transition", f"Cannot move {version.status} to {status}")
    if status == "approved":
        if version.created_by == p.user_id:
            raise AppError(409, "self_approval", "An author cannot approve their own version")
        if (
            s.scalar(select(GuidelineSection.id).where(GuidelineSection.version_id == version.id))
            is None
        ):
            raise AppError(422, "no_sections", "Add at least one section before approval")
        version.approved_by = p.user_id
    audit.record(
        s,
        p.actor,
        "guideline_version.status_changed",
        entity_type="guideline_version",
        entity_id=version.id,
        from_state=version.status,
        to_state=status,
    )
    version.status = status
    s.flush()


# --- rules ------------------------------------------------------------------------------------


def create_rule(s: Session, p: Principal, *, code: str, name: str, category: str) -> RuleDefinition:
    if category not in RULE_CATEGORIES:
        raise AppError(422, "invalid_category", "Unknown rule category")
    rule = RuleDefinition(tenant_id=p.tenant_id, code=code, name=name, category=category)
    s.add(rule)
    try:
        s.flush()
    except IntegrityError as exc:
        raise _conflict(exc, "rule_exists", "A rule with this code exists") from exc
    audit.record(
        s, p.actor, "rule.created", entity_type="rule", entity_id=rule.id, details={"code": code}
    )
    return rule


@dataclass(frozen=True)
class ApplicabilityIn:
    program_code: str | None = None
    product_code: str | None = None
    lifecycle_stage: str | None = None
    jurisdiction: str | None = None


def create_rule_version(
    s: Session,
    p: Principal,
    rule: RuleDefinition,
    *,
    definition: dict[str, Any],
    applicability: list[ApplicabilityIn],
    guideline_section_id: uuid.UUID | None,
    effective_from: date,
    effective_to: date | None,
) -> RuleVersion:
    try:
        engine.parse(definition)
    except engine.RuleError as exc:
        raise AppError(422, "invalid_rule", "The rule definition is invalid", str(exc)) from exc
    if effective_to is not None and effective_to <= effective_from:
        raise AppError(422, "invalid_dates", "effective_to must be after effective_from")
    if guideline_section_id is not None:
        get_owned(s, GuidelineSection, guideline_section_id, p)
    for a in applicability:
        if a.lifecycle_stage and a.lifecycle_stage not in {x.value for x in LifecycleStage}:
            raise AppError(422, "invalid_applicability", "Unknown lifecycle stage")
    latest = s.scalar(
        select(RuleVersion.version_number)
        .where(RuleVersion.rule_id == rule.id)
        .order_by(RuleVersion.version_number.desc())
        .limit(1)
    )
    v = RuleVersion(
        tenant_id=p.tenant_id,
        rule_id=rule.id,
        version_number=(latest or 0) + 1,
        definition=definition,
        config_hash=engine.config_hash(definition),
        guideline_section_id=guideline_section_id,
        effective_from=effective_from,
        effective_to=effective_to,
        created_by=p.user_id,
    )
    s.add(v)
    s.flush()
    for a in applicability:
        s.add(
            RuleApplicability(
                tenant_id=p.tenant_id,
                rule_version_id=v.id,
                program_code=a.program_code,
                product_code=a.product_code,
                lifecycle_stage=a.lifecycle_stage,
                jurisdiction=a.jurisdiction,
            )
        )
    s.flush()
    audit.record(
        s,
        p.actor,
        "rule_version.created",
        entity_type="rule_version",
        entity_id=v.id,
        details={"rule": rule.code, "version": v.version_number},
    )
    return v


def add_test(
    s: Session,
    p: Principal,
    version: RuleVersion,
    *,
    name: str,
    context: dict[str, Any],
    expect_match: bool,
) -> RuleTestCase:
    if version.status != "draft":
        raise AppError(409, "version_frozen", "Only draft versions can be edited")
    t = RuleTestCase(
        tenant_id=p.tenant_id,
        rule_version_id=version.id,
        name=name,
        context=context,
        expect_match=expect_match,
    )
    s.add(t)
    s.flush()
    return t


def run_tests(s: Session, version: RuleVersion) -> list[dict[str, Any]]:
    spec = engine.parse(version.definition)
    out = []
    for t in s.scalars(
        select(RuleTestCase)
        .where(RuleTestCase.rule_version_id == version.id)
        .order_by(RuleTestCase.name)
    ):
        matched, _ = engine.evaluate(spec, t.context)
        out.append(
            {
                "id": str(t.id),
                "name": t.name,
                "expected": t.expect_match,
                "actual": matched,
                "passed": matched == t.expect_match,
            }
        )
    return out


def submit(s: Session, p: Principal, version: RuleVersion) -> None:
    if version.status != "draft":
        raise AppError(409, "invalid_transition", "Only drafts can be submitted")
    if version.guideline_section_id is None:
        raise AppError(422, "source_required", "Cite a guideline section before submitting")
    if (
        s.scalar(
            select(RuleApplicability.id).where(RuleApplicability.rule_version_id == version.id)
        )
        is None
    ):
        raise AppError(422, "applicability_required", "State where the rule applies")
    results = run_tests(s, version)
    if not results:
        raise AppError(422, "tests_required", "Add at least one test case")
    if not all(r["passed"] for r in results):
        raise AppError(422, "tests_failing", "All test cases must pass", extra={"tests": results})
    audit.record(
        s,
        p.actor,
        "rule_version.submitted",
        entity_type="rule_version",
        entity_id=version.id,
        from_state="draft",
        to_state="pending_approval",
    )
    version.status = "pending_approval"
    s.flush()


def decide(s: Session, p: Principal, version: RuleVersion, approve: bool, note: str) -> None:
    if version.status != "pending_approval":
        raise AppError(409, "invalid_transition", "Only submitted versions can be decided")
    if approve:
        if version.created_by == p.user_id:
            raise AppError(409, "self_approval", "An author cannot approve their own rule")
        section = s.get(GuidelineSection, version.guideline_section_id)
        gv = s.get(GuidelineVersion, section.version_id) if section else None
        if gv is None or gv.status != "approved":
            raise AppError(
                422, "source_not_approved", "The cited guideline version is not approved"
            )
        if not all(r["passed"] for r in run_tests(s, version)):
            raise AppError(422, "tests_failing", "All test cases must pass")
        version.approved_by, version.approved_at = p.user_id, utcnow()
    audit.record(
        s,
        p.actor,
        "rule_version.approved" if approve else "rule_version.rejected",
        entity_type="rule_version",
        entity_id=version.id,
        from_state=version.status,
        to_state="approved" if approve else "retired",
        details={"note": note[:200]},
    )
    version.status = "approved" if approve else "retired"
    s.flush()


def retire(s: Session, p: Principal, version: RuleVersion) -> None:
    if version.status != "approved":
        raise AppError(409, "invalid_transition", "Only approved versions can be retired")
    audit.record(
        s,
        p.actor,
        "rule_version.retired",
        entity_type="rule_version",
        entity_id=version.id,
        from_state="approved",
        to_state="retired",
    )
    version.status = "retired"
    s.flush()


# --- evaluation -------------------------------------------------------------------------------


def build_context(
    s: Session, case: MortgageCase, event: MortgageEvent | None, as_of: date
) -> dict[str, Any]:
    ctx: dict[str, Any] = {
        "case.stage": case.lifecycle_stage,
        "case.status": case.status,
        "case.loan_purpose": case.loan_purpose,
        "case.property_state": case.property_state,
        "documents.types": sorted(
            {
                t
                for t in s.scalars(
                    select(CaseDocument.declared_type).where(CaseDocument.case_id == case.id)
                )
                if t
            }
        ),
    }
    if case.product_id:
        product = s.get(LoanProduct, case.product_id)
        program = s.get(LoanProgram, product.program_id) if product else None
        if product and program:
            ctx |= {
                "program.code": program.code,
                "product.code": product.code,
                "product.version": product.version,
            }
    if event is not None:
        ctx |= {"event.type": event.event_type, "event.category": _CATEGORY.get(event.event_type)}
    entity_ids = [
        e
        for e in s.scalars(
            select(LoanParticipant.entity_id).where(LoanParticipant.case_id == case.id)
        )
        if e
    ]
    if entity_ids:
        end_of_day = datetime.combine(as_of, time.max, tzinfo=UTC)
        for f in temporal.facts_as_of(s, case.tenant_id, entity_ids, end_of_day, utcnow()):
            if FACT_TYPES.get(f.fact_type):
                continue  # sensitive facts never feed rules
            for key, value in f.value.items():
                ctx[f"fact.{f.fact_type}.{key}"] = value
    return {k: v for k, v in ctx.items() if v is not None}


def _applies(
    a: RuleApplicability, case: MortgageCase, ctx: dict[str, Any], jurisdiction: str | None
) -> bool:
    return (
        (a.program_code is None or a.program_code == ctx.get("program.code"))
        and (a.product_code is None or a.product_code == ctx.get("product.code"))
        and (a.lifecycle_stage is None or a.lifecycle_stage == case.lifecycle_stage)
        and (a.jurisdiction is None or a.jurisdiction == jurisdiction)
    )


def evaluate_case(
    s: Session,
    p: Principal,
    case: MortgageCase,
    *,
    as_of: date | None,
    trigger_event_id: uuid.UUID | None,
) -> list[RuleEvaluation]:
    """Evaluate every approved, in-window, applicable rule version against the case."""
    event = None
    if trigger_event_id is not None:
        event = get_owned(s, MortgageEvent, trigger_event_id, p)
        if event.case_id != case.id:
            raise AppError(422, "wrong_case", "The event belongs to another case")
        if event.verification_status != "verified":
            raise AppError(422, "event_not_verified", "Only verified events can trigger rules")
    as_of = as_of or utcnow().date()
    ctx = build_context(s, case, event, as_of)
    product = s.get(LoanProduct, case.product_id) if case.product_id else None
    jurisdiction = (product.jurisdiction if product else None) or case.property_state
    versions = s.scalars(
        select(RuleVersion)
        .where(
            RuleVersion.tenant_id == p.tenant_id,
            RuleVersion.status == "approved",
            RuleVersion.effective_from <= as_of,
            (RuleVersion.effective_to.is_(None)) | (RuleVersion.effective_to > as_of),
        )
        .order_by(RuleVersion.created_at, RuleVersion.id)
    )
    results: list[RuleEvaluation] = []
    for v in versions:
        rows = list(
            s.scalars(select(RuleApplicability).where(RuleApplicability.rule_version_id == v.id))
        )
        if not any(_applies(a, case, ctx, jurisdiction) for a in rows):
            continue
        spec = engine.parse(v.definition)
        matched, trace = engine.evaluate(spec, ctx)
        ev = RuleEvaluation(
            tenant_id=p.tenant_id,
            rule_version_id=v.id,
            case_id=case.id,
            trigger_event_id=event.id if event else None,
            effective_date=as_of,
            context=ctx,
            matched=matched,
            trace=trace,
            evaluated_by=str(p.user_id),
            evaluated_at=utcnow(),
        )
        s.add(ev)
        s.flush()
        if matched:
            for action in spec.then:
                open_same = s.scalars(
                    select(WorkflowExecution).where(
                        WorkflowExecution.case_id == case.id,
                        WorkflowExecution.rule_version_id == v.id,
                        WorkflowExecution.action_type == action.action,
                        WorkflowExecution.status == "proposed",
                    )
                )
                if any(x.params == action.params for x in open_same):
                    continue  # an identical proposal is still open
                s.add(
                    WorkflowExecution(
                        tenant_id=p.tenant_id,
                        evaluation_id=ev.id,
                        case_id=case.id,
                        rule_version_id=v.id,
                        action_type=action.action,
                        params=action.params,
                    )
                )
        results.append(ev)
    s.flush()
    audit.record(
        s,
        p.actor,
        "mortgage_case.rules_evaluated",
        entity_type="mortgage_case",
        entity_id=case.id,
        details={"evaluated": len(results), "matched": sum(1 for r in results if r.matched)},
    )
    return results


def settle_action(
    s: Session, p: Principal, execution: WorkflowExecution, *, execute: bool, note: str
) -> WorkflowOutcome:
    if execution.status != "proposed":
        raise AppError(409, "already_settled", "This action was already settled")
    case = get_owned(s, MortgageCase, execution.case_id, p)
    if execute:
        params = execution.params
        if execution.action_type == "request_document":
            temporal.record_event(
                s,
                p,
                case,
                event_type="underwriting.condition_issued",
                valid_time=utcnow(),
                source="system",
                payload={
                    "document_type": params["document_type"],
                    "rule_version_id": str(execution.rule_version_id),
                },
            )
        elif execution.action_type == "advance_stage":
            case_service.advance_stage(s, p, case, LifecycleStage(params["stage"]), case.version)
        # flag_exception records the outcome and audit row only.
    audit.record(
        s,
        p.actor,
        "workflow_action.executed" if execute else "workflow_action.dismissed",
        entity_type="workflow_execution",
        entity_id=execution.id,
        details={"action": execution.action_type},
    )
    execution.status = "executed" if execute else "dismissed"
    outcome = WorkflowOutcome(
        tenant_id=p.tenant_id,
        execution_id=execution.id,
        outcome=execution.status,
        note=note[:300],
        actor_id=str(p.user_id),
        recorded_at=utcnow(),
    )
    s.add(outcome)
    s.flush()
    return outcome
