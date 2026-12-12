"""Worker-side normalization, business linking, failure handling, replay and retention."""

import time
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from intakeflow.core.db import get_sessionmaker
from intakeflow.documents.models import Document, DocumentVersion
from intakeflow.integrations.models import InboundEvent
from intakeflow.jobs.models import ProcessingJob
from intakeflow.storage.base import StorageError

from ..helpers import ADMIN, INTEGRATIONS, REVIEWER, login
from .conftest import drain_inbound, event, send, unique_pdf


def accepted(client: TestClient, body: dict[str, Any]) -> InboundEvent:
    r = send(client, body)
    assert r.status_code == 202, r.text
    return load(r.json()["id"])


def load(event_row_id: str) -> InboundEvent:
    with get_sessionmaker()() as s:
        ev = s.get(InboundEvent, event_row_id)
        assert ev is not None
        return ev


def versions(document_id: object) -> list[DocumentVersion]:
    with get_sessionmaker()() as s:
        return list(
            s.scalars(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document_id)
                .order_by(DocumentVersion.version_number)
            )
        )


def test_processing_creates_a_webhook_document_with_provenance(
    client: TestClient, seeded: None
) -> None:
    body = event()
    ev = accepted(client, body)
    drain_inbound()
    ev = load(str(ev.id))
    assert ev.state == "processed" and ev.normalized_outcome == "created_document"
    assert ev.attempts == 1 and ev.processed_at is not None
    with get_sessionmaker()() as s:
        doc = s.get(Document, ev.document_id)
        assert doc is not None
        assert doc.external_reference == body["data"]["claim_reference"]
        job = s.get(ProcessingJob, ev.job_id)
        assert job is not None and job.status == "succeeded"
    [v] = versions(ev.document_id)
    assert v.source == "webhook" and v.inbound_event_id == ev.id and v.processing_state == "queued"
    # The base64 copy is dropped once the bytes are in document storage.
    assert ev.payload is not None
    att = ev.payload["data"]["document"]
    assert att["content_base64"] is None and att["content_stored_as_version"] == str(v.id)


def test_ping_is_acknowledged_without_a_document(client: TestClient, seeded: None) -> None:
    ev = accepted(client, event(event_type="partner.ping"))
    drain_inbound()
    ev = load(str(ev.id))
    assert ev.state == "processed" and ev.normalized_outcome == "acknowledged"
    assert ev.document_id is None


def test_two_events_for_the_same_claim_link_to_one_document(
    client: TestClient, seeded: None
) -> None:
    """Different event IDs, same business object: webhook dedupe does not apply,
    business linking does. New content → new version; same content → link only."""
    ref = f"CLM-LINK-{time.time_ns()}"
    first_pdf = unique_pdf()
    a = accepted(client, event(claim_reference=ref, content=first_pdf))
    b = accepted(client, event(claim_reference=ref, content=unique_pdf()))
    c = accepted(client, event(claim_reference=ref, content=first_pdf))
    drain_inbound()
    a, b, c = load(str(a.id)), load(str(b.id)), load(str(c.id))
    assert a.document_id == b.document_id == c.document_id is not None
    assert [a.normalized_outcome, b.normalized_outcome, c.normalized_outcome] == [
        "created_document",
        "new_version",
        "linked_existing",
    ]
    vs = versions(a.document_id)
    assert [v.version_number for v in vs] == [1, 2]
    assert c.document_version_id == vs[0].id
    with get_sessionmaker()() as s:
        n = len(list(s.scalars(select(Document.id).where(Document.external_reference == ref))))
    assert n == 1


def test_permanent_content_failure_is_dead_lettered_visibly(
    client: TestClient, seeded: None
) -> None:
    ev = accepted(client, event(content=b"this is not a pdf at all"))
    drain_inbound()
    ev = load(str(ev.id))
    assert ev.state == "dead_lettered"
    assert ev.last_error_category == "permanent" and ev.last_error_code == "unsupported_media_type"
    assert ev.attempts == 1 and ev.document_id is None
    with get_sessionmaker()() as s:
        job = s.get(ProcessingJob, ev.job_id)
        assert job is not None and job.status == "dead"


class FlakyStorage:
    def __init__(self, inner: Any, failures: int) -> None:
        self.inner, self.failures = inner, failures
        self.backend = inner.backend

    def put(self, key: str, data: bytes) -> Any:
        if self.failures > 0:
            self.failures -= 1
            raise StorageError("disk unavailable")
        return self.inner.put(key, data)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def _flaky(monkeypatch: pytest.MonkeyPatch, failures: int) -> None:
    from intakeflow import worker

    real = worker.storage_from_settings
    flaky = FlakyStorage(real(), failures)
    monkeypatch.setattr(worker, "storage_from_settings", lambda: flaky)


def _drain_until_idle() -> None:
    for _ in range(10):
        drain_inbound()
        time.sleep(0.02)


def test_transient_failure_retries_then_succeeds(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    ev = accepted(client, event())
    _flaky(monkeypatch, failures=1)
    drain_inbound()
    mid = load(str(ev.id))
    assert mid.state in ("retry_scheduled", "processed")
    _drain_until_idle()
    ev = load(str(ev.id))
    assert ev.state == "processed" and ev.attempts == 2
    assert ev.last_error_code is None


def test_retries_are_bounded_then_dead_lettered(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from intakeflow.integrations.settings import get_webhook_settings

    monkeypatch.setenv("INTAKEFLOW_WEBHOOK_MAX_ATTEMPTS", "2")
    get_webhook_settings.cache_clear()
    ev = accepted(client, event())
    _flaky(monkeypatch, failures=100)
    _drain_until_idle()
    ev = load(str(ev.id))
    assert ev.state == "dead_lettered" and ev.attempts == 2
    assert ev.last_error_category == "transient" and ev.last_error_code == "storage_unavailable"


def test_stale_worker_cannot_overwrite_newer_state(client: TestClient, seeded: None) -> None:
    from intakeflow.core.config import get_settings
    from intakeflow.integrations import handler
    from intakeflow.jobs import queue
    from intakeflow.storage.deps import storage_from_settings

    ev = accepted(client, event())
    sessions = get_sessionmaker()
    with sessions.begin() as s:
        s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.queue == "inbound", ProcessingJob.id != ev.job_id)
            .where(ProcessingJob.status == "queued")
            .values(run_after=ProcessingJob.run_after + timedelta(days=1))
        )
        stale = queue.claim(s, "inbound", "old-worker", 60)
    assert stale is not None and str(stale.job_id) == str(ev.job_id)
    with sessions.begin() as s:  # the lease expires and another worker re-claims
        s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == ev.job_id)
            .values(lease_expires_at=ProcessingJob.lease_expires_at - timedelta(minutes=5))
        )
        fresh = queue.claim(s, "inbound", "new-worker", 60)
    assert fresh is not None and fresh.token > stale.token
    handler.handle(stale, sessions, storage_from_settings(), get_settings())
    assert load(str(ev.id)).state == "queued"  # stale worker changed nothing
    handler.handle(fresh, sessions, storage_from_settings(), get_settings())
    assert load(str(ev.id)).state == "processed"
    with sessions.begin() as s:  # put the other tests' jobs back
        s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.queue == "inbound", ProcessingJob.status == "queued")
            .values(run_after=ProcessingJob.run_after - timedelta(days=1))
        )


# --- replay and manual resolution ---------------------------------------------------------


def dead_lettered(client: TestClient) -> InboundEvent:
    ev = accepted(client, event(content=b"not a document"))
    drain_inbound()
    ev = load(str(ev.id))
    assert ev.state == "dead_lettered"
    return ev


def test_replay_requires_permission_and_reason(client: TestClient, seeded: None) -> None:
    ev = dead_lettered(client)
    url = f"/api/v1/events/{ev.id}/replay"
    assert (
        client.post(url, json={"reason": "retry"}, headers=login(client, REVIEWER)).status_code
        == 403
    )
    assert (
        client.post(url, json={"reason": "retry"}, headers=login(client, ADMIN)).status_code == 403
    )
    r = client.post(url, json={}, headers=login(client, INTEGRATIONS))
    assert r.status_code == 422
    assert load(str(ev.id)).state == "dead_lettered"


def test_replay_requeues_and_preserves_history(client: TestClient, seeded: None) -> None:
    ev = dead_lettered(client)
    ops = login(client, INTEGRATIONS)
    r = client.post(
        f"/api/v1/events/{ev.id}/replay",
        json={"reason": "partner fixed the file", "expected_version": ev.version},
        headers=ops,
    )
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["state"] == "queued" and out["replay_count"] == 1
    assert [h["to_state"] for h in out["history"]][-3:] == ["dead_lettered", "replayed", "queued"]
    assert out["job"]["id"] != str(ev.job_id)  # a new job; the dead one is kept
    with get_sessionmaker()() as s:
        old = s.get(ProcessingJob, ev.job_id)
        assert old is not None and old.status == "dead"
    # Replaying something that is not dead-lettered is refused.
    again = client.post(f"/api/v1/events/{ev.id}/replay", json={"reason": "again"}, headers=ops)
    assert again.status_code == 409 and again.json()["code"] == "not_eligible"
    drain_inbound()
    assert load(str(ev.id)).state == "dead_lettered"  # same bad content fails again, visibly
    audit = client.get(
        "/api/v1/audit-events", params={"entity_id": str(ev.id)}, headers=login(client, ADMIN)
    )
    if audit.status_code == 200:
        actions = {a["action"] for a in audit.json()["items"]}
        assert "inbound_event.replayed" in actions


def test_replay_with_stale_version_is_409(client: TestClient, seeded: None) -> None:
    ev = dead_lettered(client)
    r = client.post(
        f"/api/v1/events/{ev.id}/replay",
        json={"reason": "retry", "expected_version": ev.version - 1},
        headers=login(client, INTEGRATIONS),
    )
    assert r.status_code == 409 and r.json()["code"] == "conflict_stale_version"


def test_replay_never_duplicates_the_business_record(client: TestClient, seeded: None) -> None:
    """Even if an already-applied event ends up dead-lettered (e.g. the finish step failed
    after the document was written by an earlier attempt) and is replayed, the claim keeps
    exactly one document."""
    ref = f"CLM-REPLAY-{time.time_ns()}"
    good = accepted(client, event(claim_reference=ref))
    drain_inbound()
    with get_sessionmaker().begin() as s:
        ev = s.get(InboundEvent, good.id)
        assert ev is not None
        ev.state = "dead_lettered"  # simulate an operator-visible failure after success
    r = client.post(
        f"/api/v1/events/{good.id}/replay",
        json={"reason": "investigating"},
        headers=login(client, INTEGRATIONS),
    )
    assert r.status_code == 202
    drain_inbound()
    ev2 = load(str(good.id))
    assert ev2.state == "processed" and ev2.normalized_outcome == "linked_existing"
    with get_sessionmaker()() as s:
        n = len(list(s.scalars(select(Document.id).where(Document.external_reference == ref))))
    assert n == 1


def test_concurrent_replays_only_one_wins(client: TestClient, seeded: None) -> None:
    from concurrent.futures import ThreadPoolExecutor

    ev = dead_lettered(client)
    ops = login(client, INTEGRATIONS)

    def go(_: int) -> int:
        return client.post(
            f"/api/v1/events/{ev.id}/replay", json={"reason": "race"}, headers=ops
        ).status_code

    with ThreadPoolExecutor(4) as pool:
        codes = sorted(pool.map(go, range(4)))
    assert codes == [202, 409, 409, 409]
    assert load(str(ev.id)).replay_count == 1


def test_manual_resolution(client: TestClient, seeded: None) -> None:
    ev = dead_lettered(client)
    ops = login(client, INTEGRATIONS)
    r = client.post(
        f"/api/v1/events/{ev.id}/resolve",
        json={"reason": "partner resent as new event"},
        headers=ops,
    )
    assert r.status_code == 200 and r.json()["state"] == "resolved"
    r = client.post(f"/api/v1/events/{ev.id}/resolve", json={"reason": "again"}, headers=ops)
    assert r.status_code == 409


# --- retention ----------------------------------------------------------------------------


def test_payload_purge_respects_retention_and_keeps_dead_letters(
    client: TestClient, seeded: None
) -> None:
    from intakeflow.core.clock import utcnow
    from intakeflow.integrations.service import purge_payloads

    done = accepted(client, event(event_type="partner.ping"))
    dead = dead_lettered(client)
    drain_inbound()
    with get_sessionmaker().begin() as s:
        s.execute(
            update(InboundEvent)
            .where(InboundEvent.id.in_([done.id, dead.id]))
            .values(received_at=utcnow() - timedelta(days=40))
        )
        purge_payloads(s, utcnow(), 30)
    d, x = load(str(done.id)), load(str(dead.id))
    assert d.payload is None and d.payload_purged_at is not None
    assert x.payload is not None  # still needed for replay
    with get_sessionmaker().begin() as s:
        assert purge_payloads(s, utcnow(), 0) == 0
