import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from intakeflow.core.clock import utcnow
from intakeflow.core.db import get_sessionmaker

from . import fixtures
from .helpers import ADMIN, GLOBEX, INTAKE, REVIEWER, SENIOR, login

API = "/api/v1/mortgage"


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def make_case(client: TestClient, ident: str | None = None) -> tuple[dict[str, Any], str]:
    """A case with one borrower participant (and a resolved entity) and one linked document."""
    h = login(client, INTAKE)
    case = client.post(
        f"{API}/cases", headers=h, json={"case_number": f"E-{uuid.uuid4().hex[:8]}"}
    ).json()
    body: dict[str, Any] = {"role": "borrower", "display_name": "Test Borrower"}
    if ident:
        body |= {"identifier_scheme": "external_customer_id", "identifier_value": ident}
    detail = client.post(f"{API}/cases/{case['id']}/participants", headers=h, json=body).json()
    doc = client.post(
        "/api/v1/documents",
        headers={**h, "Idempotency-Key": uuid.uuid4().hex},
        files={"file": ("a.pdf", fixtures.pdf(), "application/pdf")},
    ).json()["id"]
    assert (
        client.post(
            f"{API}/cases/{case['id']}/documents", headers=h, json={"document_id": doc}
        ).status_code
        == 201
    )
    return detail, doc


def event(client: TestClient, case_id: str, who: str = INTAKE, **kw: Any) -> Any:
    body = {"event_type": "loan.application_received", "valid_time": iso(utcnow()), **kw}
    return client.post(f"{API}/cases/{case_id}/events", headers=login(client, who), json=body)


def test_linking_a_document_records_a_system_event(client: TestClient, seeded: None) -> None:
    case, doc = make_case(client)
    events = client.get(f"{API}/cases/{case['id']}/events", headers=login(client, REVIEWER)).json()
    assert [e["event_type"] for e in events] == ["document.received"]
    assert events[0]["evidence"][0]["document_id"] == doc
    assert events[0]["verification_status"] == "unverified"


def test_event_validation_and_sensitivity(client: TestClient, seeded: None) -> None:
    case, doc = make_case(client)
    cid = case["id"]
    assert event(client, cid, event_type="nope.nothing").status_code == 422
    future = event(client, cid, valid_time=iso(utcnow() + timedelta(days=30)))
    assert future.status_code == 422 and future.json()["code"] == "future_valid_time"
    assert event(client, cid, confidence=1.5).status_code == 422
    other_doc = event(client, cid, evidence=[{"document_id": str(uuid.uuid4())}])
    assert other_doc.status_code == 404
    # Sensitive: intake operators may not record; a senior reviewer needs evidence.
    sensitive = {"event_type": "borrower.deceased"}
    assert event(client, cid, INTAKE, **sensitive).status_code == 403
    no_ev = event(client, cid, SENIOR, **sensitive)
    assert no_ev.status_code == 422 and no_ev.json()["code"] == "evidence_required"
    ok = event(client, cid, SENIOR, evidence=[{"document_id": doc, "page": 1}], **sensitive)
    assert ok.status_code == 201
    # Hidden from intake operators on the timeline; visible to a senior reviewer.
    intake_view = client.get(f"{API}/cases/{cid}/events", headers=login(client, INTAKE)).json()
    senior_view = client.get(f"{API}/cases/{cid}/events", headers=login(client, SENIOR)).json()
    assert "borrower.deceased" not in {e["event_type"] for e in intake_view}
    assert "borrower.deceased" in {e["event_type"] for e in senior_view}


def test_verification_requires_a_different_person(client: TestClient, seeded: None) -> None:
    case, _ = make_case(client)
    ev = event(client, case["id"]).json()
    own = client.post(
        f"{API}/events/{ev['id']}/verify",
        headers=login(client, INTAKE),
        json={"status": "verified"},
    )
    assert own.status_code == 403  # intake lacks the verify permission
    done = client.post(
        f"{API}/events/{ev['id']}/verify",
        headers=login(client, REVIEWER),
        json={"status": "verified"},
    )
    assert done.status_code == 200 and done.json()["verification_status"] == "verified"
    again = client.post(
        f"{API}/events/{ev['id']}/verify",
        headers=login(client, REVIEWER),
        json={"status": "disputed"},
    )
    assert again.status_code == 409
    # A reviewer's own event cannot be self-verified.
    sr = client.post(
        f"{API}/cases/{case['id']}/events",
        headers=login(client, SENIOR),
        json={
            "event_type": "borrower.bankruptcy_filed",
            "valid_time": iso(utcnow()),
            "evidence": [
                {
                    "document_id": client.get(
                        f"{API}/cases/{case['id']}", headers=login(client, SENIOR)
                    ).json()["documents"][0]["document_id"]
                }
            ],
        },
    ).json()
    self_v = client.post(
        f"{API}/events/{sr['id']}/verify",
        headers=login(client, SENIOR),
        json={"status": "verified"},
    )
    assert self_v.status_code == 409 and self_v.json()["code"] == "self_verification"


def test_hash_chain_detects_tampering_and_events_are_append_only(
    client: TestClient, seeded: None
) -> None:
    case, _ = make_case(client)
    event(client, case["id"])
    admin = login(client, ADMIN)
    ok = client.get(f"{API}/integrity/events", headers=admin).json()
    assert ok["ok"] is True and ok["checked"] >= 2
    with get_sessionmaker().begin() as s, pytest.raises(DBAPIError):
        s.execute(text("UPDATE mortgage_events SET event_type = 'loan.funded'"))
    with get_sessionmaker().begin() as s, pytest.raises(DBAPIError):
        s.execute(text("DELETE FROM mortgage_events"))
    with get_sessionmaker().begin() as s, pytest.raises(DBAPIError):
        s.execute(text("UPDATE event_evidence SET page = 9"))


def test_bitemporal_facts_as_of_and_known_at(client: TestClient, seeded: None) -> None:
    case, _ = make_case(client, ident=f"cust-{uuid.uuid4().hex}")
    entity = case["participants"][0]["entity_id"]
    h = login(client, INTAKE)
    jan, jul = datetime(2025, 1, 1, tzinfo=UTC), datetime(2025, 7, 1, tzinfo=UTC)
    f1 = client.post(
        f"{API}/facts",
        headers=h,
        json={
            "entity_id": entity,
            "fact_type": "income.monthly_gross",
            "value": {"amount": "5000.00"},
            "valid_from": iso(jan),
        },
    )
    assert f1.status_code == 201, f1.text
    learned = utcnow()
    # We later learn the January income was really 5200 (a correction, recorded now).
    fix = client.post(
        f"{API}/facts/{f1.json()['id']}/correct",
        headers=h,
        json={"reason": "Corrected from pay stub", "value": {"amount": "5200.00"}},
    )
    assert fix.status_code == 200 and fix.json()["value"]["amount"] == "5200.00"
    assert (
        client.post(
            f"{API}/facts/{f1.json()['id']}/correct", headers=h, json={"reason": "again please"}
        ).status_code
        == 409
    )

    def amounts(**q: str) -> list[str]:
        r = client.get(f"{API}/cases/{case['id']}/facts", headers=h, params=q).json()
        return [f["value"]["amount"] for f in r["facts"]]

    assert amounts(as_of=iso(jul)) == ["5200.00"]  # what we believe now
    assert amounts(as_of=iso(jul), known_at=iso(learned)) == ["5000.00"]  # what we knew then
    assert amounts(as_of=iso(datetime(2024, 6, 1, tzinfo=UTC))) == []  # before it was valid
    sens = client.post(
        f"{API}/facts",
        headers=h,
        json={
            "entity_id": entity,
            "fact_type": "borrower.marital_status",
            "value": {"status": "x"},
            "valid_from": iso(jan),
        },
    )
    assert sens.status_code == 403


def test_identifier_resolves_one_entity_across_cases(client: TestClient, seeded: None) -> None:
    ident = f"cust-{uuid.uuid4().hex}"
    a, _ = make_case(client, ident=ident)
    b, _ = make_case(client, ident=ident)
    other, _ = make_case(client, ident=f"cust-{uuid.uuid4().hex}")
    assert a["participants"][0]["entity_id"] == b["participants"][0]["entity_id"]
    assert a["participants"][0]["entity_id"] != other["participants"][0]["entity_id"]


def test_tenant_isolation(client: TestClient, seeded: None) -> None:
    case, _ = make_case(client)
    ev = event(client, case["id"]).json()
    g = login(client, GLOBEX, tenant="globex-claims")
    assert client.get(f"{API}/cases/{case['id']}/events", headers=g).status_code == 404
    assert (
        client.post(
            f"{API}/events/{ev['id']}/verify", headers=g, json={"status": "verified"}
        ).status_code
        == 404
    )
