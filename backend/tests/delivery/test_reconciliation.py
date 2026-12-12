"""Prompt 11: reconciliation and operational metrics, against the real worker and simulated partner.

Each test builds one discrepancy, runs reconciliation through the API, checks the
finding for that entity, repairs the condition, and runs again to see the finding
clear. Assertions name their own entities: other tests' leftovers share the tenant.
"""

import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text, update

from intakeflow.core.clock import utcnow
from intakeflow.core.config import get_settings
from intakeflow.core.db import get_engine, get_sessionmaker
from intakeflow.delivery import service as dservice
from intakeflow.delivery import worker as dworker
from intakeflow.delivery.models import DeliveryAttempt, DeliveryOperation, OutboxMessage
from intakeflow.identity.models import Tenant
from intakeflow.jobs.models import ProcessingJob
from intakeflow.partner_sim.models import SimClaim, SimIdempotencyRecord
from intakeflow.worker import drain

from ..helpers import ADMIN, GLOBEX, INTAKE, INTEGRATIONS, REVIEWER, login
from ..partner_sim.conftest import PREFIX, auth
from .test_delivery import _granted, approve_claim, deliver, doc, op_for

pytestmark = pytest.mark.usefixtures("delivery_env")


def reconcile(client: TestClient) -> dict[str, Any]:
    """Queue a run through the API, let the reconciliation worker run it, return the detail."""
    h = login(client, INTEGRATIONS)
    r = client.post("/api/v1/operations/reconciliation", headers=h)
    assert r.status_code == 202, r.text
    assert r.json()["run"]["status"] == "queued"
    assert drain("reconciliation") == 1
    detail = client.get(
        f"/api/v1/operations/reconciliation/runs/{r.json()['run']['id']}", headers=h
    )
    assert detail.status_code == 200, detail.text
    return dict(detail.json())


def findings_for(result: dict[str, Any], entity_id: Any) -> list[dict[str, Any]]:
    return [f for f in result["findings"] if f["entity_id"] == str(entity_id)]


def finding(client: TestClient, kind: str, entity_id: Any, resolution: str = "open") -> Any:
    r = client.get(
        "/api/v1/operations/reconciliation/findings",
        params={"kind": kind, "resolution": resolution, "limit": 200},
        headers=login(client, INTEGRATIONS),
    )
    assert r.status_code == 200, r.text
    return next((f for f in r.json()["items"] if f["entity_id"] == str(entity_id)), None)


def acme_id() -> uuid.UUID:
    with get_sessionmaker()() as s:
        t = s.scalar(select(Tenant).where(Tenant.slug == "acme-insurance"))
        assert t is not None
        return t.id


def publish_only() -> None:
    with get_sessionmaker().begin() as s:
        dservice.publish_pending(s, get_settings())


def outbox_for(doc_id: str) -> OutboxMessage:
    with get_sessionmaker()() as s:
        m = s.scalar(select(OutboxMessage).where(OutboxMessage.aggregate_id == uuid.UUID(doc_id)))
        assert m is not None
        return m


# --- the safe rule ----------------------------------------------------------------------


def test_delivered_with_matching_receipt_becomes_reconciled_and_reruns_are_safe(
    client: TestClient, sim_client: TestClient
) -> None:
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "delivered"
    first = reconcile(client)
    assert first["run"]["status"] == "completed"
    assert first["run"]["stats"]["receipts"] == "checked"
    assert op_for(doc_id).state == "reconciled"
    assert doc(client, doc_id)["delivery_state"] == "reconciled"
    assert findings_for(first, op.id) == []

    requests_before = sim_client.get(f"{PREFIX}/_status", headers=auth()).json()["requests_total"]
    with get_sessionmaker()() as s:
        ops_before = s.scalar(select(func.count()).select_from(DeliveryOperation))
        attempts_before = s.scalar(select(func.count()).select_from(DeliveryAttempt))
    second = reconcile(client)
    third = reconcile(client)
    for run in (second, third):
        assert run["run"]["stats"]["new_findings"] == 0
        assert run["run"]["stats"]["reconciled_operations"] == 0
    with get_sessionmaker()() as s:
        assert s.scalar(select(func.count()).select_from(DeliveryOperation)) == ops_before
        assert s.scalar(select(func.count()).select_from(DeliveryAttempt)) == attempts_before
    # reconciliation reads receipts; it never submits a claim
    assert (
        sim_client.get(f"{PREFIX}/_status", headers=auth()).json()["requests_total"]
        == requests_before
    )
    assert op_for(doc_id).state == "reconciled"


# --- missing or unpublished outbox -------------------------------------------------------


def test_approval_without_outbox_entry_is_reported(client: TestClient) -> None:
    doc_id = approve_claim(client)
    with get_sessionmaker().begin() as s:
        s.execute(delete(OutboxMessage).where(OutboxMessage.aggregate_id == uuid.UUID(doc_id)))
    result = reconcile(client)
    (f,) = findings_for(result, doc_id)
    assert (f["kind"], f["severity"], f["entity_type"]) == ("missing_outbox", "error", "document")
    assert f["evidence"]["decision_id"] and "do not replay" in f["recommended_action"]
    # rerun: the same finding is seen again, not duplicated
    again = reconcile(client)
    (f2,) = findings_for(again, doc_id)
    assert f2["id"] == f["id"] and f2["seen_count"] == 2


def test_unpublished_outbox_is_reported_then_cleared_after_the_relay_runs(
    client: TestClient,
) -> None:
    doc_id = approve_claim(client)
    msg = outbox_for(doc_id)
    fresh = reconcile(client)
    assert findings_for(fresh, msg.id) == []  # within the grace period: not a finding
    with get_sessionmaker().begin() as s:
        s.execute(
            update(OutboxMessage)
            .where(OutboxMessage.id == msg.id)
            .values(created_at=utcnow() - timedelta(hours=1))
        )
    (f,) = findings_for(reconcile(client), msg.id)
    assert f["kind"] == "outbox_not_published" and f["document_id"] == doc_id
    assert deliver(doc_id).state == "delivered"
    reconcile(client)
    assert finding(client, "outbox_not_published", msg.id) is None
    cleared = finding(client, "outbox_not_published", msg.id, "cleared")
    assert cleared is not None and cleared["resolved_at"]
    assert finding(client, "outbox_not_published", msg.id, "all")["id"] == cleared["id"]
    assert op_for(doc_id).state == "reconciled"


# --- interrupted delivery and stuck work ------------------------------------------------


def test_interrupted_delivery_with_expired_lease_is_reported_and_recovered(
    client: TestClient, sim_client: TestClient
) -> None:
    doc_id = approve_claim(client)
    publish_only()
    with get_sessionmaker().begin() as s:
        claimed = dworker.claim(s, "worker-that-dies", get_settings())
        assert claimed is not None and claimed.op_id == op_for(doc_id).id
    # the worker dies before sending; its lease runs out
    with get_sessionmaker().begin() as s:
        s.execute(
            update(DeliveryOperation)
            .where(DeliveryOperation.id == claimed.op_id)
            .values(lease_expires_at=utcnow() - timedelta(seconds=5))
        )
    (f,) = findings_for(reconcile(client), claimed.op_id)
    assert f["kind"] == "expired_delivery_lease"
    assert f["evidence"]["lease_owner"] == "worker-that-dies"
    assert op_for(doc_id).state == "in_flight"  # reconciliation does not resend

    op = deliver(doc_id)
    assert op.state == "delivered"
    outcomes = [
        a.outcome
        for a in dworker_attempts(op.id)  # the lost attempt is closed, then a new one succeeds
    ]
    assert outcomes[-1] == "success" and len(outcomes) == 2
    st = sim_client.get(
        f"{PREFIX}/_status", params={"idempotency_key": op.idempotency_key}, headers=auth()
    ).json()
    assert st["claims_total"] == 1
    reconcile(client)
    assert finding(client, "expired_delivery_lease", op.id) is None
    assert op_for(doc_id).state == "reconciled"


def dworker_attempts(op_id: uuid.UUID) -> list[DeliveryAttempt]:
    with get_sessionmaker()() as s:
        return list(
            s.scalars(
                select(DeliveryAttempt)
                .where(DeliveryAttempt.operation_id == op_id)
                .order_by(DeliveryAttempt.attempt_number)
            )
        )


def test_due_delivery_not_picked_up_is_reported_as_stuck(client: TestClient) -> None:
    doc_id = approve_claim(client)
    publish_only()
    op = op_for(doc_id)
    assert op.state == "ready"
    with get_sessionmaker().begin() as s:
        s.execute(
            update(DeliveryOperation)
            .where(DeliveryOperation.id == op.id)
            .values(next_attempt_at=utcnow() - timedelta(hours=1))
        )
    (f,) = findings_for(reconcile(client), op.id)
    assert (f["kind"], f["evidence"]["state"]) == ("stuck_delivery", "ready")
    assert deliver(doc_id).state == "delivered"
    reconcile(client)
    assert finding(client, "stuck_delivery", op.id) is None


@pytest.fixture
def orphan_jobs() -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    tenant = acme_id()
    now = utcnow()
    stale = ProcessingJob(
        tenant_id=tenant,
        queue="reconcile-test",
        kind="noop",
        payload={},
        max_attempts=3,
        status="queued",
        run_after=now - timedelta(hours=2),
    )
    leased = ProcessingJob(
        tenant_id=tenant,
        queue="reconcile-test",
        kind="noop",
        payload={},
        max_attempts=3,
        status="leased",
        lease_owner="gone-worker",
        lease_expires_at=now - timedelta(minutes=1),
        claim_token=7,
    )
    with get_sessionmaker().begin() as s:
        s.add_all([stale, leased])
    yield stale.id, leased.id
    with get_sessionmaker().begin() as s:
        s.execute(delete(ProcessingJob).where(ProcessingJob.id.in_((stale.id, leased.id))))


def test_stale_jobs_and_expired_job_leases_are_reported_then_cleared(
    client: TestClient, orphan_jobs: tuple[uuid.UUID, uuid.UUID]
) -> None:
    stale_id, leased_id = orphan_jobs
    result = reconcile(client)
    (stale,) = findings_for(result, stale_id)
    (leased,) = findings_for(result, leased_id)
    assert stale["kind"] == "stale_job" and stale["evidence"]["queue"] == "reconcile-test"
    assert leased["kind"] == "expired_job_lease"
    assert leased["evidence"]["lease_owner"] == "gone-worker"
    with get_sessionmaker().begin() as s:
        s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id.in_(orphan_jobs))
            .values(status="succeeded", finished_at=utcnow())
        )
    again = reconcile(client)
    assert findings_for(again, stale_id) == [] and findings_for(again, leased_id) == []
    assert finding(client, "stale_job", stale_id, "cleared") is not None
    assert finding(client, "expired_job_lease", leased_id, "cleared") is not None


# --- inconsistent receipts ---------------------------------------------------------------


def test_local_success_without_partner_receipt_is_an_error_finding(client: TestClient) -> None:
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "delivered"
    # the partner loses the record (simulated by deleting it from the partner's own tables)
    with get_sessionmaker().begin() as s:
        s.execute(
            delete(SimIdempotencyRecord).where(
                SimIdempotencyRecord.idempotency_key == op.idempotency_key
            )
        )
        s.execute(delete(SimClaim).where(SimClaim.idempotency_key == op.idempotency_key))
    (f,) = findings_for(reconcile(client), op.id)
    assert (f["kind"], f["severity"]) == ("local_success_without_receipt", "error")
    assert f["evidence"]["receipt_reference"] == op.receipt_reference
    assert "before any re-send" in f["recommended_action"]
    assert op_for(doc_id).state == "delivered"  # not reconciled, not re-sent


def test_partner_accepted_but_local_dead_letter_is_reported_and_replay_fixes_it(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    scenario: Any,
    sim_client: TestClient,
) -> None:
    monkeypatch.setenv("INTAKEFLOW_DELIVERY_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    scenario(mode="commit_then_timeout", fail_count=1, delay_ms=2500)
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "dead_lettered"  # outcome unknown, no attempts left
    (f,) = findings_for(reconcile(client), op.id)
    assert (f["kind"], f["evidence"]["local_state"]) == (
        "receiver_accepted_missing_local",
        "dead_lettered",
    )
    assert f["evidence"]["partner_claim_number"].startswith("SIM-")
    assert "replay is safe" in f["recommended_action"].lower()

    r = client.post(
        f"/api/v1/deliveries/{op.id}/replay",
        json={"reason": "partner holds the claim per reconciliation"},
        headers=login(client, INTEGRATIONS),
    )
    assert r.status_code == 202, r.text
    replayed = deliver(doc_id)
    assert replayed.state == "delivered"
    assert replayed.receipt_reference == f["evidence"]["partner_claim_number"]
    st = sim_client.get(
        f"{PREFIX}/_status", params={"idempotency_key": op.idempotency_key}, headers=auth()
    ).json()
    assert st["claims_total"] == 1
    reconcile(client)
    assert finding(client, "receiver_accepted_missing_local", op.id) is None
    assert op_for(doc_id).state == "reconciled"


def test_duplicate_business_operation_at_partner_is_reported(
    client: TestClient, sim_client: TestClient
) -> None:
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    # a second operation (another key) delivered the same document instance
    r = sim_client.post(
        f"{PREFIX}/claims",
        json=op.payload,
        headers={**auth(), "Idempotency-Key": f"manual-{uuid.uuid4().hex}"},
    )
    assert r.status_code == 201, r.text
    result = reconcile(client)
    (f,) = [x for x in findings_for(result, doc_id) if x["kind"] == "duplicate_business_operation"]
    assert f["severity"] == "error"
    assert f["evidence"]["external_document_id"] == op.payload["external_document_id"]
    again = reconcile(client)
    (f2,) = [x for x in findings_for(again, doc_id) if x["kind"] == "duplicate_business_operation"]
    assert f2["id"] == f["id"] and f2["seen_count"] == 2


def test_auto_resolved_when_the_receipt_appears(client: TestClient) -> None:
    """A missing-receipt finding is auto-resolved when the safe rule later reconciles it."""
    from intakeflow.audit.service import Actor
    from intakeflow.operations.models import ReconciliationFinding
    from intakeflow.operations.reconcile import run_reconciliation

    class Receipts:
        def __init__(self) -> None:
            self.keys: set[str] = set()

        def lookup(self, key: str) -> dict[str, Any] | None:
            return {"claim_number": "SIM-TEST"} if key in self.keys else None

        def duplicate_external_ids(self) -> list[str]:
            return []

    tenant = acme_id()
    actor = Actor.system(tenant)
    op = deliver(approve_claim(client))
    assert op.state == "delivered"
    receipts = Receipts()
    with get_sessionmaker().begin() as s:
        o = s.get(DeliveryOperation, op.id)
        assert o is not None
        o.state = "delivered"  # back to delivered with no receipt visible
        run_reconciliation(s, tenant, get_settings(), actor, source=receipts)
        f = s.scalar(
            select(ReconciliationFinding).where(
                ReconciliationFinding.entity_id == op.id,
                ReconciliationFinding.kind == "local_success_without_receipt",
            )
        )
        assert f is not None and f.resolution == "open"
    receipts.keys.add(op.idempotency_key)
    with get_sessionmaker().begin() as s:
        run_reconciliation(s, tenant, get_settings(), actor, source=receipts)
        f = s.scalar(
            select(ReconciliationFinding).where(
                ReconciliationFinding.entity_id == op.id,
                ReconciliationFinding.kind == "local_success_without_receipt",
            )
        )
        assert f is not None and f.resolution == "auto_resolved"
        assert s.get(DeliveryOperation, op.id).state == "reconciled"  # type: ignore[union-attr]


# --- runs, permissions, concurrency -----------------------------------------------------


def test_runs_are_listed_with_findings_and_tenant_scoped(client: TestClient) -> None:
    result = reconcile(client)
    h = login(client, INTEGRATIONS)
    runs = client.get("/api/v1/operations/reconciliation/runs", headers=h).json()["items"]
    assert runs[0]["id"] == result["run"]["id"]
    detail = client.get(f"/api/v1/operations/reconciliation/runs/{runs[0]['id']}", headers=h)
    assert detail.status_code == 200
    assert detail.json()["run"]["stats"]["findings"] == len(detail.json()["findings"])
    with _granted(GLOBEX, "globex-claims", "integration_operator"):
        other = login(client, GLOBEX, "globex-claims")
        assert (
            client.get(
                f"/api/v1/operations/reconciliation/runs/{runs[0]['id']}", headers=other
            ).status_code
            == 404
        )
        listed = client.get("/api/v1/operations/reconciliation/runs", headers=other).json()
        assert result["run"]["id"] not in {r["id"] for r in listed["items"]}
        theirs = client.get("/api/v1/operations/reconciliation/findings", headers=other).json()[
            "items"
        ]
        assert not {f["id"] for f in theirs} & {f["id"] for f in result["findings"]}


def test_reconciliation_needs_operations_reconcile(client: TestClient) -> None:
    for who in (ADMIN, INTAKE, REVIEWER):
        r = client.post("/api/v1/operations/reconciliation", headers=login(client, who))
        assert r.status_code == 403, who
    # read access is enough to see results
    assert (
        client.get(
            "/api/v1/operations/reconciliation/findings", headers=login(client, INTAKE)
        ).status_code
        == 200
    )
    assert (
        client.get("/api/v1/operations/metrics", headers=login(client, REVIEWER)).status_code == 403
    )


def test_only_one_run_is_queued_or_running_at_a_time(client: TestClient) -> None:
    h = login(client, INTEGRATIONS)
    first = client.post("/api/v1/operations/reconciliation", headers=h)
    assert first.status_code == 202
    second = client.post("/api/v1/operations/reconciliation", headers=h)
    assert second.status_code == 409 and second.json()["code"] == "reconciliation_running"
    assert second.json()["run_id"] == first.json()["run"]["id"]
    assert drain("reconciliation") == 1
    # another process holding the tenant's reconciliation lock also blocks a new request
    tenant = acme_id()
    with get_engine().connect() as conn, conn.begin():
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('reconciliation:' || :t))"),
            {"t": str(tenant)},
        )
        r = client.post("/api/v1/operations/reconciliation", headers=h)
        assert r.status_code == 409 and r.json()["code"] == "reconciliation_running"
    assert reconcile(client)["run"]["status"] == "completed"


def test_failed_run_is_recorded_and_does_not_block_the_next(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from intakeflow.operations import reconcile as rec

    def boom(c: Any) -> None:
        raise RuntimeError("simulated reconciliation bug")

    real = rec._stuck_and_expired
    monkeypatch.setattr(rec, "_stuck_and_expired", boom)
    h = login(client, INTEGRATIONS)
    r = client.post("/api/v1/operations/reconciliation", headers=h)
    drain("reconciliation")
    run = client.get(f"/api/v1/operations/reconciliation/runs/{r.json()['run']['id']}", headers=h)
    assert run.json()["run"]["status"] == "failed"
    assert run.json()["run"]["stats"] == {"error_type": "RuntimeError"}
    monkeypatch.setattr(rec, "_stuck_and_expired", real)
    assert reconcile(client)["run"]["status"] == "completed"


def test_reconciliation_run_is_audited(client: TestClient) -> None:
    result = reconcile(client)
    entries = client.get(
        "/api/v1/audit-events",
        params={"entity_id": result["run"]["id"]},
        headers=login(client, ADMIN),
    ).json()["items"]
    assert sorted(e["action"] for e in entries) == [
        "operations.reconciliation_requested",
        "operations.reconciliation_run",
    ]


# --- metrics ----------------------------------------------------------------------------


def test_metrics_reflect_real_deliveries_with_definitions(client: TestClient) -> None:
    doc_id = approve_claim(client)
    assert deliver(doc_id).state == "delivered"
    h = login(client, INTEGRATIONS)
    m = client.get("/api/v1/operations/metrics", params={"window": "1h"}, headers=h).json()
    assert m["window"] == "1h"
    d = m["deliveries"]
    for key in ("pending", "retry_scheduled", "dead_lettered", "delivered", "delivered_in_window"):
        assert d[key]["definition"] and isinstance(d[key]["value"], int)
    assert d["delivered_in_window"]["value"] >= 1
    lat = m["latency_ms"]
    assert lat["delivery_attempt"]["samples"] >= 1 and lat["delivery_attempt"]["p50"] is not None
    assert lat["end_to_end"]["p95"] >= lat["end_to_end"]["p50"]
    assert m["retry_distribution"]["histogram"].get("1", 0) >= 1
    (p,) = [x for x in m["partners"]["items"] if x["partner"] == "northwind-claims-system"]
    assert p["attempts"] >= p["success"] >= 1
    assert 0 <= p["availability"] <= 1
    assert {q["queue"] for q in m["queues"]["due"]} >= {"delivery_operations"}
    assert m["webhooks"]["failed"]["definition"]
    assert (
        client.get("/api/v1/operations/metrics", params={"window": "2d"}, headers=h).status_code
        == 422
    )


def test_metrics_count_rate_limits_and_server_errors(client: TestClient, scenario: Any) -> None:
    h = login(client, INTEGRATIONS)

    def partner() -> dict[str, Any]:
        m = client.get("/api/v1/operations/metrics", params={"window": "1h"}, headers=h).json()
        return next(x for x in m["partners"]["items"] if x["partner"] == "northwind-claims-system")

    before = partner()
    scenario(mode="rate_limited", fail_count=1, retry_after_s=0)
    assert deliver(approve_claim(client)).state == "delivered"
    scenario(mode="server_error", fail_count=1)
    assert deliver(approve_claim(client)).state == "delivered"
    after = partner()
    assert after["http_429"] == before["http_429"] + 1
    assert after["http_5xx"] == before["http_5xx"] + 1
    assert after["attempts"] == before["attempts"] + 4
    assert after["availability"] < 1
