"""Decision 5, Structural Completeness of one assembled instance.

Evaluated only after assembly, on the instance itself: never the package it came
from, never another instance of the same type, never what the claim "should"
contain (that is requirement logic, which lives downstream). Four states:
COMPLETE and INCOMPLETE need affirmative evidence; PARTIAL_EXCERPT means part of
a larger document with unknown missing scope; INDETERMINATE is a legitimate
outcome, not a failure. An incomplete instance keeps its identity.
"""

from __future__ import annotations

import re

from intakeflow.classification.evidence import PageEvidence
from intakeflow.classification.models import (
    CompletenessResult,
    CompletenessState,
    EvidenceRef,
    EvidenceTier,
    Grade,
    GradeLevel,
    Maturity,
    SequenceFindingCode,
    SequenceResult,
)
from intakeflow.classification.profiles import KnowledgeProfile
from intakeflow.classification.sequence import cap

S = CompletenessState
_GENERIC_EXCERPT = re.compile(
    r"\b(excerpt|partial\s+copy|pages?\s+\d+\s*(?:-|to)\s*\d+\s+only)\b", re.IGNORECASE
)


def evaluate_completeness(
    evs: list[PageEvidence],
    profile: KnowledgeProfile | None,
    sequence: SequenceResult,
    *,
    has_opening: bool,
) -> tuple[CompletenessResult, Grade]:
    content = [ev for ev in evs if ev.is_content]
    maturity = profile.maturity("completeness") if profile else Maturity.NONE
    refs: list[EvidenceRef] = []

    missing_pages: tuple[int, ...] = ()
    for f in sequence.findings:
        if f.code is SequenceFindingCode.MISSING:
            missing_pages = f.internal_pages

    terminal_hit = False
    for ev in content:
        if ev.generic_terminal:
            terminal_hit = True
            refs.append(ev.ref("terminal_marker", EvidenceTier.STRUCTURAL, ev.generic_terminal))
        if profile:
            for rule in profile.completeness.terminal:
                m = ev.search_rule(rule)
                if m:
                    terminal_hit = True
                    refs.append(ev.ref(f"terminal:{rule.id}", EvidenceTier.STRUCTURAL, m))

    sections_missing: list[str] = []
    if profile and profile.completeness.mandatory_sections:
        for rule in profile.completeness.mandatory_sections:
            hit = next((m for ev in content if (m := ev.search_rule(rule))), None)
            if hit is None:
                sections_missing.append(rule.id)

    excerpt = False
    for ev in content:
        rules = profile.completeness.excerpt_markers if profile else ()
        if ev.search(_GENERIC_EXCERPT, "any") or any(ev.search_rule(r) for r in rules):
            excerpt = True
    starts_mid = bool(content and content[0].continued_from_previous)
    dangling = bool(content and content[-1].continues_on_next)
    pagination_satisfied = (
        sequence.declared_total is not None
        and not missing_pages
        and any(ev.pagination for ev in content)
    )

    def out(state: S, level: GradeLevel, *reasons: str) -> tuple[CompletenessResult, Grade]:
        result = CompletenessResult(
            state=state,
            reasons=reasons,
            missing_internal_pages=missing_pages if state is S.INCOMPLETE else (),
            missing_sections=tuple(sections_missing)
            if state in (S.INCOMPLETE, S.PARTIAL_EXCERPT)
            else (),
        )
        final = GradeLevel.INDETERMINATE if state is S.INDETERMINATE else cap(level, maturity)
        reasons_out = (
            *reasons,
            *(
                ()
                if maturity is Maturity.FULL
                else (f"profile_completeness_guidance_{maturity.value}",)
            ),
        )
        return result, Grade(
            level=final, reasons=reasons_out, evidence_refs=tuple(refs), profile_maturity=maturity
        )

    if not content:
        return out(S.INDETERMINATE, GradeLevel.INDETERMINATE, "no_content_pages")
    if missing_pages:
        return out(S.INCOMPLETE, GradeLevel.HIGH, "pagination_gap")
    if dangling:
        return out(S.INCOMPLETE, GradeLevel.MEDIUM, "reference_to_absent_content")
    if sections_missing and has_opening and (terminal_hit or pagination_satisfied):
        return out(S.INCOMPLETE, GradeLevel.MEDIUM, "unreached_mandatory_section")
    if excerpt:
        return out(S.PARTIAL_EXCERPT, GradeLevel.MEDIUM, "excerpt_marker")
    if starts_mid and sequence.declared_total is None:
        return out(S.PARTIAL_EXCERPT, GradeLevel.MEDIUM, "begins_mid_document_scope_unknown")
    if sections_missing and not has_opening:
        return out(S.PARTIAL_EXCERPT, GradeLevel.MEDIUM, "opening_absent_sections_missing")
    if sections_missing:
        return out(S.INCOMPLETE, GradeLevel.MEDIUM, "unreached_mandatory_section")

    affirmative = []
    if pagination_satisfied:
        affirmative.append("pagination_count_satisfied")
    if terminal_hit:
        affirmative.append("terminal_indicator_reached")
    if profile and profile.completeness.mandatory_sections:
        affirmative.append("all_mandatory_sections_present")
    if affirmative:
        level = (
            GradeLevel.HIGH if pagination_satisfied or len(affirmative) >= 2 else GradeLevel.MEDIUM
        )
        return out(S.COMPLETE, level, *affirmative)
    return out(S.INDETERMINATE, GradeLevel.INDETERMINATE, "no_affirmative_completeness_evidence")
