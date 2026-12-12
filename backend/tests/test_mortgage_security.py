"""Security and governance sweep over the mortgage surface (Phase 8)."""

import json
import re
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError

from intakeflow.core.db import get_sessionmaker
from intakeflow.main import create_app
from intakeflow.mortgage.models import MortgageCase

from .helpers import ADMIN, GLOBEX, INTAKE, REVIEWER, login

API = "/api/v1/mortgage"
PREFIXES = ("/api/v1/mortgage", "/api/v1/ai", "/api/v1/improvement")


def _routes() -> list[tuple[str, str]]:
    paths = create_app().openapi()["paths"]
    return sorted(
        (method.upper(), path)
        for path, ops in paths.items()
        if path.startswith(PREFIXES)
        for method in ops
    )


def test_every_mortgage_route_rejects_unauthenticated_requests(
    client: TestClient, seeded: None
) -> None:
    routes = _routes()
    assert len(routes) > 40, "route discovery looks broken"
    zero = str(uuid.UUID(int=0))
    for method, path in routes:
        url = re.sub(r"\{[a-z_]+\}", zero, path)
        r = client.request(method, url, json={})
        assert r.status_code == 401, f"{method} {path} answered {r.status_code} without a token"


def test_sensitive_names_never_reach_the_audit_log(client: TestClient, seeded: None) -> None:
    name = f"Zelda Unique{uuid.uuid4().hex[:8]}"
    h = login(client, INTAKE)
    case = client.post(
        f"{API}/cases", headers=h, json={"case_number": f"S-{uuid.uuid4().hex[:8]}"}
    ).json()
    assert (
        client.post(
            f"{API}/cases/{case['id']}/participants",
            headers=h,
            json={"role": "borrower", "display_name": name},
        ).status_code
        == 201
    )
    events = client.get("/api/v1/audit-events", params={"limit": 200}, headers=login(client, ADMIN))
    assert name not in json.dumps(events.json())


def test_legal_hold_blocks_closing_and_is_audited(client: TestClient, seeded: None) -> None:
    h = login(client, INTAKE)
    case = client.post(
        f"{API}/cases", headers=h, json={"case_number": f"H-{uuid.uuid4().hex[:8]}"}
    ).json()
    cid = case["id"]
    # Only administrators place holds.
    reason = {"reason": "Litigation notice received"}
    assert client.post(f"{API}/cases/{cid}/legal-holds", headers=h, json=reason).status_code == 403
    admin = login(client, ADMIN)
    hold = client.post(f"{API}/cases/{cid}/legal-holds", headers=admin, json=reason)
    assert hold.status_code == 201, hold.text
    assert (
        client.post(f"{API}/cases/{cid}/legal-holds", headers=admin, json=reason).status_code == 409
    )
    closing = client.post(
        f"{API}/cases/{cid}/stage",
        headers=h,
        json={"stage": "payoff_closure", "expected_version": case["version"]},
    )
    assert closing.status_code == 409 and closing.json()["code"] == "legal_hold"
    released = client.post(f"{API}/legal-holds/{hold.json()['id']}/release", headers=admin)
    assert released.status_code == 200 and released.json()["released_at"]
    ok = client.post(
        f"{API}/cases/{cid}/stage",
        headers=h,
        json={"stage": "payoff_closure", "expected_version": case["version"]},
    )
    assert ok.status_code == 200 and ok.json()["status"] == "closed"
    audit = client.get(
        "/api/v1/audit-events", params={"entity_id": cid, "limit": 100}, headers=admin
    ).json()["items"]
    assert {"legal_hold.placed", "legal_hold.released"} <= {e["action"] for e in audit}
    other = login(client, GLOBEX, tenant="globex-claims")
    assert client.get(f"{API}/cases/{cid}/legal-holds", headers=other).status_code == 404


def test_retention_report_excludes_held_cases_and_never_deletes(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from intakeflow.core import config

    monkeypatch.setenv("INTAKEFLOW_RETENTION_CLOSED_CASE_DAYS", "1")
    config.get_settings.cache_clear()
    h = login(client, INTAKE)
    admin = login(client, ADMIN)
    held = client.post(
        f"{API}/cases", headers=h, json={"case_number": f"R-{uuid.uuid4().hex[:8]}"}
    ).json()
    free = client.post(
        f"{API}/cases", headers=h, json={"case_number": f"R-{uuid.uuid4().hex[:8]}"}
    ).json()
    client.post(
        f"{API}/cases/{held['id']}/legal-holds", headers=admin, json={"reason": "legal matter"}
    )
    for c in (held, free):  # as if both had been closed long ago (the hold came later)
        with get_sessionmaker().begin() as s:
            s.execute(
                update(MortgageCase)
                .where(MortgageCase.id == uuid.UUID(c["id"]))
                .values(status="closed", closed_at=datetime(2020, 1, 1, tzinfo=UTC))
            )
    report = client.get(f"{API}/retention/report", headers=admin)
    assert report.status_code == 200, report.text
    ids = {r["case_id"] for r in report.json()["eligible_for_review"]}
    assert free["id"] in ids and held["id"] not in ids and report.json()["held_excluded"] >= 1
    assert "Report only" in report.json()["note"]
    assert client.get(f"{API}/retention/report", headers=login(client, REVIEWER)).status_code == 403
    with get_sessionmaker().begin() as s, pytest.raises(DBAPIError):
        s.execute(text("DELETE FROM audit_events"))
