"""Input and output contract of the classification engine (design doc 05).

The shapes here are the model-independent contract: the rule engine, and any
provider added later, must produce exactly these structures with the same
meaning. Grades are evidence levels, never calibrated probabilities.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --------------------------------------------------------------------------- input


class IngestState(StrEnum):
    OK = "ok"
    BLANK = "blank"
    CORRUPT = "corrupt"
    ENCRYPTED = "encrypted"
    UNREADABLE = "unreadable"


class WordBox(_Frozen):
    """One word with a normalized bounding box (0..1, origin top-left)."""

    text: str
    x0: float = Field(ge=0, le=1)
    y0: float = Field(ge=0, le=1)
    x1: float = Field(ge=0, le=1)
    y1: float = Field(ge=0, le=1)


class PageInput(_Frozen):
    """One received page. ``text`` is untrusted data, never instructions."""

    source_page_number: int = Field(ge=1)
    text: str = ""
    words: tuple[WordBox, ...] | None = None
    image_hash: str | None = None
    ingest_state: IngestState = IngestState.OK


# --------------------------------------------------------------------------- grades


class GradeLevel(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INDETERMINATE = "INDETERMINATE"


GRADE_ORDER: dict[GradeLevel, int] = {
    GradeLevel.INDETERMINATE: 0,
    GradeLevel.LOW: 1,
    GradeLevel.MEDIUM: 2,
    GradeLevel.HIGH: 3,
}


class Maturity(StrEnum):
    """How much guidance the Knowledge Profile gives for one decision."""

    FULL = "full"
    LIMITED = "limited"
    NONE = "none"


class EvidenceTier(StrEnum):
    STRONG = "strong"
    SUPPORTING = "supporting"
    WEAK = "weak"
    NEGATIVE = "negative"
    REFERENCED = "referenced"  # a title seen as a reference / attachment label
    STRUCTURAL = "structural"  # pagination, markers, identifiers, hashes


class EvidenceRef(_Frozen):
    """Pointer to evidence: page, zone, rule and a masked snippet, never full text."""

    page: int
    zone: str
    rule: str
    tier: EvidenceTier
    match: str = ""
    extractor_version: str = ""


class Grade(_Frozen):
    level: GradeLevel
    reasons: tuple[str, ...] = ()
    evidence_refs: tuple[EvidenceRef, ...] = ()
    profile_maturity: Maturity = Maturity.NONE
    provider_reported: float | None = None


class SixGrades(_Frozen):
    """The six independent grades. Never blended into one score."""

    identity: Grade
    boundary: Grade
    instance: Grade
    sequence: Grade
    completeness: Grade
    missing_page: Grade


# --------------------------------------------------------------------------- decisions


UNKNOWN_TYPE = "UNKNOWN"
NO_PROFILE_STATEMENT = "No configured Knowledge Profile — inferred classification."


class IdentityState(StrEnum):
    EXACT = "EXACT"  # a configured type, decided from evidence
    KNOWN_UNSUPPORTED = "KNOWN_UNSUPPORTED"  # profile exists but is not enabled: visible, held
    CLOSEST = "CLOSEST"  # no type fits; closest_type is a hint only, document_type stays UNKNOWN
    UNKNOWN = "UNKNOWN"  # no configured type is supported by the evidence


class IdentitySource(StrEnum):
    OWN_EVIDENCE = "own_evidence"
    CROSS_PAGE = "cross_page"
    VOTER = "voter"
    NONE = "none"


class Candidate(_Frozen):
    document_type: str
    score: int
    strong: int
    supporting: int
    negative: int


class IdentityDecision(_Frozen):
    document_type: str  # a configured type or UNKNOWN
    state: IdentityState
    source: IdentitySource
    decided_by: str = "tier1:rules"
    candidates: tuple[Candidate, ...] = ()
    closest_type: str | None = None
    inferred_label: str | None = None
    statement: str | None = None
    reasons: tuple[str, ...] = ()


class BoundaryDecision(StrEnum):
    CONTINUE = "CONTINUE"
    START_NEW = "START_NEW"
    AMBIGUOUS = "AMBIGUOUS"


class SignalDirection(StrEnum):
    START = "start"
    CONTINUE = "continue"


class SignalStrength(StrEnum):
    DECISIVE = "decisive"
    CORROBORATING = "corroborating"


class BoundarySignal(_Frozen):
    code: str
    direction: SignalDirection
    strength: SignalStrength
    evidence_refs: tuple[EvidenceRef, ...] = ()


class Transition(_Frozen):
    from_page: int
    to_page: int
    decision: BoundaryDecision
    signals: tuple[BoundarySignal, ...]
    grade: Grade
    decided_by: str = "tier1:rules"
    bridged_from: int | None = None  # last content page when from_page was skipped
    competing_readings: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


class InstanceState(StrEnum):
    ASSIGNED = "ASSIGNED"
    AMBIGUOUS = "AMBIGUOUS"


class SequenceFindingCode(StrEnum):
    IN_ORDER = "in_order"
    MISSING = "missing"
    DUPLICATE = "duplicate"
    OUT_OF_ORDER = "out_of_order"
    UNEXPECTED = "unexpected"
    NON_CONTIGUOUS = "non_contiguous"


class SequenceFinding(_Frozen):
    code: SequenceFindingCode
    source_pages: tuple[int, ...] = ()
    internal_pages: tuple[int, ...] = ()
    detail: str = ""


class SequenceResult(_Frozen):
    source_pages: tuple[int, ...]  # exactly as received, never reordered
    internal_pages: tuple[int | None, ...]
    declared_total: int | None
    findings: tuple[SequenceFinding, ...]


class CompletenessState(StrEnum):
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"
    PARTIAL_EXCERPT = "PARTIAL_EXCERPT"
    INDETERMINATE = "INDETERMINATE"


class CompletenessResult(_Frozen):
    state: CompletenessState
    reasons: tuple[str, ...]
    missing_internal_pages: tuple[int, ...] = ()
    missing_sections: tuple[str, ...] = ()


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class Finding(_Frozen):
    """A discrete, typed anomaly. Never folded into one generic flag."""

    code: str
    severity: Severity
    message: str
    pages: tuple[int, ...] = ()
    instance_ids: tuple[str, ...] = ()
    transition: tuple[int, int] | None = None
    evidence_refs: tuple[EvidenceRef, ...] = ()


class Routing(StrEnum):
    """Derived for consumers' convenience. Never shown as a confidence."""

    PROCEED = "proceed"
    PROCEED_WITH_FLAG = "proceed_with_flag"
    HOLD = "hold"


class RelatedInstance(_Frozen):
    instance_id: str
    relation: str  # exact_copy_of | version_variant_of | shares_differentiator_with


class InstanceResult(_Frozen):
    instance_id: str
    document_type: str
    family: str | None
    criticality: str
    identity_state: IdentityState
    inferred_label: str | None = None
    statement: str | None = None
    state: InstanceState
    competing_readings: tuple[str, ...] = ()
    pages: tuple[int, ...]  # source page numbers, received order
    differentiators: dict[str, str] = Field(default_factory=dict)  # masked values
    version_markers: tuple[str, ...] = ()
    sequence: SequenceResult
    completeness: CompletenessResult
    grades: SixGrades
    related: tuple[RelatedInstance, ...] = ()
    routing: Routing
    hold_reasons: tuple[str, ...] = ()


class PageResult(_Frozen):
    source_page_number: int
    ingest_state: IngestState
    identity: IdentityDecision
    internal_page_number: int | None
    declared_total: int | None
    instance_id: str | None  # None when the page is in the unassigned bucket
    grades: SixGrades
    evidence: tuple[EvidenceRef, ...]
    text_hash: str


class UnassignedPage(_Frozen):
    source_page_number: int
    reason: str


class Hold(_Frozen):
    instance_id: str
    pages: tuple[int, ...]
    reasons: tuple[str, ...]
    competing_readings: tuple[str, ...] = ()


class VoterUsage(_Frozen):
    voter: str
    tier: int
    calls: int
    cap: int
    cap_reached: bool


class Conservation(_Frozen):
    input_pages: int
    assigned_pages: int
    unassigned_pages: int
    ok: bool


class ClassifiedInventory(_Frozen):
    engine_version: str
    config_hash: str
    profile_versions: dict[str, str]
    pages: tuple[PageResult, ...]
    transitions: tuple[Transition, ...]
    instances: tuple[InstanceResult, ...]
    unassigned: tuple[UnassignedPage, ...]
    anomalies: tuple[Finding, ...]
    holds: tuple[Hold, ...]
    hold_rate: float
    hold_rate_alarm: bool
    ambiguous_transition_rate: float
    voter_usage: tuple[VoterUsage, ...]
    conservation: Conservation
    statements: tuple[str, ...] = ()

    def instance_for_page(self, source_page_number: int) -> InstanceResult | None:
        for inst in self.instances:
            if source_page_number in inst.pages:
                return inst
        return None
