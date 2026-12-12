"""Provider-neutral voter interfaces for escalation tiers 2 (text) and 3 (vision).

A voter is one vote against the evidence, never an override:

* it is only asked about contested items (identity ties / unresolved look-alikes,
  AMBIGUOUS transitions);
* an identity vote is accepted only for a type that already has strong evidence
  on the page; a boundary vote only for a direction some signal supports;
* an accepted vote is capped at MEDIUM and recorded as decided by that tier;
* anything else (abstain, disagreement, error, cap reached) leaves the item
  contested, so the policy layer holds it.

Page text handed to a voter is untrusted data and must be treated as such by the
implementation. Voters are disabled by default (``Policy.voters_enabled``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from intakeflow.classification.models import BoundaryDecision, BoundarySignal, EvidenceRef


@dataclass(frozen=True)
class Vote:
    choice: str | None  # a document type / boundary decision value, or None to abstain
    provider_reported: float | None = None  # stored beside the grade, never replaces it
    rationale: str = ""


@dataclass(frozen=True)
class IdentityVoteRequest:
    page: int
    untrusted_text: str
    candidates: tuple[str, ...]
    evidence: tuple[EvidenceRef, ...]
    image_hash: str | None = None


@dataclass(frozen=True)
class BoundaryVoteRequest:
    from_page: int
    to_page: int
    untrusted_previous_text: str
    untrusted_next_text: str
    signals: tuple[BoundarySignal, ...]
    readings: tuple[BoundaryDecision, ...] = (BoundaryDecision.CONTINUE, BoundaryDecision.START_NEW)


class IdentityVoter(Protocol):
    name: str
    tier: int  # 2 = text model, 3 = vision / multimodal

    def vote(self, request: IdentityVoteRequest) -> Vote: ...


class BoundaryVoter(Protocol):
    name: str
    tier: int

    def vote(self, request: BoundaryVoteRequest) -> Vote: ...


class VoterBudget:
    """Hard per-run call caps per tier; reaching a cap means hold, never guess."""

    def __init__(self, items: int, tier2_share: float, tier3_share: float) -> None:
        self.caps = {2: int(items * tier2_share), 3: int(items * tier3_share)}
        self.calls: dict[str, int] = {}
        self.tiers: dict[str, int] = {}
        self.cap_hit: dict[str, bool] = {}

    def cap_for(self, tier: int) -> int:
        return self.caps.get(tier, 0)

    def try_spend(self, name: str, tier: int) -> bool:
        self.tiers[name] = tier
        used = sum(n for v, n in self.calls.items() if self.tiers.get(v) == tier)
        if used >= self.cap_for(tier):
            self.cap_hit[name] = True
            return False
        self.calls[name] = self.calls.get(name, 0) + 1
        return True
