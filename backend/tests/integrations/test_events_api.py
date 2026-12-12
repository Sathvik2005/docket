"""Event explorer and partner list: authorization, tenancy, payload visibility."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from intakeflow.audit.models import AuditEvent
from intakeflow.core.db import get_sessionmaker
from intakeflow.core.errors import AppError
from intakeflow.identity.deps import Principal
from intakeflow.identity.models import Tenant
from intakeflow.identity.tenancy import get_owned
from intakeflow.integrations.models import InboundEvent

from ..helpers import ADMIN, GLOBEX, INTAKE, INTEGRATIONS, REVIEWER, login
from .conftest import event, send


def test_list_and_filter_events(client: TestClient, seeded: None) -> None:
    body = event()
    send(client, body)
    send(client, body)  # duplicate
    send(client, event(), secret="wrong-" + "x" * 32)  # rejected
    ops = login(client, INTEGRATIONS)
    r = client.get("/api/v1/events", params={"q": body["event_id"]}, headers=ops)
    assert r.status_code == 200
    states = sorted(i["state"] for i in r.json()["items"])
    assert states == ["duplicate", "queued"]
    assert all(i["partner_slug"] == "northwind-broker" for i in r.json()["items"])
    rejected = client.get("/api/v1/events", params={"state": "rejected"}, headers=ops).json()
    assert rejected["items"] and all(i["state"] == "rejected" for i in rejected["items"])
    page = client.get("/api/v1/events", params={"limit": 1}, headers=ops).json()
    assert len(page["items"]) == 1 and page["next_cursor"]
    nxt = client.get(
        "/api/v1/events", params={"limit": 1, "cursor": page["next_cursor"]}, headers=ops
    ).json()
    assert nxt["items"][0]["id"] != page["items"][0]["id"]


def test_events_require_permission(client: TestClient, seeded: None) -> None:
    assert client.get("/api/v1/events").status_code == 401
    assert client.get("/api/v1/events", headers=login(client, REVIEWER)).status_code == 403
    assert client.get("/api/v1/events", headers=login(client, INTAKE)).status_code == 403


def test_payload_visible_only_with_read_payload_and_audited(
    client: TestClient, seeded: None
) -> None:
    body = event()
    eid = send(client, body).json()["id"]
    admin = client.get(f"/api/v1/events/{eid}", headers=login(client, ADMIN)).json()
    assert admin["payload_visible"] is False and admin["payload"] is None
    assert admin["payload_retained"] is True and admin["payload_sha256"]
    ops = client.get(f"/api/v1/events/{eid}", headers=login(client, INTEGRATIONS)).json()
    assert ops["payload_visible"] is True
    assert ops["payload"]["data"]["claim_reference"] == body["data"]["claim_reference"]
    assert [h["to_state"] for h in ops["history"]] == [
        "received",
        "authenticated",
        "accepted",
        "queued",
    ]
    assert ops["job"]["status"] == "queued"
    with get_sessionmaker()() as s:
        viewed = s.scalars(
            select(AuditEvent.action).where(
                AuditEvent.entity_id == eid, AuditEvent.action == "inbound_event.payload_viewed"
            )
        ).all()
    assert len(viewed) == 1


def test_detail_lists_repeat_deliveries(client: TestClient, seeded: None) -> None:
    body = event()
    eid = send(client, body).json()["id"]
    send(client, body)
    send(client, event(event_id=body["event_id"]))  # conflict
    d = client.get(f"/api/v1/events/{eid}", headers=login(client, INTEGRATIONS)).json()
    assert sorted(r["state"] for r in d["repeat_deliveries"]) == ["conflict", "duplicate"]
    assert d["delivery_count"] == 2


def test_other_tenant_cannot_see_events(client: TestClient, seeded: None) -> None:
    eid = send(client, event()).json()["id"]
    # Globex users hold no events:read grant (403); the tenant-scoped lookup itself is 404.
    r = client.get(f"/api/v1/events/{eid}", headers=login(client, GLOBEX, "globex-claims"))
    assert r.status_code in (403, 404)
    with get_sessionmaker()() as s:
        globex = s.scalar(select(Tenant.id).where(Tenant.slug == "globex-claims"))
        assert globex is not None
        p = Principal(uuid.uuid4(), globex, "x@globex.example", "X", frozenset(), frozenset())
        with pytest.raises(AppError) as exc:
            get_owned(s, InboundEvent, uuid.UUID(eid), p)
    assert exc.value.status == 404


def test_partner_list_shows_secret_references_only(client: TestClient, seeded: None) -> None:
    r = client.get("/api/v1/integrations", headers=login(client, INTEGRATIONS))
    assert r.status_code == 200
    [p] = [x for x in r.json() if x["slug"] == "northwind-broker"]
    assert p["inbound_hmac_secret_ref"] == "INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET"
    assert "whsec-test-" not in r.text
    assert p["webhook_url"] == "/api/v1/webhooks/northwind-broker"
    assert client.get("/api/v1/integrations", headers=login(client, REVIEWER)).status_code == 403
