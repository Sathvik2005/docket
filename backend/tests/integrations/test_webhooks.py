"""Prompt 08 receipt-side acceptance tests: authentication, validation, dedupe, durability."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from intakeflow.audit.models import AuditEvent
from intakeflow.core.db import get_sessionmaker
from intakeflow.documents.models import LifecycleEvent
from intakeflow.integrations.models import InboundEvent, Partner
from intakeflow.jobs.models import ProcessingJob

from .conftest import SECRET_ENV, URL, drain_inbound, event, raw, send


def rows(partner_event_id: str) -> list[InboundEvent]:
    with get_sessionmaker()() as s:
        return list(
            s.scalars(
                select(InboundEvent)
                .where(InboundEvent.partner_event_id == partner_event_id)
                .order_by(InboundEvent.received_at)
            )
        )


def jobs_for(event_row_id: str) -> list[ProcessingJob]:
    with get_sessionmaker()() as s:
        return list(
            s.scalars(
                select(ProcessingJob).where(
                    ProcessingJob.payload["inbound_event_id"].as_string() == event_row_id
                )
            )
        )


# --- valid webhook ------------------------------------------------------------------------


def test_valid_webhook_is_persisted_and_queued_before_202(client: TestClient, seeded: None) -> None:
    body = event()
    r = send(client, body)
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["state"] == "queued" and out["duplicate"] is False
    assert r.headers["location"] == f"/api/v1/events/{out['id']}"
    assert out["correlation_id"] == r.headers["x-correlation-id"]

    [ev] = rows(body["event_id"])
    assert ev.state == "queued" and ev.auth_outcome == "verified" and ev.signature_valid
    assert ev.payload is not None and ev.payload_sha256 and ev.http_status == 202
    assert abs(ev.timestamp_skew_s or 0) <= 5
    assert ev.business_reference == body["data"]["claim_reference"]
    [job] = jobs_for(str(ev.id))
    assert job.queue == "inbound" and job.status == "queued"
    # Job payload carries IDs only, never document content.
    assert set(job.payload) == {"inbound_event_id"}
    with get_sessionmaker()() as s:
        states = list(
            s.scalars(
                select(LifecycleEvent.to_state)
                .where(LifecycleEvent.entity_id == ev.id)
                .order_by(LifecycleEvent.created_at, LifecycleEvent.id)
            )
        )
    assert states == ["received", "authenticated", "accepted", "queued"]


def test_ping_event_is_accepted(client: TestClient, seeded: None) -> None:
    r = send(client, event(event_type="partner.ping"))
    assert r.status_code == 202


# --- authentication -----------------------------------------------------------------------


def test_invalid_signature_is_rejected_and_recorded(client: TestClient, seeded: None) -> None:
    body = event()
    r = send(client, body, secret="not-the-partner-secret-" + "q" * 20)
    assert r.status_code == 401 and r.json()["code"] == "invalid_signature"
    [ev] = rows(body["event_id"])
    assert ev.state == "rejected" and ev.auth_outcome == "invalid_signature"
    assert ev.payload is None and ev.payload_sha256 is not None  # hash kept, body not
    assert jobs_for(str(ev.id)) == []
    with get_sessionmaker()() as s:
        a = s.scalar(select(AuditEvent).where(AuditEvent.entity_id == str(ev.id)))
    assert a is not None and a.outcome == "denied" and a.reason_code == "invalid_signature"


def test_tampered_body_fails_signature(client: TestClient, seeded: None) -> None:
    from intakeflow.integrations import signing

    body = event()
    data = raw(body)
    h = signing.headers("whsec-test-" + "w" * 32, data, body["event_id"])
    tampered = data.replace(b"POL-778812", b"POL-999999")
    r = client.post(URL, content=tampered, headers=h)
    assert r.status_code == 401 and r.json()["code"] == "invalid_signature"


def test_missing_signature_headers(client: TestClient, seeded: None) -> None:
    body = event()
    r = client.post(URL, content=raw(body), headers={"X-IntakeFlow-Event-Id": body["event_id"]})
    assert r.status_code == 401 and r.json()["code"] == "missing_signature"
    r = send(client, body, headers={"X-IntakeFlow-Timestamp": "yesterday"})
    assert r.status_code == 401 and r.json()["code"] == "missing_signature"


# a few seconds past the 300 s window, so a clock tick during the request cannot flip the result
@pytest.mark.parametrize("offset", [-305, 305, -3600])
def test_replay_outside_time_window_is_rejected(
    client: TestClient, seeded: None, offset: int
) -> None:
    body = event()
    r = send(client, body, ts=int(time.time()) + offset)
    assert r.status_code == 401 and r.json()["code"] == "stale_timestamp"
    [ev] = rows(body["event_id"])
    assert ev.state == "rejected" and ev.signature_valid and ev.auth_outcome == "stale_timestamp"
    assert abs(ev.timestamp_skew_s or 0) >= 300


def test_replayed_old_request_with_original_signature_is_rejected(
    client: TestClient, seeded: None
) -> None:
    """An attacker resends a captured request (same signed timestamp) after the window."""
    body = event()
    old = int(time.time()) - 600
    assert send(client, body, ts=old).status_code == 401


def test_rotation_accepts_any_valid_v1_entry(client: TestClient, seeded: None) -> None:
    from intakeflow.integrations import signing

    body = event()
    data, ts = raw(body), int(time.time())
    good = signing.sign("whsec-test-" + "w" * 32, ts, data)
    old = signing.sign("old-secret-" + "o" * 32, ts, data)
    r = send(client, body, headers={"X-IntakeFlow-Signature": f"{old}, {good}"})
    assert r.status_code == 202


def test_unknown_partner_is_404_and_not_stored(client: TestClient, seeded: None) -> None:
    body = event()
    r = send(client, body, url="/api/v1/webhooks/no-such-partner")
    assert r.status_code == 404 and r.json()["code"] == "unknown_partner"
    assert rows(body["event_id"]) == []


def test_disabled_partner_is_refused(client: TestClient, seeded: None) -> None:
    with get_sessionmaker().begin() as s:
        p = s.scalar(select(Partner).where(Partner.slug == "northwind-broker"))
        assert p is not None
        p.is_enabled = False
    try:
        body = event()
        r = send(client, body)
        assert r.status_code == 403 and r.json()["code"] == "partner_disabled"
        assert rows(body["event_id"])[0].state == "rejected"
    finally:
        with get_sessionmaker().begin() as s:
            p = s.scalar(select(Partner).where(Partner.slug == "northwind-broker"))
            assert p is not None
            p.is_enabled = True


@pytest.mark.parametrize("value", [None, "short", "change-me-please-" + "x" * 32])
def test_missing_or_weak_secret_is_a_503_not_an_accept(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv(SECRET_ENV)
    else:
        monkeypatch.setenv(SECRET_ENV, value)
    body = event()
    r = send(client, body)
    assert r.status_code == 503 and r.json()["code"] == "secret_unavailable"
    assert rows(body["event_id"])[0].state == "rejected"


def test_payload_claims_of_trust_are_ignored(client: TestClient, seeded: None) -> None:
    """`verified`, `tenant_id` and `source` in a payload neither authenticate nor scope it."""
    with get_sessionmaker()() as s:
        from intakeflow.identity.models import Tenant

        globex = s.scalar(select(Tenant.id).where(Tenant.slug == "globex-claims"))
        acme = s.scalar(select(Tenant.id).where(Tenant.slug == "acme-insurance"))
    body = event(verified=True, tenant_id=str(globex), source="upload")
    unsigned = client.post(
        URL, content=raw(body), headers={"X-IntakeFlow-Event-Id": body["event_id"]}
    )
    assert unsigned.status_code == 401

    assert send(client, body).status_code == 202
    drain_inbound()
    [ev] = [e for e in rows(body["event_id"]) if e.state != "rejected"]
    assert ev.tenant_id == acme and ev.state == "processed"
    from intakeflow.documents.models import Document, DocumentVersion

    with get_sessionmaker()() as s:
        doc = s.get(Document, ev.document_id)
        ver = s.get(DocumentVersion, ev.document_version_id)
    assert doc is not None and doc.tenant_id == acme
    assert ver is not None and ver.source == "webhook" and ver.inbound_event_id == ev.id


# --- structure and size -------------------------------------------------------------------


def test_missing_required_fields(client: TestClient, seeded: None) -> None:
    body = event()
    del body["data"]["claim_reference"]
    body["data"]["document"]["filename"] = "SECRET-NAME.pdf"
    r = send(client, body)
    assert r.status_code == 422 and r.json()["code"] == "schema_invalid"
    assert "SECRET-NAME" not in r.text  # values are never echoed
    assert any("claim_reference" in e["loc"] for e in r.json()["errors"])
    [ev] = rows(body["event_id"])
    assert ev.state == "rejected" and ev.signature_valid and ev.payload is None


def test_missing_envelope_fields(client: TestClient, seeded: None) -> None:
    body = event()
    eid = body.pop("event_id")
    del body["occurred_at"]
    r = send(client, body, event_id=eid)
    assert r.status_code == 422 and r.json()["code"] == "schema_invalid"


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda b: b.update(event_type="claim.deleted"), "unsupported_event_type"),
        (
            lambda b: b["data"]["document"].update(content_base64="!!!not base64!!!"),
            "invalid_base64",
        ),
        (lambda b: b["data"]["document"].update(sha256="0" * 64), "content_hash_mismatch"),
        (lambda b: b["data"].update(tenant_id="x"), "schema_invalid"),
        (lambda b: b.update(occurred_at="2026-10-26T12:00:00"), "schema_invalid"),
    ],
)
def test_invalid_event_contents(client: TestClient, seeded: None, mutate, code: str) -> None:  # type: ignore[no-untyped-def]
    body = event()
    mutate(body)
    r = send(client, body)
    assert r.status_code == 422 and r.json()["code"] == code, r.text


def test_malformed_json(client: TestClient, seeded: None) -> None:
    r = send(client, b'{"event_id": "evt_12345678", ', event_id="evt_12345678")
    assert r.status_code == 422 and r.json()["code"] == "malformed_json"
    r = send(client, b"[1, 2]", event_id="evt_12345678")
    assert r.status_code == 422 and r.json()["code"] == "schema_invalid"


def test_event_id_header_must_match_signed_body(client: TestClient, seeded: None) -> None:
    body = event()
    r = send(client, body, event_id="evt_somethingelse")
    assert r.status_code == 422 and r.json()["code"] == "event_id_mismatch"
    r = send(client, body, event_id="")
    assert r.status_code == 422 and r.json()["code"] == "missing_event_id"


def test_oversized_payload(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from intakeflow.integrations.settings import get_webhook_settings

    monkeypatch.setenv("INTAKEFLOW_WEBHOOK_MAX_BODY_BYTES", "2048")
    get_webhook_settings.cache_clear()
    body = event(content=b"%PDF-" + b"0" * 4000)
    r = send(client, body)
    assert r.status_code == 413 and r.json()["code"] == "payload_too_large"
    [ev] = rows(body["event_id"])
    assert ev.state == "rejected" and ev.auth_outcome == "not_checked" and ev.payload is None
    assert ev.payload_size_bytes and ev.payload_size_bytes > 2048


def test_oversized_attached_document(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from intakeflow.core import config

    monkeypatch.setenv("INTAKEFLOW_MAX_UPLOAD_BYTES", "2048")
    config.get_settings.cache_clear()
    r = send(client, event(content=b"%PDF-" + b"0" * 3000))
    assert r.status_code == 413 and r.json()["code"] == "payload_too_large"


# --- idempotency --------------------------------------------------------------------------


def test_duplicate_event_returns_original_and_queues_once(client: TestClient, seeded: None) -> None:
    body = event()
    first = send(client, body)
    assert first.status_code == 202
    for _ in range(2):
        again = send(client, body)
        assert again.status_code == 200
        assert again.json()["id"] == first.json()["id"] and again.json()["duplicate"] is True
    evs = rows(body["event_id"])
    original = next(e for e in evs if e.state == "queued")
    dups = [e for e in evs if e.state == "duplicate"]
    assert len(dups) == 2 and all(d.duplicate_of_id == original.id for d in dups)
    assert original.delivery_count == 3
    assert len(jobs_for(str(original.id))) == 1


def test_sender_retry_after_timeout_is_a_duplicate(client: TestClient, seeded: None) -> None:
    """The partner timed out waiting, re-signs with a fresh timestamp and sends the same body."""
    body = event()
    first = send(client, body, ts=int(time.time()) - 60)
    retry = send(client, body)
    assert first.status_code == 202 and retry.status_code == 200
    assert retry.json()["id"] == first.json()["id"]


def test_same_event_id_different_content_is_409(client: TestClient, seeded: None) -> None:
    body = event()
    assert send(client, body).status_code == 202
    changed = event(event_id=body["event_id"], claim_reference="CLM-DIFFERENT-1")
    r = send(client, changed)
    assert r.status_code == 409 and r.json()["code"] == "event_id_conflict"
    evs = rows(body["event_id"])
    original = next(e for e in evs if e.state == "queued")
    conflict = next(e for e in evs if e.state == "conflict")
    assert conflict.duplicate_of_id == original.id and conflict.payload is None
    assert original.business_reference == body["data"]["claim_reference"]  # untouched
    with get_sessionmaker()() as s:
        a = s.scalar(select(AuditEvent).where(AuditEvent.entity_id == str(conflict.id)))
    assert a is not None and a.action == "inbound_event.conflict"


def test_rejected_delivery_does_not_block_a_valid_retry(client: TestClient, seeded: None) -> None:
    body = event()
    assert send(client, body, secret="wrong-" + "x" * 32).status_code == 401
    assert send(client, body).status_code == 202


def test_concurrent_identical_deliveries_accept_exactly_once(seeded: None, wh_env: None) -> None:
    from intakeflow.core.clock import utcnow
    from intakeflow.core.config import get_settings
    from intakeflow.integrations import service, signing
    from intakeflow.integrations.settings import get_webhook_settings

    body = event()
    data, ts = raw(body), str(int(time.time()))
    d = service.Delivery(
        data,
        len(data),
        ts,
        signing.sign("whsec-test-" + "w" * 32, ts, data),
        body["event_id"],
        None,
    )

    def go(_: int) -> int:
        with get_sessionmaker().begin() as s:
            return service.receive(
                s, "northwind-broker", d, get_settings(), get_webhook_settings(), utcnow()
            ).status

    with ThreadPoolExecutor(6) as pool:
        statuses = list(pool.map(go, range(6)))
    assert sorted(statuses) == [200] * 5 + [202]
    evs = rows(body["event_id"])
    assert sum(e.state == "queued" for e in evs) == 1


# --- durability ---------------------------------------------------------------------------


def test_database_failure_before_ack_returns_503_and_stores_nothing(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from intakeflow.integrations import service

    real = service.queue.enqueue

    def boom(*a: object, **k: object) -> None:
        raise OperationalError("INSERT", {}, Exception("connection lost"))

    body = event()
    monkeypatch.setattr(service.queue, "enqueue", boom)
    r = send(client, body)
    assert r.status_code == 503 and r.json()["code"] == "database_unavailable"
    assert rows(body["event_id"]) == []  # no half-accepted event, no orphan job
    monkeypatch.setattr(service.queue, "enqueue", real)
    # The partner's retry is then accepted normally (not treated as a duplicate).
    assert send(client, body).status_code == 202


def test_commit_failure_is_not_acknowledged(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.orm import SessionTransaction

    real = SessionTransaction.commit
    calls = {"n": 0}

    def failing_commit(self: SessionTransaction, _to_root: bool = False) -> None:
        if self.parent is None and not calls["n"]:
            calls["n"] += 1
            raise OperationalError("COMMIT", {}, Exception("server closed the connection"))
        real(self, _to_root)

    body = event()
    monkeypatch.setattr(SessionTransaction, "commit", failing_commit)
    r = send(client, body)
    monkeypatch.setattr(SessionTransaction, "commit", real)
    assert r.status_code == 503
    assert rows(body["event_id"]) == []


def test_worker_unavailable_after_durable_acceptance(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redis (worker wake-up) is down and no worker runs: the event is still accepted,
    stays queued, and is processed once a worker comes back."""
    from redis import Redis

    from intakeflow.jobs import queue

    monkeypatch.setattr(
        queue,
        "get_redis",
        lambda: Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.1),
    )
    body = event()
    r = send(client, body)
    assert r.status_code == 202
    [ev] = rows(body["event_id"])
    assert ev.state == "queued" and jobs_for(str(ev.id))[0].status == "queued"
    drain_inbound()  # the worker comes back later
    [ev] = rows(body["event_id"])
    assert ev.state == "processed" and ev.document_id is not None


def test_secrets_and_signatures_are_not_logged(
    client: TestClient, seeded: None, caplog: pytest.LogCaptureFixture
) -> None:
    body = event()
    with caplog.at_level("DEBUG"):
        send(client, body, secret="wrong-" + "x" * 32)
        r = send(client, body)
    assert r.status_code == 202
    text = caplog.text
    assert "whsec-test-" not in text
    assert body["data"]["document"]["content_base64"][:40] not in text
