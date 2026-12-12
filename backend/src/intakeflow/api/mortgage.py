"""Mortgage domain API: taxonomy, programs/products, cases, participants, linked documents."""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core import pagination
from intakeflow.core.db import get_session
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage import service
from intakeflow.mortgage.models import (
    CaseDocument,
    LoanParticipant,
    LoanProduct,
    LoanProgram,
    MortgageCase,
)
from intakeflow.mortgage.taxonomy import DOCUMENT_TYPES, EVENT_TYPES, LifecycleStage

router = APIRouter(prefix="/mortgage", tags=["mortgage"])
DbSession = Annotated[Session, Depends(get_session)]
CasesRead = Annotated[Principal, Depends(require(P.CASES_READ))]
CasesManage = Annotated[Principal, Depends(require(P.CASES_MANAGE))]
KnowledgeRead = Annotated[Principal, Depends(require(P.KNOWLEDGE_READ))]
KnowledgeManage = Annotated[Principal, Depends(require(P.KNOWLEDGE_MANAGE))]


# --- taxonomy and knowledge ------------------------------------------------------------


class EventTypeOut(BaseModel):
    code: str
    category: str
    sensitive: bool


class DocumentTypeOut(BaseModel):
    code: str
    family: str
    label: str
    typical_stages: list[str]


class TaxonomyOut(BaseModel):
    lifecycle_stages: list[str]
    event_types: list[EventTypeOut]
    document_types: list[DocumentTypeOut]


class ProgramOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    authority: str
    description: str


class ProductOut(BaseModel):
    id: uuid.UUID
    program_code: str
    code: str
    name: str
    investor: str | None
    jurisdiction: str | None
    version: int
    status: str
    effective_from: date
    effective_to: date | None


class ProductCreate(BaseModel):
    program_code: str = Field(min_length=1, max_length=32)
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    name: str = Field(min_length=1, max_length=150)
    investor: str | None = Field(default=None, max_length=100)
    jurisdiction: str | None = Field(default=None, max_length=32)
    effective_from: date
    effective_to: date | None = None


class ProductStatusRequest(BaseModel):
    status: str = Field(pattern=r"^(approved|retired)$")


def _product_out(s: Session, p: LoanProduct) -> ProductOut:
    program = s.get(LoanProgram, p.program_id)
    assert program is not None
    return ProductOut(
        id=p.id,
        program_code=program.code,
        code=p.code,
        name=p.name,
        investor=p.investor,
        jurisdiction=p.jurisdiction,
        version=p.version,
        status=p.status,
        effective_from=p.effective_from,
        effective_to=p.effective_to,
    )


@router.get("/taxonomy", response_model=TaxonomyOut)
def get_taxonomy(_: KnowledgeRead) -> TaxonomyOut:
    return TaxonomyOut(
        lifecycle_stages=[s.value for s in LifecycleStage],
        event_types=[
            EventTypeOut(code=e.code, category=e.category, sensitive=e.sensitive)
            for e in EVENT_TYPES
        ],
        document_types=[
            DocumentTypeOut(
                code=d.code,
                family=d.family,
                label=d.label,
                typical_stages=[x.value for x in d.typical_stages],
            )
            for d in DOCUMENT_TYPES
        ],
    )


@router.get("/programs", response_model=list[ProgramOut])
def list_programs(s: DbSession, principal: KnowledgeRead) -> list[ProgramOut]:
    rows = s.scalars(
        select(LoanProgram)
        .where(LoanProgram.tenant_id == principal.tenant_id)
        .order_by(LoanProgram.code)
    )
    return [
        ProgramOut(
            id=p.id, code=p.code, name=p.name, authority=p.authority, description=p.description
        )
        for p in rows
    ]


@router.get("/products", response_model=list[ProductOut])
def list_products(
    s: DbSession,
    principal: KnowledgeRead,
    program_code: Annotated[str | None, Query(max_length=32)] = None,
    status: Annotated[str | None, Query(max_length=16)] = None,
) -> list[ProductOut]:
    stmt = select(LoanProduct).where(LoanProduct.tenant_id == principal.tenant_id)
    if status:
        stmt = stmt.where(LoanProduct.status == status)
    products = [
        _product_out(s, p) for p in s.scalars(stmt.order_by(LoanProduct.code, LoanProduct.version))
    ]
    return [p for p in products if program_code is None or p.program_code == program_code]


@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(body: ProductCreate, s: DbSession, principal: KnowledgeManage) -> ProductOut:
    product = service.create_product(s, principal, **body.model_dump())
    return _product_out(s, product)


@router.post("/products/{product_id}/status", response_model=ProductOut)
def set_product_status(
    product_id: uuid.UUID, body: ProductStatusRequest, s: DbSession, principal: KnowledgeManage
) -> ProductOut:
    product = get_owned(s, LoanProduct, product_id, principal)
    service.set_product_status(s, principal, product, body.status)
    return _product_out(s, product)


# --- cases ---------------------------------------------------------------------------


class CaseCreate(BaseModel):
    case_number: str = Field(min_length=1, max_length=64)
    product_id: uuid.UUID | None = None
    lifecycle_stage: LifecycleStage = LifecycleStage.APPLICATION
    loan_purpose: str | None = Field(default=None, max_length=32)
    property_state: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")


class StageRequest(BaseModel):
    stage: LifecycleStage
    expected_version: int


class ParticipantCreate(BaseModel):
    role: str = Field(max_length=32)
    display_name: str = Field(min_length=1, max_length=200)
    identifier_scheme: str | None = Field(default=None, max_length=32)
    identifier_value: str | None = Field(default=None, max_length=128)


class DocumentLinkCreate(BaseModel):
    document_id: uuid.UUID
    declared_type: str | None = Field(default=None, max_length=64)


class ParticipantOut(BaseModel):
    id: uuid.UUID
    role: str
    display_name: str
    entity_id: uuid.UUID | None


class DocumentLinkOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    declared_type: str | None
    created_at: datetime


class CaseOut(BaseModel):
    id: uuid.UUID
    case_number: str
    product_id: uuid.UUID | None
    lifecycle_stage: str
    status: str
    loan_purpose: str | None
    property_state: str | None
    opened_at: datetime
    closed_at: datetime | None
    version: int
    created_at: datetime


class CaseDetail(CaseOut):
    participants: list[ParticipantOut]
    documents: list[DocumentLinkOut]


class CasePage(BaseModel):
    items: list[CaseOut]
    next_cursor: str | None


def _case_out(c: MortgageCase) -> CaseOut:
    return CaseOut(
        id=c.id,
        case_number=c.case_number,
        product_id=c.product_id,
        lifecycle_stage=c.lifecycle_stage,
        status=c.status,
        loan_purpose=c.loan_purpose,
        property_state=c.property_state,
        opened_at=c.opened_at,
        closed_at=c.closed_at,
        version=c.version,
        created_at=c.created_at,
    )


def _detail(s: Session, c: MortgageCase) -> CaseDetail:
    parts = s.scalars(
        select(LoanParticipant)
        .where(LoanParticipant.case_id == c.id)
        .order_by(LoanParticipant.created_at, LoanParticipant.id)
    )
    docs = s.scalars(
        select(CaseDocument)
        .where(CaseDocument.case_id == c.id)
        .order_by(CaseDocument.created_at, CaseDocument.id)
    )
    return CaseDetail(
        **_case_out(c).model_dump(),
        participants=[
            ParticipantOut(id=p.id, role=p.role, display_name=p.display_name, entity_id=p.entity_id)
            for p in parts
        ],
        documents=[
            DocumentLinkOut(
                id=d.id,
                document_id=d.document_id,
                declared_type=d.declared_type,
                created_at=d.created_at,
            )
            for d in docs
        ],
    )


@router.post("/cases", response_model=CaseDetail, status_code=201)
def create_case(body: CaseCreate, s: DbSession, principal: CasesManage) -> CaseDetail:
    case = service.create_case(s, principal, **body.model_dump())
    return _detail(s, case)


@router.get("/cases", response_model=CasePage)
def list_cases(
    s: DbSession,
    principal: CasesRead,
    stage: Annotated[LifecycleStage | None, Query()] = None,
    status: Annotated[str | None, Query(max_length=16)] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = 50,
) -> CasePage:
    stmt = select(MortgageCase).where(MortgageCase.tenant_id == principal.tenant_id)
    if stage:
        stmt = stmt.where(MortgageCase.lifecycle_stage == stage.value)
    if status:
        stmt = stmt.where(MortgageCase.status == status)
    rows = list(
        s.scalars(pagination.apply(stmt, MortgageCase.created_at, MortgageCase.id, cursor, limit))
    )
    more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = pagination.encode(rows[-1].created_at, rows[-1].id) if more and rows else None
    return CasePage(items=[_case_out(c) for c in rows], next_cursor=next_cursor)


@router.get("/cases/{case_id}", response_model=CaseDetail)
def get_case(case_id: uuid.UUID, s: DbSession, principal: CasesRead) -> CaseDetail:
    return _detail(s, get_owned(s, MortgageCase, case_id, principal))


@router.post("/cases/{case_id}/stage", response_model=CaseDetail)
def change_stage(
    case_id: uuid.UUID, body: StageRequest, s: DbSession, principal: CasesManage
) -> CaseDetail:
    case = get_owned(s, MortgageCase, case_id, principal)
    service.advance_stage(s, principal, case, body.stage, body.expected_version)
    return _detail(s, case)


@router.post("/cases/{case_id}/participants", response_model=CaseDetail, status_code=201)
def add_participant(
    case_id: uuid.UUID, body: ParticipantCreate, s: DbSession, principal: CasesManage
) -> CaseDetail:
    case = get_owned(s, MortgageCase, case_id, principal)
    service.add_participant(
        s,
        principal,
        case,
        body.role,
        body.display_name,
        body.identifier_scheme,
        body.identifier_value,
    )
    return _detail(s, case)


@router.post("/cases/{case_id}/documents", response_model=CaseDetail, status_code=201)
def link_document(
    case_id: uuid.UUID, body: DocumentLinkCreate, s: DbSession, principal: CasesManage
) -> CaseDetail:
    case = get_owned(s, MortgageCase, case_id, principal)
    service.link_document(s, principal, case, body.document_id, body.declared_type)
    return _detail(s, case)
