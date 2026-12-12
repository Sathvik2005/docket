"""Extraction schema specification (docs/design/03 `schema_versions.definition`).

A spec is plain data. `SchemaSpec` validates its own internal consistency
(unknown field references, bad regexes, type-incompatible rules), so an
invalid configuration is rejected before it can be activated.
"""

import re
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NAME = r"^[a-z][a-z0-9_]{0,63}$"


class FieldType(StrEnum):
    STRING = "string"
    REFERENCE = "reference"  # identifiers like claim/policy numbers: trimmed, upper-cased
    NAME = "name"  # person/organisation names: whitespace-collapsed
    DATE = "date"
    MONEY = "money"  # Decimal with 2 places
    CURRENCY = "currency"  # ISO 4217 code
    INTEGER = "integer"
    ENUM = "enum"


ORDERABLE = {FieldType.DATE, FieldType.MONEY, FieldType.INTEGER}


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(pattern=NAME)]
    label: str = Field(min_length=1, max_length=100)
    type: FieldType
    required: bool = False
    # Critical fields always need human confirmation when anything about them is uncertain.
    critical: bool = False
    pattern: str | None = Field(default=None, max_length=200)
    allowed_values: list[str] | None = None
    min_value: Decimal | None = None
    max_value: Decimal | None = None
    min_length: int | None = Field(default=None, ge=0)
    max_length: int | None = Field(default=None, ge=1, le=10_000)
    # Field-level override of the review policy's confidence threshold.
    review_threshold: float | None = Field(default=None, ge=0, le=1)
    # Extraction hints for label-based extractors (local adapter): alternative labels.
    labels: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list)

    @field_validator("pattern")
    @classmethod
    def _regex_compiles(cls, v: str | None) -> str | None:
        if v is not None:
            try:
                re.compile(v)
            except re.error as exc:
                raise ValueError(f"invalid regex: {exc}") from exc
        return v

    @model_validator(mode="after")
    def _type_rules(self) -> "FieldSpec":
        if self.type == FieldType.ENUM and not self.allowed_values:
            raise ValueError(f"{self.name}: enum fields need allowed_values")
        if self.allowed_values is not None and self.type not in (
            FieldType.ENUM,
            FieldType.CURRENCY,
        ):
            raise ValueError(f"{self.name}: allowed_values only applies to enum or currency fields")
        if (self.min_value is not None or self.max_value is not None) and self.type not in (
            FieldType.MONEY,
            FieldType.INTEGER,
        ):
            raise ValueError(f"{self.name}: min/max_value only applies to money or integer fields")
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise ValueError(f"{self.name}: min_value > max_value")
        if (
            self.min_length is not None
            and self.max_length is not None
            and self.min_length > self.max_length
        ):
            raise ValueError(f"{self.name}: min_length > max_length")
        return self


CompareOp = Literal["lt", "le", "eq", "ne", "ge", "gt"]


class CompareRule(BaseModel):
    """left <op> right, where right is another field. Skipped when either side is absent."""

    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, Field(pattern=NAME)]
    kind: Literal["compare"]
    left: str
    op: CompareOp
    right: str
    message: str = Field(min_length=1, max_length=300)


class RequiredIfRule(BaseModel):
    """`field` must be present when `when_field` equals one of `when_values`."""

    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, Field(pattern=NAME)]
    kind: Literal["required_if"]
    field: str
    when_field: str
    when_values: list[str] = Field(min_length=1)
    message: str = Field(min_length=1, max_length=300)


CrossFieldRule = Annotated[CompareRule | RequiredIfRule, Field(discriminator="kind")]


class MaxAmountRule(BaseModel):
    """Money field must not exceed a configured limit (optionally per currency)."""

    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, Field(pattern=NAME)]
    kind: Literal["max_amount"]
    field: str
    limits: dict[str, Decimal] = Field(min_length=1, description="currency code or '*' -> limit")
    currency_field: str | None = None
    message: str = Field(min_length=1, max_length=300)


class DateWindowRule(BaseModel):
    """Date field must fall within [received - max_age_days, received + max_future_days]."""

    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, Field(pattern=NAME)]
    kind: Literal["date_window"]
    field: str
    max_age_days: int = Field(ge=0, le=36_500)
    max_future_days: int = Field(default=0, ge=0, le=3650)
    message: str = Field(min_length=1, max_length=300)


BusinessRule = Annotated[MaxAmountRule | DateWindowRule, Field(discriminator="kind")]


class ReviewPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Confidence below this sends a field to review (unless the field overrides it).
    default_threshold: float = Field(default=0.85, ge=0, le=1)
    # When true, a human must approve even when every field is valid and confident.
    require_human_approval: bool = True
    # Reasons required for corrections of these fields (in addition to rejections/overrides).
    reason_required_fields: list[str] = Field(default_factory=list)


class SchemaSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_type: Annotated[str, Field(pattern=NAME)]
    description: str = Field(default="", max_length=500)
    fields: list[FieldSpec] = Field(min_length=1, max_length=100)
    cross_field_rules: list[CrossFieldRule] = Field(default_factory=list, max_length=100)
    business_rules: list[BusinessRule] = Field(default_factory=list, max_length=100)
    review_policy: ReviewPolicy = Field(default_factory=ReviewPolicy)

    def field(self, name: str) -> FieldSpec:
        return next(f for f in self.fields if f.name == name)

    @model_validator(mode="after")
    def _consistent(self) -> "SchemaSpec":
        names = [f.name for f in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("duplicate field names")
        types = {f.name: f.type for f in self.fields}
        rule_ids = [r.id for r in [*self.cross_field_rules, *self.business_rules]]
        if len(rule_ids) != len(set(rule_ids)):
            raise ValueError("duplicate rule ids")

        def known(rule_id: str, *refs: str | None) -> None:
            for ref in refs:
                if ref is not None and ref not in types:
                    raise ValueError(f"rule {rule_id}: unknown field {ref!r}")

        for r in self.cross_field_rules:
            if isinstance(r, CompareRule):
                known(r.id, r.left, r.right)
                if types[r.left] != types[r.right]:
                    raise ValueError(
                        f"rule {r.id}: cannot compare {types[r.left]} with {types[r.right]}"
                    )
                if r.op not in ("eq", "ne") and types[r.left] not in ORDERABLE:
                    raise ValueError(f"rule {r.id}: {types[r.left]} fields are not orderable")
            else:
                known(r.id, r.field, r.when_field)
        for b in self.business_rules:
            if isinstance(b, MaxAmountRule):
                known(b.id, b.field, b.currency_field)
                if types[b.field] != FieldType.MONEY:
                    raise ValueError(f"rule {b.id}: {b.field} is not a money field")
                if b.currency_field and types[b.currency_field] != FieldType.CURRENCY:
                    raise ValueError(f"rule {b.id}: {b.currency_field} is not a currency field")
            else:
                known(b.id, b.field)
                if types[b.field] != FieldType.DATE:
                    raise ValueError(f"rule {b.id}: {b.field} is not a date field")
        for f in self.review_policy.reason_required_fields:
            if f not in types:
                raise ValueError(f"review_policy: unknown field {f!r}")
        return self
