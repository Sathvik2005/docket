import inspect
import json

import pytest

from intakeflow.classification import (
    ConservationError,
    InputError,
    PageInput,
    Policy,
    ProfileSet,
    classify_package,
    engine,
)
from intakeflow.classification.models import (
    BoundaryDecision,
    CompletenessState,
    GradeLevel,
    IdentitySource,
    InstanceState,
    Routing,
)

from .texts import UNKNOWN_PAGE, invoice, j, pages_from, police

MIXED = pages_from(
    police("RPT-2026-300", 1, 2, end=False),
    police("RPT-2026-300", 2, 2),
    police("RPT-2026-301", 1, 3, end=False),
    police("RPT-2026-301", 3, 3),
    invoice("INV-1"),
    UNKNOWN_PAGE,
)


def test_six_grades_present_for_every_page_and_instance(profiles: ProfileSet) -> None:
    inv = classify_package(MIXED, profiles)
    dims = ("identity", "boundary", "instance", "sequence", "completeness", "missing_page")
    for item in (*inv.pages, *inv.instances):
        for d in dims:
            assert getattr(item.grades, d).level in GradeLevel


def test_no_numeric_confidence_is_emitted_without_a_provider(profiles: ProfileSet) -> None:
    dumped = json.dumps(classify_package(MIXED, profiles).model_dump(mode="json"))
    assert '"provider_reported": null' in dumped
    assert "confidence" not in dumped


def test_source_order_is_never_reordered(profiles: ProfileSet) -> None:
    pages = pages_from(
        police("R-1", 2, 3, end=False), police("R-1", 1, 3, end=False), police("R-1", 3, 3)
    )
    inv = classify_package(pages, profiles)
    assert [p.source_page_number for p in inv.pages] == [1, 2, 3]
    (inst,) = inv.instances
    assert inst.pages == (1, 2, 3) and inst.sequence.internal_pages == (2, 1, 3)
    assert inst.sequence.source_pages == (1, 2, 3)


def test_non_sequential_source_numbers_are_reported_as_received(profiles: ProfileSet) -> None:
    pages = [PageInput(source_page_number=n, text=invoice(f"INV-{n}")) for n in (7, 3, 9)]
    inv = classify_package(pages, profiles)
    assert [p.source_page_number for p in inv.pages] == [7, 3, 9]
    assert [i.pages for i in inv.instances] == [(7,), (3,), (9,)]


def test_duplicate_source_numbers_are_rejected(profiles: ProfileSet) -> None:
    with pytest.raises(InputError):
        classify_package(
            [PageInput(source_page_number=1), PageInput(source_page_number=1)], profiles
        )


def test_page_conservation_violation_fails_the_attempt(
    profiles: ProfileSet, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = engine._build_instances

    def lossy(*args, **kwargs):  # type: ignore[no-untyped-def]
        instances, page_instance = real(*args, **kwargs)
        return instances[:-1], page_instance

    monkeypatch.setattr(engine, "_build_instances", lossy)
    with pytest.raises(ConservationError):
        classify_package(MIXED, profiles)


def test_conservation_counts_every_page(profiles: ProfileSet) -> None:
    pages = [
        *pages_from(invoice("INV-1"), "", j("DOCUMENT SEPARATOR SHEET")),
        PageInput(source_page_number=4),
    ]
    inv = classify_package(pages, profiles)
    assert inv.conservation.ok and inv.conservation.input_pages == 4
    assert inv.conservation.assigned_pages + inv.conservation.unassigned_pages == 4


def test_deterministic_output(profiles: ProfileSet) -> None:
    a = classify_package(MIXED, profiles).model_dump(mode="json")
    b = classify_package(MIXED, profiles).model_dump(mode="json")
    assert a == b


def test_completeness_is_per_instance_and_independent_of_the_package(profiles: ProfileSet) -> None:
    full = classify_package(MIXED, profiles)
    states = {i.pages: i.completeness.state for i in full.instances}
    assert states[(1, 2)] is CompletenessState.COMPLETE
    assert states[(3, 4)] is CompletenessState.INCOMPLETE
    alone = classify_package(MIXED[2:4], profiles)
    (inst,) = alone.instances
    assert inst.completeness == next(i for i in full.instances if i.pages == (3, 4)).completeness


def test_incomplete_instance_keeps_its_identity(profiles: ProfileSet) -> None:
    inv = classify_package(MIXED[2:4], profiles)
    (inst,) = inv.instances
    assert inst.document_type == "police_report" and inst.completeness.missing_internal_pages == (
        2,
    )


def test_engine_takes_no_requirement_input() -> None:
    params = set(inspect.signature(classify_package).parameters)
    assert params == {"pages", "profiles", "policy", "identity_voters", "boundary_voters"}


def test_hold_isolation_only_the_doubtful_instance_holds(profiles: ProfileSet) -> None:
    inv = classify_package(MIXED, profiles)
    held = [i for i in inv.instances if i.routing is Routing.HOLD]
    assert [h.pages for h in held] == [(6,)]
    assert held[0].hold_reasons == ("identity_unknown",)
    assert all(i.routing is not Routing.HOLD for i in inv.instances if i.pages != (6,))


def test_hold_rate_alarm_never_releases(profiles: ProfileSet) -> None:
    pages = pages_from(
        UNKNOWN_PAGE,
        invoice("INV-1"),
        j("DOCUMENT SEPARATOR SHEET"),
        UNKNOWN_PAGE.replace("101", "202"),
    )
    inv = classify_package(pages, profiles, Policy(hold_rate_alarm=0.15))
    assert inv.hold_rate_alarm
    assert len(inv.holds) == 2 and all(
        i.routing is Routing.HOLD for i in inv.instances if i.document_type == "UNKNOWN"
    )
    assert any("never auto-released" in s for s in inv.statements)


def test_continuation_page_inherits_identity_from_context(profiles: ProfileSet) -> None:
    inv = classify_package(
        pages_from(
            invoice("INV-1", 1, 2, total_due=False),
            j("Line items continued", "Clip set 4.00", "Page 2 of 2"),
        ),
        profiles,
    )
    page2 = inv.pages[1]
    assert page2.identity.document_type == "repair_invoice"
    assert page2.identity.source is IdentitySource.CROSS_PAGE
    assert page2.grades.identity.level is GradeLevel.HIGH  # decisive pagination chain


def test_unknown_instance_carries_the_no_profile_statement(profiles: ProfileSet) -> None:
    inv = classify_package(pages_from(UNKNOWN_PAGE), profiles)
    (inst,) = inv.instances
    assert inst.statement == "No configured Knowledge Profile — inferred classification."
    assert inst.inferred_label == "Statement Of Medical Services"


def test_no_raw_identifiers_in_the_inventory(profiles: ProfileSet) -> None:
    dumped = json.dumps(classify_package(MIXED, profiles).model_dump(mode="json"))
    for raw in ("CLM-2026-004821", "RPT-2026-300", 'INV-1"', "PA-555-0101"):
        assert raw not in dumped


def test_ambiguous_instances_hold_with_both_readings(profiles: ProfileSet) -> None:
    inv = classify_package(
        pages_from(invoice("INV-1", 1, 2, total_due=False), invoice("INV-2", 2, 2)), profiles
    )
    assert inv.transitions[0].decision is BoundaryDecision.AMBIGUOUS
    for inst in inv.instances:
        assert inst.state is InstanceState.AMBIGUOUS and inst.routing is Routing.HOLD
        assert len(inst.competing_readings) == 2
        assert inst.grades.identity.level is GradeLevel.HIGH  # grades stay independent
