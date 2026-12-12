"""The harder field dataset (M16): determinism and the safety guarantees it measures."""

from datetime import date

from intakeflow.evaluation import fields_hard

TODAY = date(2026, 10, 26)


def test_dataset_is_deterministic_and_covers_every_perturbation() -> None:
    a, b = fields_hard.evaluate(TODAY), fields_hard.evaluate(TODAY)
    assert a["metrics"] == b["metrics"] and a["per_case"] == b["per_case"]
    kinds = [c.kind for c in fields_hard.cases(TODAY)]
    assert {k: kinds.count(k) for k in fields_hard.KINDS} == dict.fromkeys(
        fields_hard.KINDS, fields_hard.PER_KIND
    )
    assert "production accuracy" in a["disclaimer"]


def test_conflicts_and_ambiguous_dates_always_reach_a_reviewer() -> None:
    per_kind = fields_hard.evaluate(TODAY)["per_kind"]
    for kind in ("conflicting_values", "ambiguous_date"):
        assert per_kind[kind]["expectation_met"]["value"] == 1.0, kind
        assert per_kind[kind]["silent_errors"] == 0, kind


def test_clean_and_recoverable_cases_are_read_without_unneeded_review() -> None:
    r = fields_hard.evaluate(TODAY)
    for kind in ("clean", "label_synonym_known", "ocr_noise_benign", "unambiguous_slashed_date"):
        assert r["per_kind"][kind]["expectation_met"]["value"] == 1.0, kind
    assert r["metrics"]["unnecessary_review_rate"]["value"] == 0.0


def test_silent_errors_are_confined_to_the_documented_weaknesses() -> None:
    """Known weaknesses (docs/evaluation/report.md): an unknown label on an optional field
    and a dropped digit that still forms a valid value. Anything else silent is a regression."""
    r = fields_hard.evaluate(TODAY)
    silent = {
        (c["kind"], f["field"])
        for c in r["per_case"]
        for f in c["failures"]
        if f["issue"] == "silent_error"
    }
    allowed_kinds = {"label_synonym_unknown", "ocr_noise_breaking"}
    assert {k for k, _ in silent} <= allowed_kinds, silent
    for kind, f in silent:
        if kind == "label_synonym_unknown":
            assert f == "date_reported", "required fields with unknown labels must be flagged"
