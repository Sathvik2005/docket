"""Document Knowledge Profiles: one versioned YAML file per document type.

A new document type is added by writing a profile, never by changing engine
code. Family is context only (taxonomy, candidate narrowing); it never decides
instance grouping. Profiles are validated when loaded so a broken pattern or a
dangling look-alike reference fails loudly instead of silently misclassifying.
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from intakeflow.classification.models import Maturity, SignalStrength

Zone = Literal["title", "footer", "body", "any"]


class ProfileError(ValueError):
    """A profile file is missing, malformed or inconsistent."""


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _compile(pattern: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern, re.IGNORECASE | re.MULTILINE)
    except re.error as exc:
        raise ValueError(f"invalid regex {pattern!r}: {exc}") from exc


class PatternRule(_Strict):
    id: str
    pattern: str
    zone: Zone = "any"

    @field_validator("pattern")
    @classmethod
    def _valid(cls, v: str) -> str:
        _compile(v)
        return v

    @cached_property
    def regex(self) -> re.Pattern[str]:
        return _compile(self.pattern)


class FieldRule(_Strict):
    """Extracts an attribute value from group 1 of ``pattern``."""

    pattern: str
    zone: Zone = "any"
    identifier: bool = True  # identifiers are masked in every output

    @field_validator("pattern")
    @classmethod
    def _valid(cls, v: str) -> str:
        if _compile(v).groups < 1:
            raise ValueError(f"field pattern {v!r} needs one capture group")
        return v

    @cached_property
    def regex(self) -> re.Pattern[str]:
        return _compile(self.pattern)


class StartSignal(_Strict):
    """A new-instance signal: a pattern on the next page, or a field value change."""

    id: str
    strength: SignalStrength
    pattern: str | None = None
    zone: Zone = "any"
    field: str | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> StartSignal:
        if (self.pattern is None) == (self.field is None):
            raise ValueError(f"start signal {self.id!r} needs exactly one of pattern or field")
        if self.pattern is not None:
            _compile(self.pattern)
        return self

    @cached_property
    def regex(self) -> re.Pattern[str] | None:
        return _compile(self.pattern) if self.pattern is not None else None


class IdentityRules(_Strict):
    strong: tuple[PatternRule, ...] = ()
    supporting: tuple[PatternRule, ...] = ()
    negative: tuple[PatternRule, ...] = ()


class BoundaryRules(_Strict):
    start_signals: tuple[StartSignal, ...] = ()
    continuation: tuple[PatternRule, ...] = ()


class InstanceRules(_Strict):
    differentiators: tuple[str, ...] = ()  # fields whose value separates instances
    corroborating: tuple[str, ...] = ()  # shared fields: corroborate only, never decide


class CompletenessRules(_Strict):
    terminal: tuple[PatternRule, ...] = ()
    mandatory_sections: tuple[PatternRule, ...] = ()
    excerpt_markers: tuple[PatternRule, ...] = ()
    pagination: str | None = None  # regex with groups (page, total)

    @field_validator("pagination")
    @classmethod
    def _valid(cls, v: str | None) -> str | None:
        if v is not None and _compile(v).groups < 2:
            raise ValueError("pagination pattern needs two capture groups (page, total)")
        return v


class Criticality(StrEnum):
    CRITICAL = "critical"
    STANDARD = "standard"
    INFORMATIONAL = "informational"


class KeyField(_Strict):
    name: str
    type: str
    required: bool = False
    cross_check_with: tuple[str, ...] = ()


class KnowledgeProfile(_Strict):
    type: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    version: str
    display_name: str
    family: str | None = None
    criticality: Criticality = Criticality.STANDARD
    enabled: bool = True  # a known but disabled type is reported KNOWN_UNSUPPORTED and held
    definition: str = ""
    issuer: str = ""
    variants: tuple[str, ...] = ()
    typical_page_count: str = ""
    identity: IdentityRules
    look_alikes: tuple[str, ...] = ()
    discriminators: dict[str, PatternRule] = Field(default_factory=dict)
    fields: dict[str, FieldRule] = Field(default_factory=dict)
    boundary: BoundaryRules = BoundaryRules()
    instance: InstanceRules = InstanceRules()
    completeness: CompletenessRules = CompletenessRules()
    version_signals: tuple[PatternRule, ...] = ()
    key_fields: tuple[KeyField, ...] = ()
    version_rule: str = ""  # used downstream only (QC), never by classification
    cross_family_links: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> KnowledgeProfile:
        if not self.identity.strong:
            raise ValueError(f"profile {self.type!r} needs at least one strong identity rule")
        stray = set(self.discriminators) - set(self.look_alikes)
        if stray:
            raise ValueError(f"discriminators for types not in look_alikes: {sorted(stray)}")
        return self

    # Profile maturity per decision: how much guidance the profile gives. When it
    # is limited, the decision's grade is capped and never mirrors identity.
    def maturity(self, decision: str) -> Maturity:
        b, c = self.boundary, self.completeness
        if decision == "identity":
            return Maturity.FULL if self.identity.supporting else Maturity.LIMITED
        if decision == "boundary":
            if any(s.strength is SignalStrength.DECISIVE for s in b.start_signals):
                return Maturity.FULL
            return Maturity.LIMITED if b.start_signals or b.continuation else Maturity.NONE
        if decision == "instance":
            if self.instance.differentiators:
                return Maturity.FULL
            return Maturity.LIMITED
        if decision in ("sequence", "missing_page"):
            return Maturity.FULL if c.pagination else Maturity.LIMITED
        if decision == "completeness":
            affirmative = sum(bool(x) for x in (c.pagination, c.terminal, c.mandatory_sections))
            if affirmative >= 2:
                return Maturity.FULL
            return Maturity.LIMITED if affirmative else Maturity.NONE
        raise ValueError(decision)

    def gaps(self) -> list[str]:
        """Profile sections left empty: reported as gaps, never guessed."""
        out = []
        for name in ("definition", "issuer", "typical_page_count"):
            if not getattr(self, name):
                out.append(name)
        if not self.identity.supporting:
            out.append("identity.supporting")
        if not self.instance.differentiators:
            out.append("instance.differentiators")
        if not self.completeness.terminal and not self.completeness.mandatory_sections:
            out.append("completeness.terminal_or_sections")
        if not self.completeness.pagination:
            out.append("completeness.pagination")
        if not self.key_fields:
            out.append("key_fields")
        return out


class ProfileSet:
    """An immutable, validated set of Knowledge Profiles keyed by type."""

    def __init__(self, profiles: list[KnowledgeProfile]) -> None:
        by_type: dict[str, KnowledgeProfile] = {}
        for p in profiles:
            if p.type in by_type:
                raise ProfileError(f"duplicate profile type {p.type!r}")
            by_type[p.type] = p
        for p in by_type.values():
            missing = [t for t in p.look_alikes if t not in by_type]
            if missing:
                raise ProfileError(f"profile {p.type!r} names unknown look-alikes {missing}")
            for sig in p.boundary.start_signals:
                if sig.field is not None and sig.field not in _known_fields(p):
                    raise ProfileError(f"profile {p.type!r} signal {sig.id!r}: unknown field")
            for f in (*p.instance.differentiators, *p.instance.corroborating):
                if f not in _known_fields(p):
                    raise ProfileError(f"profile {p.type!r}: unknown instance field {f!r}")
        self._by_type = dict(sorted(by_type.items()))

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._by_type.values())

    def __len__(self) -> int:
        return len(self._by_type)

    def __contains__(self, type_: object) -> bool:
        return type_ in self._by_type

    def get(self, type_: str) -> KnowledgeProfile | None:
        return self._by_type.get(type_)

    def __getitem__(self, type_: str) -> KnowledgeProfile:
        return self._by_type[type_]

    @property
    def types(self) -> list[str]:
        return list(self._by_type)

    def versions(self) -> dict[str, str]:
        return {t: p.version for t, p in self._by_type.items()}

    def canonical(self) -> list[dict[str, object]]:
        return [p.model_dump(mode="json") for p in self._by_type.values()]

    def digest(self) -> str:
        blob = json.dumps(self.canonical(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()

    @classmethod
    def from_directory(cls, directory: Path) -> ProfileSet:
        files = sorted(directory.glob("*.yaml"))
        if not files:
            raise ProfileError(f"no profiles found in {directory}")
        return cls([load_profile(f) for f in files])


def _known_fields(p: KnowledgeProfile) -> set[str]:
    from intakeflow.classification.evidence import GENERIC_FIELDS

    return set(p.fields) | set(GENERIC_FIELDS)


def load_profile(path: Path) -> KnowledgeProfile:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ProfileError(f"{path.name}: cannot read profile: {exc}") from exc
    if not isinstance(raw, dict):
        raise ProfileError(f"{path.name}: profile must be a mapping")
    try:
        return KnowledgeProfile.model_validate(raw)
    except ValidationError as exc:
        raise ProfileError(f"{path.name}: {exc}") from exc


DEFAULT_PROFILE_DIR = Path(__file__).resolve().parents[3] / "profiles"


def load_default_profiles() -> ProfileSet:
    return ProfileSet.from_directory(DEFAULT_PROFILE_DIR)
