"""Deterministic validation in four layers (docs/design Prompt 06).

1. structural: required fields present, value parses into the declared type
2. field: format, allowed values, ranges, lengths
3. cross_field: relationships between fields of this record
4. business: configurable workflow rules (limits, date windows)

Validation never looks at confidence. Confidence is a separate signal that the
review policy combines with these results (a confident value can be invalid).
"""

import operator
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from intakeflow.schemas.spec import (
    CompareRule,
    FieldSpec,
    FieldType,
    MaxAmountRule,
    RequiredIfRule,
    SchemaSpec,
)
from intakeflow.validation.normalize import normalize, typed

Layer = Literal["structural", "field", "cross_field", "business"]
OPS = {
    "lt": operator.lt,
    "le": operator.le,
    "eq": operator.eq,
    "ne": operator.ne,
    "ge": operator.ge,
    "gt": operator.gt,
}


@dataclass(frozen=True)
class Finding:
    layer: Layer
    code: str
    message: str
    fields: tuple[str, ...]
    rule_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "code": self.code,
            "message": self.message,
            "fields": list(self.fields),
            "rule_id": self.rule_id,
        }


@dataclass
class FieldResult:
    name: str
    raw_value: str | None
    normalized_value: Any
    status: Literal["valid", "invalid", "missing", "not_provided"]
    findings: list[Finding] = field(default_factory=list)


@dataclass
class ValidationResult:
    fields: dict[str, FieldResult]
    record_findings: list[Finding]

    @property
    def all_findings(self) -> list[Finding]:
        out = [f for fr in self.fields.values() for f in fr.findings]
        return out + self.record_findings

    @property
    def is_valid(self) -> bool:
        return not self.all_findings


def _field_checks(spec: FieldSpec, raw: str, value: Any) -> list[Finding]:
    out: list[Finding] = []

    def bad(code: str, msg: str) -> None:
        out.append(Finding("field", code, msg, (spec.name,)))

    if spec.pattern and not re.fullmatch(spec.pattern, str(value)):
        bad("pattern_mismatch", f"{spec.label} does not match the expected format")
    if spec.type in (FieldType.STRING, FieldType.NAME, FieldType.REFERENCE):
        if spec.min_length is not None and len(str(value)) < spec.min_length:
            bad("too_short", f"{spec.label} is shorter than {spec.min_length} characters")
        if spec.max_length is not None and len(str(value)) > spec.max_length:
            bad("too_long", f"{spec.label} is longer than {spec.max_length} characters")
    if spec.type == FieldType.CURRENCY and spec.allowed_values and value not in spec.allowed_values:
        bad("not_allowed", f"{spec.label} {value} is not an accepted currency")
    if spec.type in (FieldType.MONEY, FieldType.INTEGER):
        num = Decimal(str(value))
        if spec.min_value is not None and num < spec.min_value:
            bad("below_minimum", f"{spec.label} is below {spec.min_value}")
        if spec.max_value is not None and num > spec.max_value:
            bad("above_maximum", f"{spec.label} is above {spec.max_value}")
    return out


def validate(
    schema: SchemaSpec, raw_values: dict[str, str | None], received_on: date
) -> ValidationResult:
    results: dict[str, FieldResult] = {}
    for spec in schema.fields:
        raw = raw_values.get(spec.name)
        if raw is None or not raw.strip():
            status: Literal["missing", "not_provided"] = (
                "missing" if spec.required else "not_provided"
            )
            findings = (
                [
                    Finding(
                        "structural", "required_missing", f"{spec.label} is required", (spec.name,)
                    )
                ]
                if spec.required
                else []
            )
            results[spec.name] = FieldResult(spec.name, raw, None, status, findings)
            continue
        value, err = normalize(spec, raw)
        if err:
            messages = {
                "ambiguous_date": f"{spec.label} has an ambiguous day/month order",
                "not_allowed": f"{spec.label} is not one of the allowed values",
            }
            f = Finding(
                "structural",
                err,
                messages.get(err, f"{spec.label} is not a valid {spec.type}"),
                (spec.name,),
            )
            results[spec.name] = FieldResult(spec.name, raw, None, "invalid", [f])
            continue
        checks = _field_checks(spec, raw, value)
        results[spec.name] = FieldResult(
            spec.name, raw, value, "invalid" if checks else "valid", checks
        )

    def val(name: str) -> Any:
        r = results[name]
        return typed(schema.field(name), r.normalized_value) if r.status == "valid" else None

    record: list[Finding] = []
    for rule in schema.cross_field_rules:
        if isinstance(rule, CompareRule):
            left, right = val(rule.left), val(rule.right)
            if left is not None and right is not None and not OPS[rule.op](left, right):
                record.append(
                    Finding(
                        "cross_field",
                        "contradiction",
                        rule.message,
                        (rule.left, rule.right),
                        rule.id,
                    )
                )
        elif isinstance(rule, RequiredIfRule):
            trigger = results[rule.when_field].normalized_value
            if trigger is not None and str(trigger) in rule.when_values and val(rule.field) is None:
                record.append(
                    Finding(
                        "cross_field",
                        "conditionally_required",
                        rule.message,
                        (rule.field, rule.when_field),
                        rule.id,
                    )
                )
    for b in schema.business_rules:
        if isinstance(b, MaxAmountRule):
            amount = val(b.field)
            if amount is None:
                continue
            currency = val(b.currency_field) if b.currency_field else None
            limit = b.limits.get(currency or "", b.limits.get("*"))
            if limit is not None and amount > limit:
                fields = (b.field, b.currency_field) if b.currency_field else (b.field,)
                record.append(Finding("business", "limit_exceeded", b.message, fields, b.id))
        else:
            d = val(b.field)
            if d is None:
                continue
            if d < received_on - timedelta(days=b.max_age_days) or d > received_on + timedelta(
                days=b.max_future_days
            ):
                record.append(
                    Finding("business", "outside_date_window", b.message, (b.field,), b.id)
                )
    return ValidationResult(results, record)
