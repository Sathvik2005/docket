from datetime import date

import pytest
from pydantic import ValidationError

from intakeflow.schemas.defaults import DEFAULT_SCHEMAS
from intakeflow.schemas.spec import SchemaSpec
from intakeflow.validation.engine import validate
from intakeflow.validation.normalize import parse_date, parse_money

CLAIM = SchemaSpec.model_validate(DEFAULT_SCHEMAS[0])
RECEIVED = date(2026, 10, 26)
GOOD = {
    "claim_reference": "clm-2026-000123",
    "policy_reference": "POL-AB-654321",
    "claimant_name": "  Jordan   Example ",
    "incident_date": "2026-10-01",
    "date_reported": "15/10/2026",
    "loss_type": "Auto",
    "claim_amount": "$12,500.00",
    "currency": "usd",
}


def run(**overrides: str | None):  # type: ignore[no-untyped-def]
    return validate(CLAIM, {**GOOD, **overrides}, RECEIVED)


def codes(result) -> set[tuple[str, str]]:  # type: ignore[no-untyped-def]
    return {(f.layer, f.code) for f in result.all_findings}


def test_all_default_schemas_are_valid() -> None:
    for raw in DEFAULT_SCHEMAS:
        SchemaSpec.model_validate(raw)


def test_valid_record_normalizes() -> None:
    r = run()
    assert r.is_valid, [f.as_dict() for f in r.all_findings]
    n = {k: v.normalized_value for k, v in r.fields.items()}
    assert n["claim_reference"] == "CLM-2026-000123"
    assert n["claimant_name"] == "Jordan Example"
    assert n["incident_date"] == "2026-10-01"
    assert n["date_reported"] == "2026-10-15"
    assert n["loss_type"] == "auto"
    assert n["claim_amount"] == "12500.00"
    assert n["currency"] == "USD"
    assert r.fields["police_report_number"].status == "not_provided"


# --- layer 1: structural -------------------------------------------------------------------


def test_missing_required_fields() -> None:
    r = run(claim_reference=None, claim_amount="  ")
    assert r.fields["claim_reference"].status == "missing"
    assert ("structural", "required_missing") in codes(r)
    assert sum(f.code == "required_missing" for f in r.all_findings) == 2


@pytest.mark.parametrize(
    ("field", "raw", "code"),
    [
        ("incident_date", "31/02/2026", "invalid_date"),
        ("incident_date", "yesterday", "invalid_date"),
        ("incident_date", "03/04/2026", "ambiguous_date"),
        ("claim_amount", "twelve thousand", "invalid_money"),
        ("claim_amount", "1,2,3.00", "invalid_money"),
        ("currency", "dollars", "invalid_currency"),
        ("loss_type", "flood", "not_allowed"),
    ],
)
def test_incorrect_types(field: str, raw: str, code: str) -> None:
    r = run(**{field: raw})
    assert r.fields[field].status == "invalid"
    assert ("structural", code) in codes(r)


# --- layer 2: field ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "raw", "code"),
    [
        ("claim_reference", "CLM-26-1", "pattern_mismatch"),
        ("policy_reference", "POL-123", "pattern_mismatch"),
        ("claimant_name", "J", "too_short"),
        ("claim_amount", "0.00", "below_minimum"),
        ("claim_amount", "10000000.01", "above_maximum"),
        ("currency", "JPY", "not_allowed"),
    ],
)
def test_field_rules(field: str, raw: str, code: str) -> None:
    assert ("field", code) in codes(run(**{field: raw}))


@pytest.mark.parametrize(("raw", "ok"), [("0.01", True), ("10000000.00", True), ("0.00", False)])
def test_amount_boundaries(raw: str, ok: bool) -> None:
    r = run(claim_amount=raw)
    assert (r.fields["claim_amount"].status == "valid") is ok


# --- layer 3: cross-field ------------------------------------------------------------------


def test_incident_after_report_is_a_contradiction() -> None:
    r = run(incident_date="2026-10-20", date_reported="2026-10-15")
    [f] = r.record_findings
    assert (f.layer, f.code, f.rule_id) == (
        "cross_field",
        "contradiction",
        "incident_before_report",
    )
    assert f.fields == ("incident_date", "date_reported")


def test_same_day_report_is_fine() -> None:
    assert run(incident_date="2026-10-15", date_reported="2026-10-15").is_valid


def test_cross_field_skipped_when_side_missing() -> None:
    assert run(date_reported=None).is_valid


def test_theft_requires_police_report() -> None:
    r = run(loss_type="theft")
    assert ("cross_field", "conditionally_required") in codes(r)
    assert run(loss_type="theft", police_report_number="PR-998877").is_valid


# --- layer 4: business ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "currency", "exceeded"),
    [
        ("250000.00", "USD", False),
        ("250000.01", "USD", True),
        ("200000.01", "GBP", True),
        ("240000.00", "CAD", False),
    ],
)
def test_amount_limit_per_currency(amount: str, currency: str, exceeded: bool) -> None:
    r = run(claim_amount=amount, currency=currency)
    assert (("business", "limit_exceeded") in codes(r)) is exceeded


@pytest.mark.parametrize(
    ("incident", "outside"),
    [("2025-10-26", False), ("2025-10-25", True), ("2026-10-26", False), ("2026-10-27", True)],
)
def test_incident_date_window_boundaries(incident: str, outside: bool) -> None:
    r = run(incident_date=incident, date_reported=None)
    assert (("business", "outside_date_window") in codes(r)) is outside


def test_high_confidence_does_not_bypass_validation() -> None:
    # Validation never reads confidence; it only sees values.
    r = run(claim_amount="-5")
    assert not r.is_valid


# --- schema configuration validation -------------------------------------------------------


def _spec(**changes: object) -> dict:  # type: ignore[type-arg]
    raw = {**DEFAULT_SCHEMAS[0]}
    raw.update(changes)
    return raw


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"fields": DEFAULT_SCHEMAS[0]["fields"] + [DEFAULT_SCHEMAS[0]["fields"][0]]},
            "duplicate field",
        ),
        (
            {
                "cross_field_rules": [
                    {
                        "id": "x",
                        "kind": "compare",
                        "left": "nope",
                        "op": "lt",
                        "right": "incident_date",
                        "message": "m",
                    }
                ]
            },
            "unknown field",
        ),
        (
            {
                "cross_field_rules": [
                    {
                        "id": "x",
                        "kind": "compare",
                        "left": "claimant_name",
                        "op": "lt",
                        "right": "claimant_name",
                        "message": "m",
                    }
                ]
            },
            "not orderable",
        ),
        (
            {
                "cross_field_rules": [
                    {
                        "id": "x",
                        "kind": "compare",
                        "left": "incident_date",
                        "op": "lt",
                        "right": "claim_amount",
                        "message": "m",
                    }
                ]
            },
            "cannot compare",
        ),
        (
            {
                "business_rules": [
                    {
                        "id": "x",
                        "kind": "max_amount",
                        "field": "claimant_name",
                        "limits": {"*": "1"},
                        "message": "m",
                    }
                ]
            },
            "not a money field",
        ),
        (
            {
                "business_rules": [
                    {
                        "id": "x",
                        "kind": "date_window",
                        "field": "claim_amount",
                        "max_age_days": 1,
                        "message": "m",
                    }
                ]
            },
            "not a date field",
        ),
        ({"fields": [{"name": "a", "label": "A", "type": "enum"}]}, "need allowed_values"),
        (
            {"fields": [{"name": "a", "label": "A", "type": "string", "pattern": "("}]},
            "invalid regex",
        ),
        (
            {
                "fields": [
                    {"name": "a", "label": "A", "type": "money", "min_value": "5", "max_value": "1"}
                ]
            },
            "min_value > max_value",
        ),
        ({"review_policy": {"default_threshold": 1.5}}, "less than or equal"),
        ({"surprise": True}, "Extra inputs"),
    ],
)
def test_invalid_schema_configs_rejected(changes: dict, message: str) -> None:  # type: ignore[type-arg]
    raw = _spec(**changes)
    if "fields" in changes and len(changes["fields"]) == 1:  # type: ignore[arg-type]
        raw["cross_field_rules"], raw["business_rules"] = [], []
        raw["review_policy"] = {}
    with pytest.raises(ValidationError, match=message):
        SchemaSpec.model_validate(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-10-01", "2026-10-01"),
        ("1 October 2026", "2026-10-01"),
        ("Oct 1, 2026", "2026-10-01"),
        ("13/10/2026", "2026-10-13"),
        ("10/13/2026", "2026-10-13"),
        ("05/05/2026", "2026-05-05"),
    ],
)
def test_date_parsing(raw: str, expected: str) -> None:
    assert parse_date(raw) == (expected, None)


@pytest.mark.parametrize(
    ("raw", "amount", "currency"),
    [
        ("$1,234.5", "1234.50", "USD"),
        ("EUR 99", "99.00", "EUR"),
        ("1000 GBP", "1000.00", "GBP"),
        ("£12.00", "12.00", "GBP"),
        ("4500", "4500.00", None),
    ],
)
def test_money_parsing(raw: str, amount: str, currency: str | None) -> None:
    assert parse_money(raw) == (amount, currency, None)
