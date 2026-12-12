"""Code-defined mortgage taxonomy: lifecycle, events, document types, loan programs.

These are identifiers and context only. They deliberately contain no eligibility thresholds or
document requirements: guideline content must come from versioned, approved sources (Phase 4),
never from this file. All sample data in the repository is synthetic.
"""

from dataclasses import dataclass
from enum import StrEnum


class LifecycleStage(StrEnum):
    LEAD_PREQUALIFICATION = "lead_prequalification"
    APPLICATION = "application"
    INITIAL_DISCLOSURES = "initial_disclosures"
    PROCESSING = "processing"
    VERIFICATION = "verification"  # income / assets / employment
    CREDIT_LIABILITIES = "credit_liabilities"
    APPRAISAL_PROPERTY = "appraisal_property"
    UNDERWRITING_SUBMISSION = "underwriting_submission"
    CONDITIONAL_APPROVAL = "conditional_approval"
    CONDITIONS_MANAGEMENT = "conditions_management"
    CLEAR_TO_CLOSE = "clear_to_close"
    CLOSING_PREPARATION = "closing_preparation"
    CLOSING_FUNDING = "closing_funding"
    DELIVERY_SALE_TRANSFER = "delivery_sale_transfer"
    SERVICING = "servicing"
    PAYMENT_ESCROW = "payment_escrow"
    DELINQUENCY_LOSS_MITIGATION = "delinquency_loss_mitigation"
    FORBEARANCE_MODIFICATION = "forbearance_modification"
    PAYOFF_CLOSURE = "payoff_closure"


# Catalogue order, not a mandatory path: not every loan follows every stage.
LIFECYCLE_ORDER: tuple[LifecycleStage, ...] = tuple(LifecycleStage)
TERMINAL_STAGES = frozenset({LifecycleStage.PAYOFF_CLOSURE})


@dataclass(frozen=True)
class EventTypeInfo:
    code: str
    category: str  # transaction | borrower | property
    # Borrower/property life events are only recorded when supported by evidence and authorized;
    # they are never inferred from weak or unrelated signals.
    sensitive: bool


def _events(category: str, sensitive: bool, *codes: str) -> list[EventTypeInfo]:
    return [EventTypeInfo(c, category, sensitive) for c in codes]


EVENT_TYPES: tuple[EventTypeInfo, ...] = tuple(
    _events(
        "transaction",
        False,
        "loan.application_received",
        "loan.disclosures_issued",
        "document.received",
        "document.classified",
        "document.extracted",
        "credit.report_received",
        "appraisal.completed",
        "underwriting.submitted",
        "underwriting.condition_issued",
        "underwriting.condition_cleared",
        "closing.disclosure_issued",
        "loan.funded",
        "loan.transferred",
        "loan.payment_missed",
        "loan.forbearance_requested",
        "loan.modification_approved",
        "loan.paid_off",
    )
    + _events(
        "borrower",
        True,
        "borrower.employment_changed",
        "borrower.income_changed",
        "borrower.marital_status_changed",
        "borrower.deceased",
        "borrower.bankruptcy_filed",
    )
    + _events(
        "property",
        True,
        "property.sold",
        "property.transferred",
        "property.occupancy_changed",
        "property.damaged",
        "property.ownership_changed",
    )
)
EVENT_CODES = frozenset(e.code for e in EVENT_TYPES)


@dataclass(frozen=True)
class DocumentTypeInfo:
    code: str
    family: str
    label: str
    typical_stages: tuple[LifecycleStage, ...]


_S = LifecycleStage
DOCUMENT_TYPES: tuple[DocumentTypeInfo, ...] = (
    DocumentTypeInfo(
        "urla_1003", "application", "Uniform Residential Loan Application", (_S.APPLICATION,)
    ),
    DocumentTypeInfo(
        "government_id", "identity", "Government-issued photo ID", (_S.APPLICATION, _S.PROCESSING)
    ),
    DocumentTypeInfo("pay_stub", "income", "Pay stub", (_S.VERIFICATION,)),
    DocumentTypeInfo("w2_wage_statement", "income", "W-2 wage statement", (_S.VERIFICATION,)),
    DocumentTypeInfo("tax_return", "income", "Tax return", (_S.VERIFICATION,)),
    DocumentTypeInfo("bank_statement", "assets", "Bank statement", (_S.VERIFICATION,)),
    DocumentTypeInfo("credit_report", "credit", "Credit report", (_S.CREDIT_LIABILITIES,)),
    DocumentTypeInfo("appraisal_report", "property", "Appraisal report", (_S.APPRAISAL_PROPERTY,)),
    DocumentTypeInfo(
        "title_commitment",
        "property",
        "Title commitment",
        (_S.APPRAISAL_PROPERTY, _S.CLEAR_TO_CLOSE),
    ),
    DocumentTypeInfo(
        "homeowners_insurance",
        "property",
        "Homeowner's insurance declaration",
        (_S.CONDITIONS_MANAGEMENT, _S.CLOSING_PREPARATION),
    ),
    DocumentTypeInfo("loan_estimate", "disclosures", "Loan Estimate", (_S.INITIAL_DISCLOSURES,)),
    DocumentTypeInfo(
        "closing_disclosure", "disclosures", "Closing Disclosure", (_S.CLOSING_PREPARATION,)
    ),
    DocumentTypeInfo(
        "underwriting_condition_letter",
        "underwriting",
        "Underwriting conditions letter",
        (_S.CONDITIONAL_APPROVAL, _S.CONDITIONS_MANAGEMENT),
    ),
    DocumentTypeInfo("promissory_note", "closing", "Promissory note", (_S.CLOSING_FUNDING,)),
    DocumentTypeInfo(
        "security_instrument", "closing", "Deed of trust / mortgage", (_S.CLOSING_FUNDING,)
    ),
    DocumentTypeInfo(
        "mortgage_statement", "servicing", "Periodic mortgage statement", (_S.SERVICING,)
    ),
    DocumentTypeInfo("payoff_statement", "servicing", "Payoff statement", (_S.PAYOFF_CLOSURE,)),
    DocumentTypeInfo("other", "other", "Other / unclassified", ()),
)
DOCUMENT_TYPE_CODES = frozenset(d.code for d in DOCUMENT_TYPES)


@dataclass(frozen=True)
class LoanProgramInfo:
    code: str
    name: str
    authority: str
    description: str


LOAN_PROGRAMS: tuple[LoanProgramInfo, ...] = (
    LoanProgramInfo(
        "conventional",
        "Conventional",
        "Fannie Mae / Freddie Mac (GSE)",
        "Conforming loans delivered to the GSEs; requirements come from the applicable guides.",
    ),
    LoanProgramInfo("fha", "FHA", "FHA (HUD)", "FHA-insured loans."),
    LoanProgramInfo("va", "VA", "U.S. Department of Veterans Affairs", "VA-guaranteed loans."),
    LoanProgramInfo(
        "usda", "USDA", "USDA Rural Development", "USDA Rural Development guaranteed loans."
    ),
    LoanProgramInfo("jumbo", "Jumbo", "Lender / investor", "Loans above conforming limits."),
    LoanProgramInfo("non_qm", "Non-QM", "Lender / investor", "Non-qualified-mortgage products."),
)
PROGRAM_CODES = frozenset(p.code for p in LOAN_PROGRAMS)

PARTICIPANT_ROLES = frozenset(
    {"borrower", "co_borrower", "guarantor", "seller", "loan_officer", "processor", "underwriter"}
)

# Fact types recorded in temporal_facts. `True` = sensitive (needs authorization and evidence).
FACT_TYPES: dict[str, bool] = {
    "employment.employer": False,
    "employment.status": False,
    "income.monthly_gross": False,
    "property.occupancy": False,
    "loan.amount": False,
    "loan.interest_rate": False,
    "borrower.marital_status": True,
}
ENTITY_TYPES = frozenset({"borrower", "property", "organization"})
IDENTIFIER_SCHEMES = frozenset({"external_customer_id", "tax_id", "driver_license", "parcel_id"})
