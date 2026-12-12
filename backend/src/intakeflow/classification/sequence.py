"""Decision 4, Page Sequence, and the missing-page grade.

Source page numbers are reported exactly as received and never reordered; the
sequence is annotated, not changed. Each finding is independent. A missing-page
finding needs affirmative evidence (a stated total or a numbering gap); a short
document is never assumed to be missing pages.
"""

from __future__ import annotations

from collections import Counter

from intakeflow.classification.evidence import PageEvidence
from intakeflow.classification.models import (
    Grade,
    GradeLevel,
    Maturity,
    SequenceFinding,
    SequenceFindingCode,
    SequenceResult,
)
from intakeflow.classification.profiles import KnowledgeProfile

F = SequenceFindingCode


def cap(level: GradeLevel, maturity: Maturity) -> GradeLevel:
    if maturity is Maturity.FULL or level in (GradeLevel.LOW, GradeLevel.INDETERMINATE):
        return level
    if maturity is Maturity.LIMITED:
        return GradeLevel.MEDIUM
    return GradeLevel.LOW


def analyze_sequence(
    evs: list[PageEvidence],
    positions: list[int],
    profile: KnowledgeProfile | None,
    foreign_pages: set[int],
) -> tuple[SequenceResult, Grade, Grade]:
    """``positions`` are the pages' indexes in the received package (for contiguity);
    ``foreign_pages`` are pages whose own identity contradicts the instance type."""
    source = tuple(ev.page for ev in evs)
    internal = tuple(ev.pagination.page if ev.pagination else None for ev in evs)
    content = [ev for ev in evs if ev.is_content]
    paginated = [ev for ev in content if ev.pagination]
    totals = Counter(ev.pagination.total for ev in paginated if ev.pagination)
    declared = totals.most_common(1)[0][0] if totals else None
    findings: list[SequenceFinding] = []

    # Unexpected pages: minority pagination totals, blank pages inside, foreign identity.
    for ev in paginated:
        assert ev.pagination is not None
        if declared is not None and ev.pagination.total != declared:
            findings.append(
                SequenceFinding(
                    code=F.UNEXPECTED,
                    source_pages=(ev.page,),
                    internal_pages=(ev.pagination.page,),
                    detail=f"page states a total of {ev.pagination.total}, "
                    f"instance states {declared}",
                )
            )
    for ev in evs:
        if ev.is_blank:
            findings.append(
                SequenceFinding(code=F.UNEXPECTED, source_pages=(ev.page,), detail="blank page")
            )
        elif ev.page in foreign_pages:
            findings.append(
                SequenceFinding(
                    code=F.UNEXPECTED,
                    source_pages=(ev.page,),
                    detail="page identity differs from instance",
                )
            )

    # Duplicates: repeated internal number, or identical page text.
    by_num: dict[int, list[int]] = {}
    for ev in paginated:
        assert ev.pagination is not None
        if declared is None or ev.pagination.total == declared:
            by_num.setdefault(ev.pagination.page, []).append(ev.page)
    dup_reported: set[int] = set()
    for num, pages in sorted(by_num.items()):
        if len(pages) > 1:
            findings.append(
                SequenceFinding(
                    code=F.DUPLICATE,
                    source_pages=tuple(pages),
                    internal_pages=(num,),
                    detail=f"internal page {num} appears {len(pages)} times",
                )
            )
            dup_reported.update(pages)
    by_hash: dict[str, list[int]] = {}
    for ev in content:
        by_hash.setdefault(ev.text_hash, []).append(ev.page)
    for pages in by_hash.values():
        if len(pages) > 1 and not set(pages) <= dup_reported:
            findings.append(
                SequenceFinding(
                    code=F.DUPLICATE, source_pages=tuple(pages), detail="identical page text"
                )
            )

    # Out of order: internal numbering decreases somewhere (duplicates aside).
    nums = [
        (ev.page, ev.pagination.page)
        for ev in paginated
        if ev.pagination and (declared is None or ev.pagination.total == declared)
    ]
    seen_nums: list[tuple[int, int]] = []
    for page, num in nums:
        if seen_nums and num < seen_nums[-1][1]:
            findings.append(
                SequenceFinding(
                    code=F.OUT_OF_ORDER,
                    source_pages=(seen_nums[-1][0], page),
                    internal_pages=(seen_nums[-1][1], num),
                    detail=f"internal page {num} received after page {seen_nums[-1][1]}",
                )
            )
        if not seen_nums or num != seen_nums[-1][1]:
            seen_nums.append((page, num))

    # Missing pages: only with affirmative evidence.
    present = {n for _, n in nums}
    missing: list[int] = []
    if declared is not None:
        missing = [n for n in range(1, declared + 1) if n not in present]
    elif present:
        missing = [n for n in range(min(present), max(present) + 1) if n not in present]
    if missing:
        findings.append(
            SequenceFinding(
                code=F.MISSING,
                internal_pages=tuple(missing),
                detail=f"internal page(s) {', '.join(map(str, missing))} not received"
                + (f" (document states {declared} pages)" if declared else ""),
            )
        )

    # Non-contiguous: the instance's pages are not adjacent in the received package.
    if positions and positions != list(range(positions[0], positions[0] + len(positions))):
        findings.append(
            SequenceFinding(
                code=F.NON_CONTIGUOUS, source_pages=source, detail="pages separated by other pages"
            )
        )

    order_problem = any(f.code in (F.OUT_OF_ORDER, F.DUPLICATE, F.MISSING) for f in findings)
    if not order_problem and (
        len(content) == 1 or (len(paginated) == len(content) and len(content) >= 2)
    ):
        findings.insert(0, SequenceFinding(code=F.IN_ORDER, source_pages=source))

    seq_m = profile.maturity("sequence") if profile else Maturity.NONE
    if len(content) <= 1:
        seq_level, seq_reason = GradeLevel.HIGH, "single_page"
    elif len(paginated) == len(content):
        seq_level, seq_reason = GradeLevel.HIGH, "internal_pagination_on_every_page"
    elif paginated:
        seq_level, seq_reason = GradeLevel.MEDIUM, "internal_pagination_on_some_pages"
    else:
        seq_level, seq_reason = (
            GradeLevel.INDETERMINATE,
            "no_internal_pagination_order_unverifiable",
        )
    if len(content) > 1:
        seq_level = cap(seq_level, seq_m)
    seq_grade = Grade(level=seq_level, reasons=(seq_reason,), profile_maturity=seq_m)

    if declared is not None and len(paginated) == len(content):
        mp_level, mp_reason = GradeLevel.HIGH, "declared_total_and_pagination_on_every_page"
    elif paginated:
        mp_level, mp_reason = GradeLevel.MEDIUM, "partial_internal_pagination"
    else:
        mp_level, mp_reason = GradeLevel.INDETERMINATE, "no_affirmative_page_count_evidence"
    mp_grade = Grade(level=cap(mp_level, seq_m), reasons=(mp_reason,), profile_maturity=seq_m)

    result = SequenceResult(
        source_pages=source,
        internal_pages=internal,
        declared_total=declared,
        findings=tuple(findings),
    )
    return result, seq_grade, mp_grade
