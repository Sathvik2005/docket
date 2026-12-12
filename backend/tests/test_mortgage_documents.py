"""Mortgage documents through the real pipeline: classify, extract, validate (synthetic data)."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from intakeflow import synthetic
from intakeflow import synthetic_mortgage as sm
from intakeflow.worker import drain

from .helpers import INTAKE, REVIEWER, login

CASES: list[tuple[str, Callable[[], list[list[str]]], dict[str, str]]] = [
    (
        "urla_1003",
        sm.urla_pages,
        {"borrower_name": "Jordan Sample", "loan_purpose": "purchase", "loan_amount": "320000.00"},
    ),
    (
        "pay_stub",
        sm.pay_stub_pages,
        {
            "pay_period_start": "2026-09-01",
            "gross_pay_current": "2125.00",
            "pay_frequency": "semimonthly",
        },
    ),
    ("w2_wage_statement", sm.w2_pages, {"tax_year": "2025", "wages_box1": "51000.00"}),
    (
        "bank_statement",
        sm.bank_statement_pages,
        {"ending_balance": "9115.20", "statement_period_end": "2026-08-31"},
    ),
    (
        "closing_disclosure",
        sm.closing_disclosure_pages,
        {"loan_amount": "320000.00", "closing_date": "2026-10-30"},
    ),
]


def _process(client: TestClient, pages: list[list[str]]) -> list[dict[str, Any]]:
    r = client.post(
        "/api/v1/documents",
        files={"file": ("doc.pdf", synthetic.text_pdf(pages), "application/pdf")},
        headers=login(client, INTAKE),
    )
    assert r.status_code == 202, r.text
    drain("processing")
    res = client.get(f"/api/v1/documents/{r.json()['id']}/results", headers=login(client, REVIEWER))
    assert res.status_code == 200, res.text
    return list(res.json())


@pytest.mark.parametrize(("doc_type", "pages", "expected"), CASES)
def test_mortgage_document_is_classified_and_fields_extracted(
    client: TestClient,
    seeded: None,
    doc_type: str,
    pages: Callable[[], list[list[str]]],
    expected: dict[str, str],
) -> None:
    results = _process(client, pages())
    assert [r["document_type"] for r in results] == [doc_type]
    result = results[0]
    assert result["schema_version_number"] == 1
    fields = {f["name"]: f for f in result["fields"]}
    for name, value in expected.items():
        assert str(fields[name]["normalized_value"]) == value, name
        assert fields[name]["validation_status"] == "valid", name
        assert fields[name]["page"] == 1 and fields[name]["bbox"], name


def test_pay_stub_cross_field_rule_flags_period_and_amount_conflicts(
    client: TestClient, seeded: None
) -> None:
    bad = sm.pay_stub_pages(start="2026-09-20", end="2026-09-15", current="9,999.00", ytd="100.00")
    result = _process(client, bad)[0]
    assert result["review_required"] is True
    rule_ids = {f.get("rule_id") or f.get("id") for f in result["record_findings"]}
    assert {"period_start_before_end", "current_not_above_ytd"} <= rule_ids, result[
        "record_findings"
    ]


def test_mortgage_package_is_split_into_instances(client: TestClient, seeded: None) -> None:
    pages = (
        sm.urla_pages()
        + sm.pay_stub_pages()
        + sm.pay_stub_pages(start="2026-09-16", end="2026-09-30")
    )
    results = _process(client, pages)
    assert sorted(r["document_type"] for r in results) == ["pay_stub", "pay_stub", "urla_1003"]
