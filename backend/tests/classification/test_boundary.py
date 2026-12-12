import pytest

from intakeflow.classification import ProfileSet, classify_package
from intakeflow.classification.boundary import decide
from intakeflow.classification.models import (
    BoundaryDecision,
    BoundarySignal,
    GradeLevel,
    Maturity,
    SignalDirection,
    SignalStrength,
)

from .texts import invoice, j, pages_from

S, K = SignalDirection.START, SignalDirection.CONTINUE
D, C = SignalStrength.DECISIVE, SignalStrength.CORROBORATING


def sig(code: str, d: SignalDirection, s: SignalStrength) -> BoundarySignal:
    return BoundarySignal(code=code, direction=d, strength=s)


@pytest.mark.parametrize(
    "signals, expected",
    [
        ([sig("restart", S, D)], BoundaryDecision.START_NEW),  # path (a)
        ([sig("date", S, C), sig("vendor", S, C)], BoundaryDecision.START_NEW),  # path (b)
        ([sig("date", S, C)], BoundaryDecision.AMBIGUOUS),  # singular, never defaulted
        ([sig("restart", S, D), sig("chain", K, D)], BoundaryDecision.AMBIGUOUS),  # conflict
        ([sig("date", S, C), sig("vendor", S, C), sig("chain", K, D)], BoundaryDecision.AMBIGUOUS),
        (
            [sig("date", S, C), sig("vendor", S, C), sig("incomplete", K, C)],
            BoundaryDecision.AMBIGUOUS,
        ),
        ([sig("date", S, C), sig("chain", K, D)], BoundaryDecision.CONTINUE),
        ([sig("date", S, C), sig("incomplete", K, C)], BoundaryDecision.AMBIGUOUS),
        ([sig("chain", K, D)], BoundaryDecision.CONTINUE),
        ([sig("incomplete", K, C)], BoundaryDecision.CONTINUE),
        ([], BoundaryDecision.CONTINUE),  # do-not-split: no new-instance signal at all
    ],
)
def test_boundary_rule_table(signals: list[BoundarySignal], expected: BoundaryDecision) -> None:
    assert decide(1, 2, signals, Maturity.FULL).decision is expected


def test_ambiguous_keeps_both_readings_and_no_split_is_low() -> None:
    t = decide(1, 2, [sig("date", S, C)], Maturity.FULL)
    assert t.competing_readings == ("continue_current_instance", "start_new_instance")
    assert decide(1, 2, [], Maturity.FULL).grade.level is GradeLevel.LOW


def test_limited_profile_guidance_caps_the_boundary_grade() -> None:
    assert decide(1, 2, [sig("restart", S, D)], Maturity.FULL).grade.level is GradeLevel.HIGH
    assert decide(1, 2, [sig("restart", S, D)], Maturity.LIMITED).grade.level is GradeLevel.MEDIUM
    assert decide(1, 2, [sig("restart", S, D)], Maturity.NONE).grade.level is GradeLevel.LOW


def test_heading_change_alone_does_not_split(profiles: ProfileSet) -> None:
    inv = classify_package(
        pages_from(
            invoice("INV-1", 1, 2, total_due=False),
            j(
                "Section 2 - Parts Detail",
                "Continued from previous page",
                "Clip set 4.00",
                "Total Due: 4.00",
                "Page 2 of 2",
            ),
        ),
        profiles,
    )
    assert inv.transitions[0].decision is BoundaryDecision.CONTINUE
    assert [i.pages for i in inv.instances] == [(1, 2)]
    assert "false_split_risk_avoided" in {f.code for f in inv.anomalies}


def test_keyword_terms_are_never_boundary_signals(profiles: ProfileSet) -> None:
    """Supporting identity terms of another type on the next page create no signal."""
    inv = classify_package(
        pages_from(
            invoice("INV-1", 1, 2, total_due=False), j("Labor: 1.0", "Parts: clip", "Page 2 of 2")
        ),
        profiles,
    )
    t = inv.transitions[0]
    assert t.decision is BoundaryDecision.CONTINUE
    assert all(s.code not in ("identity_change", "new_opening_title") for s in t.signals)


def test_same_evidence_line_is_not_counted_twice(profiles: ProfileSet) -> None:
    a = j("PHOTO SHEET", "Photo 1: front", "Taken By: Adjuster A", "Photo Date: 2026-09-15")
    b = j("Photo 2: rear", "Photo Date: 2026-09-18")
    t = classify_package(pages_from(a, b), profiles).transitions[0]
    assert t.decision is BoundaryDecision.AMBIGUOUS
    assert sum(s.direction is S for s in t.signals) == 1
