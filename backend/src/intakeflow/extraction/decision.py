"""Review decision: which fields (and which instances) need a human.

Pure function of the classification outcome, the extraction and the
validation result. Triggers (doc 01, Review): missing required field,
validation failure, confidence below threshold, cross-field contradiction,
provider-reported uncertainty, and policy requiring approval. A classification
hold always needs review; there is no auto-release.
"""

from dataclasses import dataclass, field
from typing import Any

from intakeflow.classification.models import InstanceResult, Routing
from intakeflow.extraction.extractor import Extraction
from intakeflow.schemas.spec import SchemaSpec
from intakeflow.validation.engine import ValidationResult


@dataclass
class FieldOutcome:
    name: str
    raw_value: str | None
    normalized_value: Any
    confidence: float | None
    page: int | None
    bbox: tuple[float, float, float, float] | None
    source_text: str | None
    method: str
    validation_status: str  # valid | invalid | missing | not_checked
    validation_messages: list[dict[str, Any]]
    review_required: bool
    review_reasons: list[str]


@dataclass
class InstanceOutcome:
    instance: InstanceResult
    schema_version_id: Any | None
    fields: list[FieldOutcome] = field(default_factory=list)
    record_findings: list[dict[str, Any]] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)

    @property
    def review_required(self) -> bool:
        return bool(self.review_reasons)


def _status(s: str) -> str:
    return "missing" if s in ("missing",) else "not_checked" if s == "not_provided" else s


def decide(
    instance: InstanceResult,
    schema_version_id: Any | None,
    schema: SchemaSpec | None,
    extraction: Extraction | None,
    validation: ValidationResult | None,
) -> InstanceOutcome:
    out = InstanceOutcome(instance, schema_version_id)
    if instance.routing == Routing.HOLD:
        out.review_reasons.append("classification_hold")
        out.review_reasons += [f"hold:{r}" for r in instance.hold_reasons]
    if schema is None or extraction is None or validation is None:
        out.review_reasons.append(
            "unknown_document_type" if instance.document_type == "UNKNOWN" else "no_active_schema"
        )
        return out

    threshold = schema.review_policy.default_threshold
    for spec in schema.fields:
        ev = extraction.values[spec.name]
        vr = validation.fields[spec.name]
        reasons: list[str] = []
        status = _status(vr.status)
        if status == "missing":
            reasons.append("missing_required")
        elif status == "invalid":
            reasons.append("validation_failed")
        if ev.confidence is not None:
            limit = spec.review_threshold if spec.review_threshold is not None else threshold
            if ev.confidence < limit:
                reasons.append("low_confidence")
        reasons += [f"uncertain:{u}" for u in ev.uncertainty]
        if any(f.code == "ambiguous_date" for f in vr.findings):
            reasons.append("ambiguous_value")
        for f in validation.record_findings:
            if spec.name in f.fields:
                reasons.append(
                    "cross_field_contradiction" if f.layer == "cross_field" else "business_rule"
                )
        reasons = list(dict.fromkeys(reasons))
        out.fields.append(
            FieldOutcome(
                name=spec.name,
                raw_value=ev.raw_value,
                normalized_value=vr.normalized_value,
                confidence=ev.confidence,
                page=ev.page,
                bbox=ev.bbox,
                source_text=ev.source_text,
                method=ev.method,
                validation_status=status,
                validation_messages=[f.as_dict() for f in vr.findings],
                review_required=bool(reasons),
                review_reasons=reasons,
            )
        )
    out.record_findings = [f.as_dict() for f in validation.record_findings]
    flagged = [f.name for f in out.fields if f.review_required]
    if flagged:
        out.review_reasons.append("fields_need_review")
    if any(f["layer"] == "cross_field" for f in out.record_findings):
        out.review_reasons.append("cross_field_contradiction")
    if any(f["layer"] == "business" for f in out.record_findings):
        out.review_reasons.append("business_rule_failed")
    if schema.review_policy.require_human_approval:
        out.review_reasons.append("policy_requires_approval")
    return out
