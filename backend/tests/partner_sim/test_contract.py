"""POST/GET /claims contract: authentication, idempotency key, record validation, size."""

import logging

import pytest
from fastapi.testclient import TestClient

from .conftest import PREFIX, TOKEN, auth, claim, status

URL = f"{PREFIX}/claims"


def post(c: TestClient, body: object, key: str | None = "key-0001", **headers: str) -> object:
    h = {**auth(), **headers}
    if key is not None:
        h["Idempotency-Key"] = key
    return c.post(URL, json=body, headers=h)


def test_valid_claim_is_accepted_and_readable(sim: TestClient) -> None:
    r = sim.post(URL, json=claim(), headers={**auth(), "Idempotency-Key": "key-0001"})
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "accepted"
    assert body["claim_number"].startswith("SIM-")
    assert body["external_document_id"] == "doc-0001"
    assert body["received_at"].endswith("Z")
    assert "Idempotent-Replayed" not in r.headers

    got = sim.get(f"{URL}/{body['claim_number']}", headers=auth())
    assert got.status_code == 200
    assert got.json()["claim"]["claim_amount"] == "1250.00"
    assert got.json()["claim"]["claimant_name"] == "Avery Quinn"


def test_claim_number_is_deterministic_per_key(sim: TestClient) -> None:
    from intakeflow.partner_sim.service import claim_number_for

    r = sim.post(URL, json=claim(), headers={**auth(), "Idempotency-Key": "key-determ-1"})
    assert r.json()["claim_number"] == claim_number_for("key-determ-1")


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong-token-value"}, {"Authorization": f"Basic {TOKEN}"}],
    ids=["missing", "wrong", "wrong-scheme"],
)
def test_bad_credentials_are_401_and_nothing_is_stored(
    sim: TestClient, headers: dict[str, str]
) -> None:
    r = sim.post(URL, json=claim(), headers={**headers, "Idempotency-Key": "key-0001"})
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"
    assert TOKEN not in r.text
    s = status(sim)
    assert s["claims_total"] == 0
    assert s["requests_by_outcome"] == {"unauthorized": 1}


def test_get_claim_requires_auth(sim: TestClient) -> None:
    assert sim.get(f"{URL}/SIM-0123456789ABCDEF").status_code == 401


def test_unknown_claim_is_404(sim: TestClient) -> None:
    r = sim.get(f"{URL}/SIM-0123456789ABCDEF", headers=auth())
    assert r.status_code == 404
    assert r.json()["code"] == "claim_not_found"


def test_malformed_claim_number_is_422(sim: TestClient) -> None:
    assert sim.get(f"{URL}/not-a-claim", headers=auth()).status_code == 422


def test_unconfigured_partner_answers_503_not_open_access(
    sim: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from intakeflow.partner_sim.settings import get_sim_settings

    monkeypatch.delenv("INTAKEFLOW_PARTNER_SIM_API_TOKEN")
    get_sim_settings.cache_clear()
    r = sim.post(URL, json=claim(), headers={"Idempotency-Key": "key-0001"})
    assert r.status_code == 503
    assert r.json()["code"] == "partner_sim_not_configured"


def test_placeholder_token_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    from intakeflow.partner_sim.settings import PartnerSimSettings

    monkeypatch.setenv("INTAKEFLOW_PARTNER_SIM_API_TOKEN", "change-me-partner-token")
    with pytest.raises(ValidationError):
        PartnerSimSettings()


def test_missing_idempotency_key_is_400(sim: TestClient) -> None:
    r = sim.post(URL, json=claim(), headers=auth())
    assert r.status_code == 400
    assert r.json()["code"] == "idempotency_key_required"
    assert status(sim)["claims_total"] == 0


@pytest.mark.parametrize("key", ["short", "x" * 129, "has space here", "semi;colon-key"])
def test_malformed_idempotency_key_is_400(sim: TestClient, key: str) -> None:
    r = sim.post(URL, json=claim(), headers={**auth(), "Idempotency-Key": key})
    assert r.status_code == 400
    assert r.json()["code"] == "idempotency_key_invalid"


@pytest.mark.parametrize(
    ("override", "loc"),
    [
        ({"claim_amount": "-5.00"}, "claim_amount"),
        ({"claim_amount": "0"}, "claim_amount"),
        ({"claim_amount": "10.001"}, "claim_amount"),
        ({"claim_amount": "10000000.01"}, "claim_amount"),
        ({"currency": "usd"}, "currency"),
        ({"incident_date": "2999-01-01"}, "incident_date"),
        ({"incident_date": "14/09/2026"}, "incident_date"),
        ({"policy_reference": "pol 1"}, "policy_reference"),
        ({"claimant_name": ""}, "claimant_name"),
        ({"source_document_type": "Claim Form"}, "source_document_type"),
        ({"approved": True}, "approved"),
    ],
)
def test_invalid_records_are_rejected_without_echoing_values(
    sim: TestClient, override: dict[str, object], loc: str
) -> None:
    r = sim.post(URL, json=claim(**override), headers={**auth(), "Idempotency-Key": "key-0001"})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "validation_failed"
    assert any(loc in e["loc"] for e in body["errors"])
    assert all(set(e) == {"loc", "msg"} for e in body["errors"])
    assert "Avery Quinn" not in r.text
    s = status(sim)
    assert s["claims_total"] == 0
    assert s["requests_by_outcome"] == {"invalid_body": 1}


def test_missing_required_field_is_422(sim: TestClient) -> None:
    body = claim()
    del body["policy_reference"]
    r = sim.post(URL, json=body, headers={**auth(), "Idempotency-Key": "key-0001"})
    assert r.status_code == 422


def test_rejected_record_does_not_burn_the_key(sim: TestClient) -> None:
    """Validation failures are not stored, so the client can fix the record and reuse the key."""
    h = {**auth(), "Idempotency-Key": "key-0001"}
    assert sim.post(URL, json=claim(currency="usd"), headers=h).status_code == 422
    assert sim.post(URL, json=claim(), headers=h).status_code == 201


def test_non_json_body_is_400(sim: TestClient) -> None:
    r = sim.post(
        URL,
        content=b"<claim/>",
        headers={**auth(), "Idempotency-Key": "key-0001", "Content-Type": "application/json"},
    )
    assert r.status_code == 400
    assert r.json()["code"] == "invalid_json"


def test_oversized_body_is_413(sim: TestClient) -> None:
    r = sim.post(
        URL,
        json=claim(claimant_name="A" * 70_000),
        headers={**auth(), "Idempotency-Key": "key-0001"},
    )
    assert r.status_code == 413
    assert status(sim)["claims_total"] == 0


def test_correlation_id_is_stored_with_the_receipt(sim: TestClient) -> None:
    cid = "corr-sim-000123"
    r = sim.post(
        URL,
        json=claim(),
        headers={**auth(), "Idempotency-Key": "key-0001", "X-Correlation-ID": cid},
    )
    assert r.headers["X-Correlation-ID"] == cid
    assert status(sim)["receipts"][0]["correlation_id"] == cid


def test_logs_never_contain_token_or_claim_content(
    sim: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    from intakeflow.core.logging import JsonFormatter

    caplog.set_level(logging.DEBUG)
    sim.post(URL, json=claim(), headers={**auth(), "Idempotency-Key": "key-0001"})
    sim.post(URL, json=claim(), headers={**auth("bad-token"), "Idempotency-Key": "key-0002"})
    lines = [JsonFormatter().format(r) for r in caplog.records]
    assert any("partner_sim_claim" in line for line in lines)
    joined = "\n".join(lines)
    assert TOKEN not in joined
    assert "Avery Quinn" not in joined
    assert "POL-778812" not in joined
