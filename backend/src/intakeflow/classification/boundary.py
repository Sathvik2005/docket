"""Decision 2, Document Boundary: one decision per page-to-page transition.

Do-not-split principle: a change of heading, section, layout or content type is
never by itself a boundary. START_NEW needs either one decisive new-instance
signal, or a combination of at least two distinct corroborating signals. Singular,
weak or conflicting evidence gives AMBIGUOUS, which is never defaulted to either
side. Keyword/supporting identity terms are never used as boundary signals.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from intakeflow.classification.evidence import GENERIC_FIELDS, PageEvidence
from intakeflow.classification.identity import LocalIdentity
from intakeflow.classification.models import (
    BoundaryDecision,
    BoundarySignal,
    EvidenceRef,
    EvidenceTier,
    Grade,
    GradeLevel,
    Maturity,
    SignalDirection,
    SignalStrength,
    Transition,
)
from intakeflow.classification.profiles import KnowledgeProfile, ProfileSet

D, C = SignalStrength.DECISIVE, SignalStrength.CORROBORATING
START, CONT = SignalDirection.START, SignalDirection.CONTINUE

_SECTION_HEADING = re.compile(r"^\s*(section|part|schedule|appendix)\b", re.IGNORECASE)
_CORROBORATING_FIELD_CHANGES = (
    "document_date",
    "vendor",
    "service_period",
    "claim_number",
    "policy_number",
)
_DECISIVE_FIELD_CHANGES = ("envelope_id",)


@dataclass
class SegmentContext:
    """Accumulated context of the instance currently being assembled."""

    document_type: str | None = None
    profile: KnowledgeProfile | None = None
    pages: list[PageEvidence] = field(default_factory=list)
    fields: dict[str, str] = field(default_factory=dict)
    version_markers: set[str] = field(default_factory=set)
    terminal_reached: bool = False

    @property
    def last(self) -> PageEvidence | None:
        return self.pages[-1] if self.pages else None

    @property
    def last_pagination(self) -> tuple[int, int] | None:
        for ev in reversed(self.pages):
            if ev.pagination:
                return ev.pagination.page, ev.pagination.total
        return None

    def add(self, ev: PageEvidence, ident: LocalIdentity, profiles: ProfileSet) -> None:
        if self.document_type is None and ident.known:
            self.document_type = ident.document_type
            self.profile = profiles.get(ident.document_type)
        self.pages.append(ev)
        for name, m in ev.fields.items():
            if m.value:
                self.fields.setdefault(name, m.value.casefold())
        self.version_markers |= set(ev.version_markers)
        if ev.generic_terminal or (
            self.profile and any(ev.search_rule(r) for r in self.profile.completeness.terminal)
        ):
            self.terminal_reached = True


def _sig(
    code: str, direction: SignalDirection, strength: SignalStrength, *refs: EvidenceRef
) -> BoundarySignal:
    return BoundarySignal(code=code, direction=direction, strength=strength, evidence_refs=refs)


def collect_signals(
    seg: SegmentContext,
    b: PageEvidence,
    b_ident: LocalIdentity,
    profiles: ProfileSet,
    *,
    separator_between: bool = False,
) -> list[BoundarySignal]:
    a = seg.last
    assert a is not None
    sigs: list[BoundarySignal] = []
    seg_prof = seg.profile
    b_prof = profiles.get(b_ident.document_type) if b_ident.known else None
    involved = [p for p in (seg_prof, b_prof) if p is not None]

    if separator_between:
        sigs.append(_sig("separator_sheet_between", START, D))

    # Pagination
    last = seg.last_pagination
    if b.pagination:
        ref = b.ref("pagination", EvidenceTier.STRUCTURAL)
        if b.pagination.page == 1:
            if last is not None:
                sigs.append(_sig("pagination_restart", START, D, ref))
            else:
                sigs.append(_sig("opening_pagination", START, C, ref))
        elif last is not None and last[1] == b.pagination.total:
            sigs.append(_sig("pagination_chain", CONT, D, ref))
        elif last is not None:
            sigs.append(_sig("pagination_total_changed", START, C, ref))
    if last is not None and b.pagination is None:
        if last[0] < last[1]:
            sigs.append(_sig("pagination_incomplete", CONT, C))
        else:
            sigs.append(_sig("previous_pagination_complete", START, C))

    # Explicit continuation markers
    if b.continued_from_previous:
        sigs.append(
            _sig(
                "continued_from_previous",
                CONT,
                D,
                b.ref("continued", EvidenceTier.STRUCTURAL, b.continued_from_previous),
            )
        )
    if a.continues_on_next:
        sigs.append(
            _sig(
                "continues_on_next",
                CONT,
                D,
                a.ref("continues", EvidenceTier.STRUCTURAL, a.continues_on_next),
            )
        )

    # Terminal markers of the segment
    if seg.terminal_reached:
        sigs.append(_sig("previous_terminal_reached", START, C))
    elif seg_prof is not None and seg_prof.completeness.terminal:
        sigs.append(_sig("terminal_not_reached", CONT, C))

    # Identity / opening title (strong evidence only, never keyword terms)
    if b_ident.known and b_ident.document_type != seg.document_type:
        if b_ident.grade.level is GradeLevel.HIGH and b_ident.title_strong:
            sigs.append(_sig("new_opening_title", START, D, *b_ident.grade.evidence_refs[:2]))
        else:
            sigs.append(_sig("identity_change", START, C, *b_ident.grade.evidence_refs[:2]))
    same_type_or_unknown = not b_ident.known or b_ident.document_type == seg.document_type

    # Differentiators and identifiers
    decisive_fields: set[str] = set(_DECISIVE_FIELD_CHANGES)
    shared_fields: set[str] = set()
    for p in involved:
        decisive_fields |= set(p.instance.differentiators)
        shared_fields |= set(p.instance.corroborating)
    configured: dict[str, SignalStrength] = {}
    for p in involved:
        for s in p.boundary.start_signals:
            if s.field is not None:
                configured[s.field] = s.strength
    # Profile-specific fields first, so a generic extractor reading the same line
    # (e.g. "Photo Date:" also matching document_date) cannot count it twice.
    used_lines: set[str] = set()
    ordered = sorted(b.fields.items(), key=lambda kv: (kv[0] in GENERIC_FIELDS, kv[0]))
    for name, m in ordered:
        prev = seg.fields.get(name)
        if prev is None or not m.value or m.line in used_lines:
            continue
        used_lines.add(m.line)
        ref = b.ref(f"field:{name}", EvidenceTier.STRUCTURAL, m, masked=True)
        if prev != m.value.casefold():
            strength = configured.get(name, D if name in decisive_fields else C)
            if (
                name in decisive_fields
                or name in configured
                or name in _CORROBORATING_FIELD_CHANGES
            ):
                sigs.append(_sig(f"{name}_changed", START, strength, ref))
        elif name in decisive_fields and same_type_or_unknown:
            # Shared differentiator corroborates continuation; never establishes it.
            sigs.append(_sig(f"same_{name}", CONT, C, ref))

    new_markers = set(b.version_markers) - seg.version_markers
    if new_markers and seg.pages:
        sigs.append(_sig("version_marker_change", START, C))

    # Profile-configured pattern signals on the next page
    for p in involved:
        for ss in p.boundary.start_signals:
            if ss.regex is not None:
                pm = b.search(ss.regex, ss.zone)
                if pm:
                    sigs.append(
                        _sig(
                            f"{p.type}:{ss.id}",
                            START,
                            ss.strength,
                            b.ref(ss.id, EvidenceTier.STRUCTURAL, pm),
                        )
                    )
        for r in p.boundary.continuation:
            pm = b.search_rule(r)
            if pm:
                sigs.append(
                    _sig(f"{p.type}:{r.id}", CONT, C, b.ref(r.id, EvidenceTier.STRUCTURAL, pm))
                )

    # Deduplicate by code, keep first.
    seen: set[str] = set()
    out: list[BoundarySignal] = []
    for sg in sigs:
        if sg.code not in seen:
            seen.add(sg.code)
            out.append(sg)
    return out


def _cap(level: GradeLevel, maturity: Maturity) -> GradeLevel:
    if maturity is Maturity.FULL:
        return level
    if maturity is Maturity.LIMITED:
        return GradeLevel.MEDIUM if level is GradeLevel.HIGH else level
    return GradeLevel.LOW if level in (GradeLevel.HIGH, GradeLevel.MEDIUM) else level


def decide(
    from_page: int,
    to_page: int,
    signals: list[BoundarySignal],
    maturity: Maturity,
    *,
    bridged_from: int | None = None,
    forced_ambiguous: tuple[str, ...] = (),
) -> Transition:
    starts_d = [s for s in signals if s.direction is START and s.strength is D]
    starts_c = [s for s in signals if s.direction is START and s.strength is C]
    conts_d = [s for s in signals if s.direction is CONT and s.strength is D]
    conts_c = [s for s in signals if s.direction is CONT and s.strength is C]
    readings: tuple[str, ...] = ()

    if forced_ambiguous:
        decision, level, reasons = (
            BoundaryDecision.AMBIGUOUS,
            GradeLevel.LOW,
            list(forced_ambiguous),
        )
        readings = ("continue_current_instance", "start_new_instance")
    elif starts_d and conts_d:
        decision, level = BoundaryDecision.AMBIGUOUS, GradeLevel.LOW
        reasons = ["conflict_decisive_start_vs_decisive_continuation"]
        readings = ("continue_current_instance", "start_new_instance")
    elif starts_d:
        decision, level, reasons = (
            BoundaryDecision.START_NEW,
            GradeLevel.HIGH,
            ["decisive_start_signal"],
        )
    elif len(starts_c) >= 2 and (conts_d or conts_c):
        decision, level = BoundaryDecision.AMBIGUOUS, GradeLevel.LOW
        reasons = ["conflict_start_combination_vs_continuation"]
        readings = ("continue_current_instance", "start_new_instance")
    elif len(starts_c) >= 2:
        decision, level, reasons = (
            BoundaryDecision.START_NEW,
            GradeLevel.MEDIUM,
            ["corroborating_start_combination"],
        )
    elif len(starts_c) == 1 and conts_d:
        decision, level = BoundaryDecision.CONTINUE, GradeLevel.MEDIUM
        reasons = ["decisive_continuation_outweighs_single_start_signal"]
    elif len(starts_c) == 1:
        decision, level = BoundaryDecision.AMBIGUOUS, GradeLevel.LOW
        reasons = ["single_start_signal_insufficient"]
        readings = ("continue_current_instance", "start_new_instance")
    elif conts_d:
        decision, level, reasons = (
            BoundaryDecision.CONTINUE,
            GradeLevel.HIGH,
            ["decisive_continuation"],
        )
    elif conts_c:
        decision, level, reasons = (
            BoundaryDecision.CONTINUE,
            GradeLevel.MEDIUM,
            ["corroborating_continuation"],
        )
    else:
        decision, level, reasons = (
            BoundaryDecision.CONTINUE,
            GradeLevel.LOW,
            ["do_not_split_no_new_instance_signal"],
        )

    level = _cap(level, maturity) if decision is not BoundaryDecision.AMBIGUOUS else level
    if maturity is not Maturity.FULL and decision is not BoundaryDecision.AMBIGUOUS:
        reasons.append(f"profile_boundary_guidance_{maturity.value}")
    refs = tuple(r for s in signals for r in s.evidence_refs)
    grade = Grade(
        level=level, reasons=tuple(reasons), evidence_refs=refs, profile_maturity=maturity
    )
    return Transition(
        from_page=from_page,
        to_page=to_page,
        decision=decision,
        signals=tuple(signals),
        grade=grade,
        bridged_from=bridged_from,
        competing_readings=readings,
        reasons=tuple(reasons),
    )


def boundary_maturity(
    seg: SegmentContext, b_ident: LocalIdentity, profiles: ProfileSet
) -> Maturity:
    order = {Maturity.NONE: 0, Maturity.LIMITED: 1, Maturity.FULL: 2}
    best = Maturity.NONE
    for p in (seg.profile, profiles.get(b_ident.document_type) if b_ident.known else None):
        if p is not None and order[p.maturity("boundary")] > order[best]:
            best = p.maturity("boundary")
    return best


def has_section_heading(ev: PageEvidence) -> bool:
    return any(_SECTION_HEADING.search(line) for _, line in ev.zone_lines("title"))
