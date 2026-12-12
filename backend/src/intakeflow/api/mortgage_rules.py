"""Knowledge & rules API: guidelines, rule lifecycle, case evaluation, workflow actions."""

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.core.db import get_session
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import Permission as P
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage import rules_service as svc
from intakeflow.mortgage.models import MortgageCase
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
)

router = APIRouter(prefix="/mortgage", tags=["mortgage-rules"])
DbSession = Annotated[Session, Depends(get_session)]
Read = Annotated[Principal, Depends(require(P.RULES_READ))]
Author = Annotated[Principal, Depends(require(P.RULES_AUTHOR))]
Approve = Annotated[Principal, Depends(require(P.RULES_APPROVE))]
Execute = Annotated[Principal, Depends(require(P.WORKFLOWS_EXECUTE))]
CasesRead = Annotated[Principal, Depends(require(P.CASES_READ))]


# --- guidelines ----------------------------------------------------------------------------


class SourceCreate(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    title: str = Field(min_length=1, max_length=200)
    authority: str = Field(min_length=1, max_length=120)


class GuidelineVersionCreate(BaseModel):
    source_id: uuid.UUID
    label: str = Field(min_length=1, max_length=64)
    effective_from: date
    effective_to: date | None = None


class SectionCreate(BaseModel):
    section_ref: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=600)


class StatusBody(BaseModel):
    status: str = Field(pattern=r"^(approved|retired)$")


class SectionOut(BaseModel):
    id: uuid.UUID
    section_ref: str
    title: str
    summary: str


class GuidelineVersionOut(BaseModel):
    id: uuid.UUID
    label: str
    status: str
    effective_from: date
    effective_to: date | None
    sections: list[SectionOut]


class SourceOut(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    authority: str
    versions: list[GuidelineVersionOut]


def _gv_out(s: Session, v: GuidelineVersion) -> GuidelineVersionOut:
    secs = s.scalars(
        select(GuidelineSection)
        .where(GuidelineSection.version_id == v.id)
        .order_by(GuidelineSection.section_ref)
    )
    return GuidelineVersionOut(
        id=v.id,
        label=v.label,
        status=v.status,
        effective_from=v.effective_from,
        effective_to=v.effective_to,
        sections=[
            SectionOut(id=x.id, section_ref=x.section_ref, title=x.title, summary=x.summary)
            for x in secs
        ],
    )


@router.get("/guidelines", response_model=list[SourceOut])
def list_guidelines(s: DbSession, principal: Read) -> list[SourceOut]:
    out = []
    for src in s.scalars(
        select(GuidelineSource)
        .where(GuidelineSource.tenant_id == principal.tenant_id)
        .order_by(GuidelineSource.code)
    ):
        versions = s.scalars(
            select(GuidelineVersion)
            .where(GuidelineVersion.source_id == src.id)
            .order_by(GuidelineVersion.effective_from)
        )
        out.append(
            SourceOut(
                id=src.id,
                code=src.code,
                title=src.title,
                authority=src.authority,
                versions=[_gv_out(s, v) for v in versions],
            )
        )
    return out


@router.post("/guidelines/sources", response_model=SourceOut, status_code=201)
def create_source(body: SourceCreate, s: DbSession, principal: Author) -> SourceOut:
    src = svc.create_source(s, principal, **body.model_dump())
    return SourceOut(
        id=src.id, code=src.code, title=src.title, authority=src.authority, versions=[]
    )


@router.post("/guidelines/versions", response_model=GuidelineVersionOut, status_code=201)
def create_guideline_version(
    body: GuidelineVersionCreate, s: DbSession, principal: Author
) -> GuidelineVersionOut:
    return _gv_out(s, svc.create_guideline_version(s, principal, **body.model_dump()))


@router.post(
    "/guidelines/versions/{version_id}/sections",
    response_model=GuidelineVersionOut,
    status_code=201,
)
def add_section(
    version_id: uuid.UUID, body: SectionCreate, s: DbSession, principal: Author
) -> GuidelineVersionOut:
    v = get_owned(s, GuidelineVersion, version_id, principal)
    svc.add_section(s, principal, v, **body.model_dump())
    return _gv_out(s, v)


@router.post("/guidelines/versions/{version_id}/status", response_model=GuidelineVersionOut)
def set_guideline_status(
    version_id: uuid.UUID, body: StatusBody, s: DbSession, principal: Approve
) -> GuidelineVersionOut:
    v = get_owned(s, GuidelineVersion, version_id, principal)
    svc.set_guideline_status(s, principal, v, body.status)
    return _gv_out(s, v)


# --- rules ---------------------------------------------------------------------------------


class RuleCreate(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    name: str = Field(min_length=1, max_length=200)
    category: str = Field(max_length=32)


class ApplicabilityBody(BaseModel):
    program_code: str | None = None
    product_code: str | None = None
    lifecycle_stage: str | None = None
    jurisdiction: str | None = None


class RuleVersionCreate(BaseModel):
    definition: dict[str, Any]
    applicability: list[ApplicabilityBody] = Field(min_length=1, max_length=20)
    guideline_section_id: uuid.UUID | None = None
    effective_from: date
    effective_to: date | None = None


class TestCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    context: dict[str, Any]
    expect_match: bool


class DecisionBody(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=300)


class TestOut(BaseModel):
    id: uuid.UUID
    name: str
    context: dict[str, Any]
    expect_match: bool


class RuleVersionOut(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    rule_code: str
    rule_name: str
    category: str
    version_number: int
    status: str
    definition: dict[str, Any]
    config_hash: str
    guideline_section_id: uuid.UUID | None
    effective_from: date
    effective_to: date | None
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    applicability: list[ApplicabilityBody]
    tests: list[TestOut]


def _rv_out(s: Session, v: RuleVersion) -> RuleVersionOut:
    rule = s.get(RuleDefinition, v.rule_id)
    assert rule is not None
    app = s.scalars(select(RuleApplicability).where(RuleApplicability.rule_version_id == v.id))
    tests = s.scalars(
        select(RuleTestCase).where(RuleTestCase.rule_version_id == v.id).order_by(RuleTestCase.name)
    )
    return RuleVersionOut(
        id=v.id,
        rule_id=v.rule_id,
        rule_code=rule.code,
        rule_name=rule.name,
        category=rule.category,
        version_number=v.version_number,
        status=v.status,
        definition=v.definition,
        config_hash=v.config_hash,
        guideline_section_id=v.guideline_section_id,
        effective_from=v.effective_from,
        effective_to=v.effective_to,
        created_by=v.created_by,
        approved_by=v.approved_by,
        applicability=[
            ApplicabilityBody(
                program_code=a.program_code,
                product_code=a.product_code,
                lifecycle_stage=a.lifecycle_stage,
                jurisdiction=a.jurisdiction,
            )
            for a in app
        ],
        tests=[
            TestOut(id=t.id, name=t.name, context=t.context, expect_match=t.expect_match)
            for t in tests
        ],
    )


@router.get("/rules", response_model=list[RuleVersionOut])
def list_rule_versions(s: DbSession, principal: Read) -> list[RuleVersionOut]:
    versions = s.scalars(
        select(RuleVersion)
        .join(RuleDefinition, RuleDefinition.id == RuleVersion.rule_id)
        .where(RuleVersion.tenant_id == principal.tenant_id)
        .order_by(RuleDefinition.code, RuleVersion.version_number.desc())
    )
    return [_rv_out(s, v) for v in versions]


@router.post("/rules", response_model=uuid.UUID, status_code=201)
def create_rule(body: RuleCreate, s: DbSession, principal: Author) -> uuid.UUID:
    return svc.create_rule(s, principal, **body.model_dump()).id


@router.post("/rules/{rule_id}/versions", response_model=RuleVersionOut, status_code=201)
def create_rule_version(
    rule_id: uuid.UUID, body: RuleVersionCreate, s: DbSession, principal: Author
) -> RuleVersionOut:
    rule = get_owned(s, RuleDefinition, rule_id, principal)
    v = svc.create_rule_version(
        s,
        principal,
        rule,
        definition=body.definition,
        applicability=[svc.ApplicabilityIn(**a.model_dump()) for a in body.applicability],
        guideline_section_id=body.guideline_section_id,
        effective_from=body.effective_from,
        effective_to=body.effective_to,
    )
    return _rv_out(s, v)


@router.post("/rule-versions/{version_id}/tests", response_model=RuleVersionOut, status_code=201)
def add_test(
    version_id: uuid.UUID, body: TestCreate, s: DbSession, principal: Author
) -> RuleVersionOut:
    v = get_owned(s, RuleVersion, version_id, principal)
    svc.add_test(s, principal, v, **body.model_dump())
    return _rv_out(s, v)


@router.post("/rule-versions/{version_id}/run-tests")
def run_tests(version_id: uuid.UUID, s: DbSession, principal: Read) -> list[dict[str, Any]]:
    return svc.run_tests(s, get_owned(s, RuleVersion, version_id, principal))


@router.post("/rule-versions/{version_id}/submit", response_model=RuleVersionOut)
def submit(version_id: uuid.UUID, s: DbSession, principal: Author) -> RuleVersionOut:
    v = get_owned(s, RuleVersion, version_id, principal)
    svc.submit(s, principal, v)
    return _rv_out(s, v)


@router.post("/rule-versions/{version_id}/decision", response_model=RuleVersionOut)
def decide(
    version_id: uuid.UUID, body: DecisionBody, s: DbSession, principal: Approve
) -> RuleVersionOut:
    v = get_owned(s, RuleVersion, version_id, principal)
    svc.decide(s, principal, v, body.approve, body.note)
    return _rv_out(s, v)


@router.post("/rule-versions/{version_id}/retire", response_model=RuleVersionOut)
def retire(version_id: uuid.UUID, s: DbSession, principal: Approve) -> RuleVersionOut:
    v = get_owned(s, RuleVersion, version_id, principal)
    svc.retire(s, principal, v)
    return _rv_out(s, v)


# --- evaluation and actions ------------------------------------------------------------------


class EvaluateBody(BaseModel):
    as_of: date | None = None
    trigger_event_id: uuid.UUID | None = None


class EvaluationOut(BaseModel):
    id: uuid.UUID
    rule_version_id: uuid.UUID
    rule_code: str
    version_number: int
    effective_date: date
    matched: bool
    trace: list[Any]
    evaluated_at: datetime


class ActionOut(BaseModel):
    id: uuid.UUID
    case_id: uuid.UUID
    rule_version_id: uuid.UUID
    action_type: str
    params: dict[str, Any]
    status: str
    created_at: datetime


class SettleBody(BaseModel):
    note: str = Field(default="", max_length=300)


def _eval_out(s: Session, e: RuleEvaluation) -> EvaluationOut:
    v = s.get(RuleVersion, e.rule_version_id)
    assert v is not None
    rule = s.get(RuleDefinition, v.rule_id)
    assert rule is not None
    return EvaluationOut(
        id=e.id,
        rule_version_id=v.id,
        rule_code=rule.code,
        version_number=v.version_number,
        effective_date=e.effective_date,
        matched=e.matched,
        trace=e.trace,
        evaluated_at=e.evaluated_at,
    )


def _action_out(a: WorkflowExecution) -> ActionOut:
    return ActionOut(
        id=a.id,
        case_id=a.case_id,
        rule_version_id=a.rule_version_id,
        action_type=a.action_type,
        params=a.params,
        status=a.status,
        created_at=a.created_at,
    )


@router.post("/cases/{case_id}/evaluate", response_model=list[EvaluationOut])
def evaluate_case(
    case_id: uuid.UUID, body: EvaluateBody, s: DbSession, principal: Execute
) -> list[EvaluationOut]:
    case = get_owned(s, MortgageCase, case_id, principal)
    rows = svc.evaluate_case(
        s, principal, case, as_of=body.as_of, trigger_event_id=body.trigger_event_id
    )
    return [_eval_out(s, e) for e in rows]


@router.get("/cases/{case_id}/evaluations", response_model=list[EvaluationOut])
def case_evaluations(case_id: uuid.UUID, s: DbSession, principal: CasesRead) -> list[EvaluationOut]:
    case = get_owned(s, MortgageCase, case_id, principal)
    rows = s.scalars(
        select(RuleEvaluation)
        .where(RuleEvaluation.case_id == case.id)
        .order_by(RuleEvaluation.evaluated_at.desc())
        .limit(100)
    )
    return [_eval_out(s, e) for e in rows]


@router.get("/cases/{case_id}/actions", response_model=list[ActionOut])
def case_actions(case_id: uuid.UUID, s: DbSession, principal: CasesRead) -> list[ActionOut]:
    case = get_owned(s, MortgageCase, case_id, principal)
    rows = s.scalars(
        select(WorkflowExecution)
        .where(WorkflowExecution.case_id == case.id)
        .order_by(WorkflowExecution.created_at.desc())
    )
    return [_action_out(a) for a in rows]


@router.post("/actions/{action_id}/execute", response_model=ActionOut)
def execute_action(
    action_id: uuid.UUID, body: SettleBody, s: DbSession, principal: Execute
) -> ActionOut:
    a = get_owned(s, WorkflowExecution, action_id, principal)
    svc.settle_action(s, principal, a, execute=True, note=body.note)
    return _action_out(a)


@router.post("/actions/{action_id}/dismiss", response_model=ActionOut)
def dismiss_action(
    action_id: uuid.UUID, body: SettleBody, s: DbSession, principal: Execute
) -> ActionOut:
    a = get_owned(s, WorkflowExecution, action_id, principal)
    svc.settle_action(s, principal, a, execute=False, note=body.note)
    return _action_out(a)
