"""Partner-side idempotency: one business effect per key, original response on repeats."""

from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi.testclient import TestClient

from .conftest import PREFIX, auth, claim, status

URL = f"{PREFIX}/claims"


def test_repeat_with_same_key_and_body_returns_original_response(sim: TestClient) -> None:
    h = {**auth(), "Idempotency-Key": "key-dup-0001"}
    first = sim.post(URL, json=claim(), headers=h)
    second = sim.post(URL, json=claim(), headers=h)
    third = sim.post(URL, json=claim(), headers=h)
    assert first.status_code == second.status_code == third.status_code == 201
    assert first.json() == second.json() == third.json()
    assert second.headers["Idempotent-Replayed"] == "true"
    s = status(sim)
    assert s["claims_total"] == 1
    assert s["requests_by_outcome"] == {"accepted": 1, "replayed": 2}


def test_key_order_and_whitespace_do_not_change_the_request_hash(sim: TestClient) -> None:
    h = {**auth(), "Idempotency-Key": "key-dup-0002", "Content-Type": "application/json"}
    body = claim()
    assert sim.post(URL, json=body, headers=h).status_code == 201
    import json

    reordered = json.dumps(dict(reversed(list(body.items()))), indent=2)
    r = sim.post(URL, content=reordered.encode(), headers=h)
    assert r.status_code == 201
    assert r.headers["Idempotent-Replayed"] == "true"


def test_same_key_with_different_body_is_409_and_creates_nothing(sim: TestClient) -> None:
    h = {**auth(), "Idempotency-Key": "key-dup-0003"}
    original = sim.post(URL, json=claim(), headers=h)
    r = sim.post(URL, json=claim(claim_amount="9999.00"), headers=h)
    assert r.status_code == 409
    assert r.json()["code"] == "idempotency_key_reused"
    assert "9999" not in r.text
    s = status(sim)
    assert s["claims_total"] == 1
    assert s["requests_by_outcome"] == {"accepted": 1, "conflict": 1}
    # The stored outcome is untouched.
    again = sim.post(URL, json=claim(), headers=h)
    assert again.json() == original.json()


def test_different_keys_for_same_document_create_two_claims_and_are_reported(
    sim: TestClient,
) -> None:
    """The partner is a real third party: without the same key it cannot know it's a repeat.
    `_status` exposes the duplicate so reconciliation can detect it."""
    for key in ("key-dup-0004-a", "key-dup-0004-b"):
        assert sim.post(URL, json=claim(), headers={**auth(), "Idempotency-Key": key}).status_code
    s = status(sim)
    assert s["claims_total"] == 2
    assert s["duplicate_external_document_ids"] == ["doc-0001"]


def test_status_filters_by_key_and_document(sim: TestClient) -> None:
    sim.post(URL, json=claim(), headers={**auth(), "Idempotency-Key": "key-filter-a"})
    sim.post(
        URL,
        json=claim(external_document_id="doc-0002"),
        headers={**auth(), "Idempotency-Key": "key-filter-b"},
    )
    sim.post(URL, json=claim(), headers={**auth(), "Idempotency-Key": "key-filter-a"})
    by_key = status(sim, idempotency_key="key-filter-a")
    assert by_key["claims_total"] == 1
    assert by_key["requests_by_outcome"] == {"accepted": 1, "replayed": 1}
    by_doc = status(sim, external_document_id="doc-0002")
    assert [r["idempotency_key"] for r in by_doc["receipts"]] == ["key-filter-b"]


def test_concurrent_requests_with_same_key_create_exactly_one_claim(live_url: str) -> None:
    h = {**auth(), "Idempotency-Key": "key-race-0001"}

    def send(_: int) -> httpx.Response:
        return httpx.post(f"{live_url}/claims", json=claim(), headers=h, timeout=15)

    with ThreadPoolExecutor(max_workers=12) as pool:
        responses = list(pool.map(send, range(12)))
    assert {r.status_code for r in responses} == {201}
    assert len({r.json()["claim_number"] for r in responses}) == 1
    assert sum(1 for r in responses if "Idempotent-Replayed" not in r.headers) == 1
    with httpx.Client() as c:
        s = status(c, base=live_url)
    assert s["claims_total"] == 1
    assert s["requests_by_outcome"] == {"accepted": 1, "replayed": 11}
