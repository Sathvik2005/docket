"""Policy layer configuration: per-decision thresholds, voter caps, hold alarm.

Nothing here can release an item that is below threshold. A hold rate above
``hold_rate_alarm`` raises an operational alarm to fix the cause; it never
auto-releases anything.
"""

from __future__ import annotations

import hashlib
import json

from pydantic import BaseModel, ConfigDict, Field

from intakeflow.classification.models import GradeLevel


class Policy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Minimum grade per decision for an instance to auto-proceed. Identity must be
    # HIGH to reach extraction (doc 05). A LOW boundary/instance grade (e.g. a
    # do-not-split continuation with no positive evidence) proceeds with a flag;
    # AMBIGUOUS boundaries and instances always hold via the switches below.
    identity_min: GradeLevel = GradeLevel.HIGH
    boundary_min: GradeLevel = GradeLevel.LOW
    instance_min: GradeLevel = GradeLevel.LOW
    hold_on_ambiguous_boundary: bool = True  # an AMBIGUOUS transition always holds
    hold_on_ambiguous_instance: bool = True
    hold_on_unknown_identity: bool = True

    hold_rate_alarm: float = Field(default=0.15, ge=0, le=1)

    # Escalation tiers are disabled by default (local/demo mode: contested items hold).
    voters_enabled: bool = False
    tier2_max_share: float = Field(default=0.10, ge=0, le=1)  # of pages / transitions
    tier3_max_share: float = Field(default=0.05, ge=0, le=1)

    max_page_chars: int = Field(default=100_000, ge=1_000)
    title_zone_lines: int = Field(default=5, ge=1)
    footer_zone_lines: int = Field(default=3, ge=1)

    def digest(self) -> str:
        blob = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()


DEFAULT_POLICY = Policy()
