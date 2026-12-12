import uuid
from typing import Any

from fastapi.testclient import TestClient

from intakeflow.mortgage.schemas import MORTGAGE_SCHEMAS
from intakeflow.mortgage.taxonomy import (
    DOCUMENT_TYPE_CODES,
    EVENT_CODES,
    LIFECYCLE_ORDER,
    LOAN_PROGRAMS,
)
from intakeflow.schemas.spec import SchemaSpec

from . import fixtures
from .helpers import ADMIN, GLOBEX, INTAKE, REVIEWER, login

API = "/api/v1/mortgage"


def _case(client: TestClient, number: str, who: str = INTAKE, **extra: Any) -> dict[str, Any]:
    r = client.post(
        f"{API}/cases", headers=login(client, who), json={"case_number": number, **extra}
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_catalogues_are_consistent() -> None:
    assert len(LIFECYCLE_ORDER) == 19
    assert len(LOAN_PROGRAMS) == 6
    assert "loan.funded" in EVENT_CODES and "borrower.deceased" in EVENT_CODES
    assert {s["document_type"] for s in MORTGAGE_SCHEMAS} <= DOCUMENT_TYPE_CODES
    for raw in MORTGAGE_SCHEMAS:
        SchemaSpec.model_validate(raw)


def test_seed_creates_programs_and_mortgage_schemas(client: TestClient, seeded: None) -> None:
    programs = client.get(f"{API}/programs", headers=login(client, REVIEWER)).json()
    assert {p["code"] for p in programs} == {p.code for p in LOAN_PROGRAMS}
    schemas = client.get("/api/v1/schemas", headers=login(client, ADMIN)).json()
    assert {"urla_1003", "pay_stub", "claim_form"} <= {s["document_type"] for s in schemas}


def test_taxonomy(client: TestClient, seeded: None) -> None:
    t = client.get(f"{API}/taxonomy", headers=login(client, REVIEWER)).json()
    assert len(t["lifecycle_stages"]) == 19
    sensitive = {e["code"] for e in t["event_types"] if e["sensitive"]}
    assert "borrower.deceased" in sensitive and "loan.funded" not in sensitive


def test_case_lifecycle_and_audit(client: TestClient, seeded: None) -> None:
    case = _case(client, f"LN-{uuid.uuid4().hex[:8]}", property_state="tx")
    assert case["lifecycle_stage"] == "application" and case["property_state"] == "TX"
    h = login(client, INTAKE)
    stale = client.post(
        f"{API}/cases/{case['id']}/stage",
        headers=h,
        json={"stage": "processing", "expected_version": 99},
    )
    assert stale.status_code == 409
    moved = client.post(
        f"{API}/cases/{case['id']}/stage",
        headers=h,
        json={"stage": "processing", "expected_version": case["version"]},
    ).json()
    assert moved["lifecycle_stage"] == "processing" and moved["version"] == 2
    closed = client.post(
        f"{API}/cases/{case['id']}/stage",
        headers=h,
        json={"stage": "payoff_closure", "expected_version": 2},
    ).json()
    assert closed["status"] == "closed" and closed["closed_at"] is not None
    again = client.post(
        f"{API}/cases/{case['id']}/stage",
        headers=h,
        json={"stage": "servicing", "expected_version": 3},
    )
    assert again.status_code == 409
    events = client.get(
        f"/api/v1/audit-events?entity_id={case['id']}", headers=login(client, ADMIN)
    ).json()["items"]
    assert {"mortgage_case.created", "mortgage_case.stage_changed"} <= {e["action"] for e in events}


def test_duplicate_case_number_conflicts(client: TestClient, seeded: None) -> None:
    number = f"LN-{uuid.uuid4().hex[:8]}"
    _case(client, number)
    r = client.post(f"{API}/cases", headers=login(client, INTAKE), json={"case_number": number})
    assert r.status_code == 409


def test_participants_and_document_links(client: TestClient, seeded: None) -> None:
    h = login(client, INTAKE)
    case = _case(client, f"LN-{uuid.uuid4().hex[:8]}")
    bad = client.post(
        f"{API}/cases/{case['id']}/participants",
        headers=h,
        json={"role": "wizard", "display_name": "X"},
    )
    assert bad.status_code == 422
    r = client.post(
        f"{API}/cases/{case['id']}/participants",
        headers=h,
        json={"role": "borrower", "display_name": "Test Borrower"},
    )
    assert r.status_code == 201 and r.json()["participants"][0]["role"] == "borrower"

    doc = client.post(
        "/api/v1/documents",
        headers={**h, "Idempotency-Key": uuid.uuid4().hex},
        files={"file": ("a.pdf", fixtures.pdf(), "application/pdf")},
    ).json()["id"]
    link = client.post(
        f"{API}/cases/{case['id']}/documents",
        headers=h,
        json={"document_id": doc, "declared_type": "pay_stub"},
    )
    assert link.status_code == 201 and link.json()["documents"][0]["declared_type"] == "pay_stub"
    dup = client.post(f"{API}/cases/{case['id']}/documents", headers=h, json={"document_id": doc})
    assert dup.status_code == 409
    wrong_type = client.post(
        f"{API}/cases/{case['id']}/documents",
        headers=h,
        json={"document_id": doc, "declared_type": "nonsense"},
    )
    assert wrong_type.status_code == 422


def test_products_are_versioned_and_governed(client: TestClient, seeded: None) -> None:
    admin = login(client, ADMIN)
    body = {
        "program_code": "fha",
        "code": f"fha_std_{uuid.uuid4().hex[:6]}",
        "name": "FHA Standard",
        "effective_from": "2026-01-01",
    }
    p1 = client.post(f"{API}/products", headers=admin, json=body).json()
    p2 = client.post(f"{API}/products", headers=admin, json=body).json()
    assert (p1["version"], p2["version"]) == (1, 2) and p1["status"] == "draft"
    ok = client.post(
        f"{API}/products/{p1['id']}/status", headers=admin, json={"status": "approved"}
    )
    assert ok.json()["status"] == "approved"
    back = client.post(
        f"{API}/products/{p1['id']}/status", headers=admin, json={"status": "approved"}
    )
    assert back.status_code == 409
    unknown = client.post(f"{API}/products", headers=admin, json={**body, "program_code": "nope"})
    assert unknown.status_code == 422
    bad_dates = client.post(
        f"{API}/products",
        headers=admin,
        json={**body, "effective_to": "2025-01-01"},
    )
    assert bad_dates.status_code == 422


def test_permissions_and_tenant_isolation(client: TestClient, seeded: None) -> None:
    case = _case(client, f"LN-{uuid.uuid4().hex[:8]}")
    reviewer = login(client, REVIEWER)
    assert client.get(f"{API}/cases/{case['id']}", headers=reviewer).status_code == 200
    denied = client.post(f"{API}/cases", headers=reviewer, json={"case_number": "X-1"})
    assert denied.status_code == 403
    assert (
        client.post(
            f"{API}/products",
            headers=login(client, INTAKE),
            json={"program_code": "fha", "code": "zz", "name": "n", "effective_from": "2026-01-01"},
        ).status_code
        == 403
    )
    other = login(client, GLOBEX, tenant="globex-claims")
    assert client.get(f"{API}/cases/{case['id']}", headers=other).status_code == 404
    listed = client.get(f"{API}/cases", headers=other).json()["items"]
    assert all(c["id"] != case["id"] for c in listed)


def test_case_listing_filters_and_pages(client: TestClient, seeded: None) -> None:
    h = login(client, INTAKE)
    for i in range(3):
        _case(client, f"PG-{uuid.uuid4().hex[:6]}-{i}", lifecycle_stage="servicing")
    page = client.get(f"{API}/cases?stage=servicing&limit=2", headers=h).json()
    assert len(page["items"]) == 2 and page["next_cursor"]
    nxt = client.get(
        f"{API}/cases?stage=servicing&limit=2&cursor={page['next_cursor']}", headers=h
    ).json()
    assert nxt["items"] and not {c["id"] for c in nxt["items"]} & {c["id"] for c in page["items"]}
