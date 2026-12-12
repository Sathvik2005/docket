"""Prompt 09/10 delivery behaviour, end to end: approval → outbox → worker → simulated partner."""

import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from intakeflow import synthetic
from intakeflow.core.clock import utcnow
from intakeflow.core.config import get_settings
from intakeflow.core.db import get_sessionmaker
from intakeflow.delivery import worker as dworker
from intakeflow.delivery.models import DeliveryAttempt, DeliveryOperation
from intakeflow.partner_sim.schemas import ClaimSubmission
from intakeflow.worker import drain

from ..helpers import ADMIN, GLOBEX, INTAKE, INTEGRATIONS, REVIEWER, login
from ..partner_sim.conftest import status

pytestmark = pytest.mark.usefixtures("delivery_env")
Scenario = Callable[..., dict[str, Any]]


def _ref() -> str:
    return f"CLM-2026-{uuid.uuid4().int % 1_000_000:06d}"


def approve_claim(client: TestClient, **kw: str) -> str:
    kw.setdefault("claim_reference", _ref())
    r = client.post(
        "/api/v1/documents",
        files={
            "file": (
                "c.pdf",
                synthetic.text_pdf(synthetic.claim_form_pages(**kw)),
                "application/pdf",
            )
        },
        headers=login(client, INTAKE),
    )
    doc_id = str(r.json()["id"])
    drain("processing")
    h = login(client, REVIEWER)
    task = next(
        t
        for t in client.get("/api/v1/reviews", params={"limit": 200}, headers=h).json()["items"]
        if t["document_id"] == doc_id
    )
    claimed = client.post(
        f"/api/v1/reviews/{task['id']}/claim", json={"expected_version": task["version"]}, headers=h
    ).json()
    r = client.post(
        f"/api/v1/reviews/{task['id']}/decision",
        json={"decision": "approve", "expected_version": claimed["task"]["version"]},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return doc_id


def op_for(doc_id: str) -> DeliveryOperation:
    with get_sessionmaker()() as s:
        op = s.scalar(
            select(DeliveryOperation)
            .where(DeliveryOperation.document_id == uuid.UUID(doc_id))
            .order_by(DeliveryOperation.created_at.desc(), DeliveryOperation.id)
            .limit(1)
        )
        assert op is not None
        return op


def attempts(op_id: uuid.UUID) -> list[DeliveryAttempt]:
    with get_sessionmaker()() as s:
        return list(
            s.scalars(
                select(DeliveryAttempt)
                .where(DeliveryAttempt.operation_id == op_id)
                .order_by(DeliveryAttempt.attempt_number)
            )
        )


def deliver(
    doc_id: str, until: tuple[str, ...] = ("delivered", "dead_lettered"), wait_s: float = 8
) -> DeliveryOperation:
    deadline = time.monotonic() + wait_s
    drain("delivery")
    while True:
        op = op_for(doc_id)
        if op.state in until or time.monotonic() > deadline:
            return op
        time.sleep(0.02)
        drain("delivery")


def doc(client: TestClient, doc_id: str) -> dict[str, Any]:
    return dict(client.get(f"/api/v1/documents/{doc_id}", headers=login(client, INTAKE)).json())


def sim_status(sim_client: TestClient, **params: Any) -> Any:
    return status(sim_client, **params)


# --- 1. approved and delivered ---------------------------------------------------------


def test_approved_claim_is_delivered_with_exact_contract(
    client: TestClient, sim_client: TestClient
) -> None:
    doc_id = approve_claim(client)
    assert doc(client, doc_id)["status"] == "ready_for_delivery"
    op = deliver(doc_id)
    assert (
        op.state == "delivered" and op.receipt_reference and op.receipt_reference.startswith("SIM-")
    )
    # the payload is exactly the partner contract (extra fields would be a 422 there)
    assert set(op.payload) == set(ClaimSubmission.model_fields)
    ClaimSubmission.model_validate(op.payload)
    assert (
        op.payload["claim_amount"] == "1274.40"
        and op.payload["source_document_type"] == "claim_form"
    )
    st = sim_status(sim_client, idempotency_key=op.idempotency_key)
    assert st["claims_total"] == 1
    assert st["receipts"][0]["correlation_id"] == op.correlation_id
    assert doc(client, doc_id)["status"] == "delivered"
    (a,) = attempts(op.id)
    assert (a.outcome, a.status_code, a.request_sent) == ("success", 201, True)


def test_idempotency_key_is_stable_per_business_operation(client: TestClient) -> None:
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    from intakeflow.delivery.service import OP_SUBMIT_CLAIM, idempotency_key

    assert op.idempotency_key == idempotency_key(
        op.tenant_id, op.partner_id, OP_SUBMIT_CLAIM, op.document_id, str(op.result_id)
    )


# --- 2. 429 with Retry-After ----------------------------------------------------------


def test_rate_limited_honours_retry_after_within_the_cap(
    client: TestClient, scenario: Scenario, sim_client: TestClient
) -> None:
    scenario(mode="rate_limited", fail_count=1, retry_after_s=30)
    doc_id = approve_claim(client)
    drain("delivery")
    op = op_for(doc_id)
    assert op.state == "retry_scheduled" and op.last_status_code == 429
    (a,) = attempts(op.id)
    assert a.outcome == "rate_limited" and a.retry_after_s == 30
    # Retry-After 30 s is capped at INTAKEFLOW_DELIVERY_RETRY_AFTER_CAP_S (0.05 s in tests)
    assert op.next_attempt_at - a.finished_at <= timedelta(seconds=0.1)  # type: ignore[operator]
    op = deliver(doc_id)
    assert op.state == "delivered"
    assert sim_status(sim_client, idempotency_key=op.idempotency_key)["claims_total"] == 1


# --- 3. 500 twice, then success -------------------------------------------------------


def test_server_errors_are_retried_with_backoff_then_succeed(
    client: TestClient, scenario: Scenario, sim_client: TestClient
) -> None:
    scenario(mode="server_error", fail_count=2, status_code=500)
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "delivered"
    assert [a.outcome for a in attempts(op.id)] == ["transient", "transient", "success"]
    assert sim_status(sim_client, idempotency_key=op.idempotency_key)["claims_total"] == 1


# --- 4. partner commits, response times out --------------------------------------------


def test_commit_then_timeout_is_unknown_and_the_retry_creates_no_duplicate(
    client: TestClient, scenario: Scenario, sim_client: TestClient
) -> None:
    scenario(mode="commit_then_timeout", fail_count=1, delay_ms=2500)
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "delivered"
    outcomes = [(a.outcome, a.request_sent) for a in attempts(op.id)]
    assert outcomes == [("unknown", True), ("success", True)]
    st = sim_status(sim_client, idempotency_key=op.idempotency_key)
    assert st["claims_total"] == 1
    assert st["requests_by_outcome"].get("replayed") == 1


def test_invalid_response_after_commit_is_retried_without_duplicate(
    client: TestClient, scenario: Scenario, sim_client: TestClient
) -> None:
    scenario(mode="invalid_response", fail_count=1)
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "delivered"
    assert attempts(op.id)[0].error_code == "unparseable_receipt"
    assert sim_status(sim_client, idempotency_key=op.idempotency_key)["claims_total"] == 1


def test_connection_reset_is_retried(
    client: TestClient, scenario: Scenario, sim_client: TestClient
) -> None:
    scenario(mode="connection_reset", fail_count=1)
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "delivered"
    first = attempts(op.id)[0]
    assert first.outcome == "unknown" and first.status_code is None
    assert sim_status(sim_client, idempotency_key=op.idempotency_key)["claims_total"] == 1


def test_unreachable_partner_is_transient_and_not_sent(client: TestClient) -> None:
    with get_sessionmaker().begin() as s:
        from intakeflow.integrations.models import Partner

        s.execute(
            update(Partner)
            .where(Partner.slug == "northwind-claims-system")
            .values(base_url="http://127.0.0.1:9/sim/partner")
        )
    doc_id = approve_claim(client)
    drain("delivery")
    op = op_for(doc_id)
    first = attempts(op.id)[0]
    assert first.outcome == "transient" and first.request_sent is False


# --- 6. retries exhausted → dead letter; auth failure ----------------------------------


def test_retries_exhausted_go_to_the_dead_letter_queue(
    client: TestClient, scenario: Scenario
) -> None:
    scenario(mode="outage", retry_after_s=0)
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "dead_lettered" and op.last_error_code == "retries_exhausted"
    assert len(attempts(op.id)) == get_settings().delivery_max_attempts == 4
    assert doc(client, doc_id)["status"] == "failed"
    r = client.get(
        "/api/v1/deliveries", params={"state": "dead_lettered"}, headers=login(client, INTEGRATIONS)
    )
    assert str(op.id) in {o["id"] for o in r.json()["items"]}


def test_auth_failure_is_not_retried(client: TestClient, scenario: Scenario) -> None:
    scenario(mode="auth_failure")
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "dead_lettered" and op.last_error_category == "auth"
    assert len(attempts(op.id)) == 1


# --- 7. operator replay ----------------------------------------------------------------


def test_operator_replay_reuses_the_key_and_is_permission_checked(
    client: TestClient, scenario: Scenario, sim_client: TestClient
) -> None:
    scenario(mode="outage", retry_after_s=0)
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    assert op.state == "dead_lettered"
    scenario(mode="success")

    url = f"/api/v1/deliveries/{op.id}/replay"
    assert (
        client.post(
            url, json={"reason": "outage over"}, headers=login(client, REVIEWER)
        ).status_code
        == 403
    )
    assert (
        client.post(url, json={"reason": "outage over"}, headers=login(client, ADMIN)).status_code
        == 403
    )
    h = {**login(client, INTEGRATIONS), "Idempotency-Key": "replay-" + uuid.uuid4().hex}
    r = client.post(url, json={"reason": "partner outage over"}, headers=h)
    assert r.status_code == 202 and r.json()["replayed"] is False
    again = client.post(url, json={"reason": "partner outage over"}, headers=h)
    assert again.status_code == 202 and again.json()["replayed"] is True

    done = deliver(doc_id)
    assert done.state == "delivered" and done.idempotency_key == op.idempotency_key
    assert done.replay_count == 1
    assert sim_status(sim_client, idempotency_key=op.idempotency_key)["claims_total"] == 1
    # attempt numbers continue across the replay; history is kept
    assert [a.attempt_number for a in attempts(op.id)] == [1, 2, 3, 4, 5]
    r = client.post(url, json={"reason": "again"}, headers=login(client, INTEGRATIONS))
    assert r.status_code == 409 and r.json()["code"] == "not_replayable"
    events = client.get(
        "/api/v1/audit-events", params={"action": "delivery.replayed"}, headers=login(client, ADMIN)
    ).json()["items"]
    assert any(e["entity_id"] == str(op.id) for e in events)


# --- 8. stale worker -------------------------------------------------------------------


def test_stale_worker_cannot_overwrite_a_newer_claim(client: TestClient) -> None:
    doc_id = approve_claim(client)
    settings = get_settings()
    sessions = get_sessionmaker()
    with sessions.begin() as s:
        from intakeflow.delivery.service import publish_pending

        publish_pending(s, settings)
    with sessions.begin() as s:
        stale = dworker.claim(s, "worker-a", settings)
    assert stale is not None
    with sessions.begin() as s:  # worker A "hangs" past its lease
        s.execute(
            update(DeliveryOperation)
            .where(DeliveryOperation.id == stale.op_id)
            .values(lease_expires_at=utcnow() - timedelta(seconds=1))
        )
    with sessions.begin() as s:
        fresh = dworker.claim(s, "worker-b", settings)
    assert fresh is not None and fresh.op_id == stale.op_id and fresh.token == stale.token + 1
    outcome, ms = dworker.send(fresh, settings)
    with sessions.begin() as s:
        assert dworker.finish(s, fresh, outcome, ms, settings) == "delivered"
    late = dworker.Outcome("permanent", 422, True, "http_422")
    with sessions.begin() as s:
        assert dworker.finish(s, stale, late, 5, settings) == "stale"
    op = op_for(doc_id)
    assert op.state == "delivered"
    outcomes = [a.outcome for a in attempts(op.id)]
    assert outcomes == ["stale", "success"]  # A was abandoned at re-claim, then marked stale


# --- 9. unavailable until the retry-age limit ------------------------------------------


def test_outage_longer_than_the_max_age_dead_letters(
    client: TestClient, scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INTAKEFLOW_DELIVERY_MAX_AGE_S", "1")
    monkeypatch.setenv("INTAKEFLOW_DELIVERY_MAX_ATTEMPTS", "50")
    monkeypatch.setenv("INTAKEFLOW_DELIVERY_RETRY_AFTER_CAP_S", "0.3")
    get_settings.cache_clear()
    scenario(mode="outage", retry_after_s=1)
    doc_id = approve_claim(client)
    op = deliver(doc_id, wait_s=10)
    assert op.state == "dead_lettered" and op.last_error_code == "max_age_exceeded"
    assert 1 < len(attempts(op.id)) < 50


# --- invariant 1: never deliver what is no longer approved -----------------------------


def test_document_that_lost_its_approval_is_never_sent(
    client: TestClient, scenario: Scenario, sim_client: TestClient
) -> None:
    scenario(mode="outage", retry_after_s=30)  # retry later (capped), partner still down
    doc_id = approve_claim(client)
    drain("delivery")
    op = op_for(doc_id)
    assert op.state == "retry_scheduled"
    scenario(mode="success")
    r = client.post(
        f"/api/v1/documents/{doc_id}/process",
        json={"reason": "rerun"},
        headers=login(client, INTAKE),
    )
    assert r.status_code == 202
    drain("processing")  # the new result needs review again: approval no longer current
    op = deliver(doc_id, until=("cancelled", "delivered"))
    assert op.state == "cancelled" and op.last_error_code == "document_not_approved"
    assert sim_status(sim_client, idempotency_key=op.idempotency_key)["claims_total"] == 0


@contextmanager
def _granted(email: str, tenant: str, role: str) -> Iterator[None]:
    from intakeflow.identity.models import Role, Tenant, User, UserRole

    with get_sessionmaker().begin() as s:
        t = s.scalar(select(Tenant).where(Tenant.slug == tenant))
        assert t is not None
        u = s.scalar(select(User).where(User.tenant_id == t.id, User.email == email))
        r = s.scalar(select(Role).where(Role.name == role))
        assert u is not None and r is not None
        key = (u.id, r.id)
        s.add(UserRole(user_id=u.id, role_id=r.id))
    try:
        yield
    finally:
        with get_sessionmaker().begin() as s:
            row = s.get(UserRole, key)
            if row is not None:
                s.delete(row)


# --- API --------------------------------------------------------------------------------


def test_delivery_detail_and_tenant_isolation(client: TestClient) -> None:
    doc_id = approve_claim(client)
    op = deliver(doc_id)
    r = client.get(f"/api/v1/deliveries/{op.id}", headers=login(client, INTEGRATIONS))
    assert r.status_code == 200
    body = r.json()
    assert body["operation"]["state"] == "delivered" and body["replay"]["eligible"] is False
    assert body["attempts"][0]["status_code"] == 201
    with _granted(GLOBEX, "globex-claims", "integration_operator"):
        other = login(client, GLOBEX, "globex-claims")
        assert client.get(f"/api/v1/deliveries/{op.id}", headers=other).status_code == 404
        listed = client.get("/api/v1/deliveries", headers=other).json()["items"]
        assert str(op.id) not in {o["id"] for o in listed}
    assert client.get("/api/v1/deliveries", headers=login(client, REVIEWER)).status_code == 403


def test_demo_proxy_keeps_the_partner_token_server_side(client: TestClient) -> None:
    r = client.get("/api/v1/demo/partner-status", headers=login(client, ADMIN))
    assert r.status_code == 200 and "claims_total" in r.json()
    r = client.put(
        "/api/v1/demo/partner-scenario",
        json={"mode": "server_error", "fail_count": 1},
        headers=login(client, ADMIN),
    )
    assert r.status_code == 200
    assert (
        client.get("/api/v1/demo/partner-status", headers=login(client, REVIEWER)).status_code
        == 403
    )
