"""Mortgage case operations. Everything commits in the caller's transaction with its audit row."""

import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.audit.service import Actor
from intakeflow.core.clock import utcnow
from intakeflow.core.correlation import get_correlation_id
from intakeflow.core.errors import AppError
from intakeflow.documents.models import Document
from intakeflow.identity.deps import Principal
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage import temporal
from intakeflow.mortgage.models import (
    CaseDocument,
    LegalHold,
    LoanParticipant,
    LoanProduct,
    LoanProgram,
    MortgageCase,
)
from intakeflow.mortgage.taxonomy import (
    DOCUMENT_TYPE_CODES,
    LOAN_PROGRAMS,
    PARTICIPANT_ROLES,
    TERMINAL_STAGES,
    LifecycleStage,
)


def seed_programs(s: Session, tenant_id: uuid.UUID) -> None:
    have = set(s.scalars(select(LoanProgram.code).where(LoanProgram.tenant_id == tenant_id)))
    for p in LOAN_PROGRAMS:
        if p.code not in have:
            s.add(
                LoanProgram(
                    tenant_id=tenant_id,
                    code=p.code,
                    name=p.name,
                    authority=p.authority,
                    description=p.description,
                )
            )
    s.flush()


def create_product(
    s: Session,
    principal: Principal,
    *,
    program_code: str,
    code: str,
    name: str,
    investor: str | None,
    jurisdiction: str | None,
    effective_from: date,
    effective_to: date | None,
) -> LoanProduct:
    program = s.scalar(
        select(LoanProgram).where(
            LoanProgram.tenant_id == principal.tenant_id, LoanProgram.code == program_code
        )
    )
    if program is None:
        raise AppError(422, "unknown_program", "Unknown loan program")
    if effective_to is not None and effective_to < effective_from:
        raise AppError(422, "invalid_dates", "effective_to is before effective_from")
    latest = s.scalar(
        select(LoanProduct.version)
        .where(LoanProduct.tenant_id == principal.tenant_id, LoanProduct.code == code)
        .order_by(LoanProduct.version.desc())
        .limit(1)
    )
    product = LoanProduct(
        tenant_id=principal.tenant_id,
        program_id=program.id,
        code=code,
        name=name,
        investor=investor,
        jurisdiction=jurisdiction,
        version=(latest or 0) + 1,
        status="draft",
        effective_from=effective_from,
        effective_to=effective_to,
        created_by=principal.user_id,
    )
    s.add(product)
    s.flush()
    audit.record(
        s,
        principal.actor,
        "loan_product.created",
        entity_type="loan_product",
        entity_id=product.id,
        details={"code": code, "version": product.version},
    )
    return product


def set_product_status(s: Session, principal: Principal, product: LoanProduct, status: str) -> None:
    allowed = {("draft", "approved"), ("approved", "retired"), ("draft", "retired")}
    if (product.status, status) not in allowed:
        raise AppError(409, "invalid_transition", f"Cannot move {product.status} to {status}")
    audit.record(
        s,
        principal.actor,
        "loan_product.status_changed",
        entity_type="loan_product",
        entity_id=product.id,
        from_state=product.status,
        to_state=status,
    )
    product.status = status


def create_case(
    s: Session,
    principal: Principal,
    *,
    case_number: str,
    product_id: uuid.UUID | None,
    lifecycle_stage: LifecycleStage,
    loan_purpose: str | None,
    property_state: str | None,
) -> MortgageCase:
    if product_id is not None:
        get_owned(s, LoanProduct, product_id, principal)
    case = MortgageCase(
        tenant_id=principal.tenant_id,
        case_number=case_number,
        product_id=product_id,
        lifecycle_stage=lifecycle_stage.value,
        loan_purpose=loan_purpose,
        property_state=property_state.upper() if property_state else None,
        opened_at=utcnow(),
        created_by=principal.user_id,
        correlation_id=get_correlation_id(),
    )
    s.add(case)
    try:
        s.flush()
    except IntegrityError as exc:
        raise AppError(409, "case_exists", "A case with this number already exists") from exc
    audit.record(
        s,
        principal.actor,
        "mortgage_case.created",
        entity_type="mortgage_case",
        entity_id=case.id,
        to_state=case.lifecycle_stage,
    )
    return case


def has_active_hold(s: Session, case_id: uuid.UUID) -> bool:
    return (
        s.scalar(
            select(LegalHold.id).where(
                LegalHold.case_id == case_id, LegalHold.released_at.is_(None)
            )
        )
        is not None
    )


def place_hold(s: Session, principal: Principal, case: MortgageCase, reason: str) -> LegalHold:
    if has_active_hold(s, case.id):
        raise AppError(409, "already_held", "The case already has an active legal hold")
    hold = LegalHold(
        tenant_id=principal.tenant_id, case_id=case.id, reason=reason, placed_by=principal.user_id
    )
    s.add(hold)
    s.flush()
    audit.record(
        s,
        principal.actor,
        "legal_hold.placed",
        entity_type="mortgage_case",
        entity_id=case.id,
        details={"hold_id": str(hold.id)},
    )
    return hold


def release_hold(s: Session, principal: Principal, hold: LegalHold) -> LegalHold:
    if hold.released_at is not None:
        raise AppError(409, "already_released", "The hold was already released")
    hold.released_by, hold.released_at = principal.user_id, utcnow()
    s.flush()
    audit.record(
        s,
        principal.actor,
        "legal_hold.released",
        entity_type="mortgage_case",
        entity_id=hold.case_id,
        details={"hold_id": str(hold.id)},
    )
    return hold


def advance_stage(
    s: Session,
    principal: Principal,
    case: MortgageCase,
    stage: LifecycleStage,
    expected_version: int,
) -> MortgageCase:
    if case.version != expected_version:
        raise AppError(409, "version_conflict", "The case was changed by someone else")
    if case.status == "closed":
        raise AppError(409, "case_closed", "The case is closed")
    if stage.value == case.lifecycle_stage:
        raise AppError(422, "no_change", "The case is already at this stage")
    if stage in TERMINAL_STAGES and has_active_hold(s, case.id):
        raise AppError(409, "legal_hold", "The case is under legal hold and cannot be closed")
    audit.record(
        s,
        principal.actor,
        "mortgage_case.stage_changed",
        entity_type="mortgage_case",
        entity_id=case.id,
        from_state=case.lifecycle_stage,
        to_state=stage.value,
    )
    case.lifecycle_stage = stage.value
    if stage in TERMINAL_STAGES:
        case.status = "closed"
        case.closed_at = utcnow()
    case.version += 1
    s.flush()
    return case


def add_participant(
    s: Session,
    principal: Principal,
    case: MortgageCase,
    role: str,
    display_name: str,
    identifier_scheme: str | None = None,
    identifier_value: str | None = None,
) -> LoanParticipant:
    if role not in PARTICIPANT_ROLES:
        raise AppError(422, "invalid_role", "Unknown participant role")
    # An identifier resolves to the same entity across cases, giving the party one history.
    entity = temporal.resolve_entity(
        s,
        principal,
        entity_type="borrower",
        display_name=display_name,
        scheme=identifier_scheme,
        value=identifier_value,
    )
    p = LoanParticipant(
        tenant_id=principal.tenant_id,
        case_id=case.id,
        role=role,
        display_name=display_name,
        entity_id=entity.id,
    )
    s.add(p)
    s.flush()
    # Names are sensitive: the audit row carries the role and ID only.
    audit.record(
        s,
        principal.actor,
        "mortgage_case.participant_added",
        entity_type="mortgage_case",
        entity_id=case.id,
        details={"participant_id": str(p.id), "role": role, "entity_id": str(entity.id)},
    )
    return p


def link_document(
    s: Session,
    principal: Principal,
    case: MortgageCase,
    document_id: uuid.UUID,
    declared_type: str | None,
) -> CaseDocument:
    if declared_type is not None and declared_type not in DOCUMENT_TYPE_CODES:
        raise AppError(422, "invalid_document_type", "Unknown document type")
    get_owned(s, Document, document_id, principal)
    existing = s.scalar(
        select(CaseDocument).where(
            CaseDocument.case_id == case.id, CaseDocument.document_id == document_id
        )
    )
    if existing is not None:
        raise AppError(409, "already_linked", "The document is already linked to this case")
    link = CaseDocument(
        tenant_id=principal.tenant_id,
        case_id=case.id,
        document_id=document_id,
        declared_type=declared_type,
        linked_by=principal.user_id,
    )
    s.add(link)
    s.flush()
    audit.record(
        s,
        principal.actor,
        "mortgage_case.document_linked",
        entity_type="mortgage_case",
        entity_id=case.id,
        details={"document_id": str(document_id), "declared_type": declared_type},
    )
    temporal.record_event(
        s,
        principal,
        case,
        event_type="document.received",
        valid_time=utcnow(),
        source="system",
        evidence=[temporal.EvidenceIn(document_id=document_id)],
        payload={"declared_type": declared_type},
    )
    return link


def system_actor(tenant_id: uuid.UUID) -> Actor:
    return Actor.system(tenant_id)
