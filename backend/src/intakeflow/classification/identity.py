"""Decision 1, Document Identity: rules engine over zone-aware evidence.

Strong, Supporting, Weak and Negative evidence are considered together:

* Strong evidence (form number, title in the title zone, characteristic
  structure) is required for any configured type to be decided.
* Supporting evidence raises a Strong determination; alone it never decides.
* Weak/generic insurance words are recorded and never scored.
* Negative evidence actively lowers a candidate.
* A strong-looking title that appears outside its zone, or on a line that reads
  as a reference ("see attached Invoice"), is recorded as REFERENCED and does
  not count for that type.

Cross-page context is applied later, in the engine, once segments are known.
"""

from __future__ import annotations

from dataclasses import dataclass

from intakeflow.classification.evidence import REFERENCE_CUE, PageEvidence
from intakeflow.classification.models import (
    NO_PROFILE_STATEMENT,
    UNKNOWN_TYPE,
    Candidate,
    EvidenceRef,
    EvidenceTier,
    Grade,
    GradeLevel,
    IdentityDecision,
    IdentitySource,
    IdentityState,
    Maturity,
)
from intakeflow.classification.profiles import KnowledgeProfile, ProfileSet

STRONG_W, SUPPORTING_W, NEGATIVE_W = 3, 1, 3
CLEAR_MARGIN = 3


@dataclass
class ProfileScore:
    profile: KnowledgeProfile
    strong: int
    supporting: int
    negative: int
    title_strong: bool
    refs: list[EvidenceRef]

    @property
    def score(self) -> int:
        return STRONG_W * self.strong + SUPPORTING_W * self.supporting - NEGATIVE_W * self.negative

    def candidate(self) -> Candidate:
        return Candidate(
            document_type=self.profile.type,
            score=self.score,
            strong=self.strong,
            supporting=self.supporting,
            negative=self.negative,
        )


@dataclass
class LocalIdentity:
    """A page's identity from its own evidence only."""

    decision: IdentityDecision
    grade: Grade
    title_strong: bool  # a strong hit for the decided type sits in the title zone
    refs: list[EvidenceRef]

    @property
    def document_type(self) -> str:
        return self.decision.document_type

    @property
    def known(self) -> bool:
        return self.decision.state in (IdentityState.EXACT, IdentityState.KNOWN_UNSUPPORTED)


def score_profile(ev: PageEvidence, prof: KnowledgeProfile) -> ProfileScore:
    refs: list[EvidenceRef] = []
    strong = supporting = negative = 0
    title_strong = False
    for rule in prof.identity.strong:
        m = ev.search_rule(rule)
        if m is None and rule.zone == "title":
            elsewhere = ev.search(rule.regex, "any")
            if elsewhere:
                refs.append(
                    ev.ref(f"{prof.type}:{rule.id}:out_of_zone", EvidenceTier.REFERENCED, elsewhere)
                )
            continue
        if m is None:
            continue
        if m.zone != "title" and REFERENCE_CUE.search(m.line):
            refs.append(ev.ref(f"{prof.type}:{rule.id}:reference", EvidenceTier.REFERENCED, m))
            continue
        strong += 1
        title_strong = title_strong or m.zone == "title"
        refs.append(ev.ref(f"{prof.type}:{rule.id}", EvidenceTier.STRONG, m))
    for rule in prof.identity.supporting:
        m = ev.search_rule(rule)
        if m:
            supporting += 1
            refs.append(ev.ref(f"{prof.type}:{rule.id}", EvidenceTier.SUPPORTING, m))
    for rule in prof.identity.negative:
        m = ev.search_rule(rule)
        if m:
            negative += 1
            refs.append(ev.ref(f"{prof.type}:{rule.id}", EvidenceTier.NEGATIVE, m))
    return ProfileScore(prof, strong, supporting, negative, title_strong, refs)


def inferred_label(ev: PageEvidence) -> str | None:
    """A descriptive label from the title zone, explicitly not a configured type."""
    line = ev.title_line
    if not line:
        return None
    words = [w for w in line.split() if any(c.isalpha() for c in w)][:6]
    return " ".join(words).title() if words else None


def _unknown(
    ev: PageEvidence,
    reason: str,
    scores: list[ProfileScore],
    refs: list[EvidenceRef],
) -> LocalIdentity:
    label = inferred_label(ev) if ev.is_content else None
    # CLOSEST: no type fits, but one candidate has several supporting cues. It is a
    # hint for the reviewer only; the page's type stays UNKNOWN and it is held.
    closest = None
    if reason == "no_strong_evidence" and scores and scores[0].supporting >= 2:
        closest = scores[0].profile.type
    decision = IdentityDecision(
        document_type=UNKNOWN_TYPE,
        state=IdentityState.CLOSEST if closest else IdentityState.UNKNOWN,
        closest_type=closest,
        source=IdentitySource.NONE,
        candidates=tuple(s.candidate() for s in scores),
        inferred_label=label,
        statement=NO_PROFILE_STATEMENT if not scores or reason == "no_strong_evidence" else None,
        reasons=(reason,),
    )
    level = GradeLevel.LOW if ev.is_content else GradeLevel.INDETERMINATE
    grade = Grade(
        level=level, reasons=(reason,), evidence_refs=tuple(refs), profile_maturity=Maturity.NONE
    )
    return LocalIdentity(decision, grade, False, refs)


def decide_local_identity(ev: PageEvidence, profiles: ProfileSet) -> LocalIdentity:
    if not ev.is_content:
        reason = "separator_page" if ev.is_separator else f"ingest_{ev.ingest_state.value}"
        out = _unknown(ev, reason, [], [])
        if ev.is_unreadable:
            out.decision = out.decision.model_copy(
                update={"reasons": (reason, "visual_evidence_recommended")}
            )
        return out

    weak_refs = []
    if ev.weak_terms:
        weak_refs.append(
            EvidenceRef(
                page=ev.page,
                zone="any",
                rule=f"weak_generic_terms:{ev.weak_terms}",
                tier=EvidenceTier.WEAK,
            )
        )
    all_scores = [score_profile(ev, p) for p in profiles]
    referenced = [r for s in all_scores for r in s.refs if r.tier is EvidenceTier.REFERENCED]
    scores = sorted(
        (s for s in all_scores if s.strong or s.supporting),
        key=lambda s: (-s.score, -s.strong, s.profile.type),
    )
    if not scores:
        return _unknown(ev, "no_signal", [], weak_refs + referenced)
    best = scores[0]
    if best.strong == 0:
        return _unknown(ev, "no_strong_evidence", scores, weak_refs + referenced + best.refs)
    if best.score <= 0:
        return _unknown(ev, "negative_evidence", scores, weak_refs + best.refs)

    reasons: list[str] = []
    conflict = False
    rivals = [s for s in scores[1:] if s.strong and best.score - s.score < CLEAR_MARGIN]
    if rivals:
        rival = rivals[0]
        pair = (
            rival.profile.type in best.profile.look_alikes
            or best.profile.type in rival.profile.look_alikes
        )
        if not pair:
            return _unknown(ev, "tie", scores, weak_refs + best.refs + rival.refs)
        winner = _discriminate(ev, best, rival)
        if winner is None:
            return _unknown(ev, "look_alike_unresolved", scores, weak_refs + best.refs + rival.refs)
        best = winner
        reasons.append("look_alike_resolved_by_discriminator")
    else:
        # A configured look-alike's discriminator firing against the winner is
        # negative evidence for the winner, even when the rival scored nothing.
        for other in best.profile.look_alikes:
            rule = best.profile.discriminators.get(other)
            if rule is not None and ev.search_rule(rule):
                conflict = True
                reasons.append(f"look_alike_discriminator_for_{other}_fired")

    refs = weak_refs + referenced + best.refs
    if referenced:
        reasons.append("referenced_title_not_counted")
    if best.negative:
        reasons.append("negative_evidence_present")
    if (
        best.negative == 0
        and not conflict
        and (best.strong >= 2 or best.supporting >= 1)
        and "look_alike_resolved_by_discriminator" not in reasons
    ):
        level = GradeLevel.HIGH
        reasons.insert(0, "strong_evidence_corroborated")
    else:
        level = GradeLevel.MEDIUM
        if best.strong == 1 and best.supporting == 0:
            reasons.insert(0, "single_strong_signal_uncorroborated")
    if not best.profile.enabled:
        reasons.append("type_known_but_not_enabled")
    decision = IdentityDecision(
        document_type=best.profile.type,
        state=IdentityState.EXACT if best.profile.enabled else IdentityState.KNOWN_UNSUPPORTED,
        source=IdentitySource.OWN_EVIDENCE,
        candidates=tuple(s.candidate() for s in scores),
        reasons=tuple(reasons),
    )
    grade = Grade(
        level=level,
        reasons=tuple(reasons),
        evidence_refs=tuple(refs),
        profile_maturity=best.profile.maturity("identity"),
    )
    return LocalIdentity(decision, grade, best.title_strong, refs)


def _discriminate(ev: PageEvidence, a: ProfileScore, b: ProfileScore) -> ProfileScore | None:
    """Return the look-alike that the discriminators separate, else None."""
    a_says_b = (r := a.profile.discriminators.get(b.profile.type)) is not None and ev.search_rule(r)
    b_says_a = (r2 := b.profile.discriminators.get(a.profile.type)) is not None and ev.search_rule(
        r2
    )
    if b_says_a and not a_says_b:
        return a
    if a_says_b and not b_says_a:
        return b
    return None
