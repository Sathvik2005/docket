"""Fault injection: gating, scenario validation, and every scenario's observable behaviour.

Transport-level scenarios (connection reset, commit-then-timeout, slow) run against a real
uvicorn server so the client experiences them exactly as a delivery worker would.
"""

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from .conftest import PREFIX, auth, claim, status

URL = f"{PREFIX}/claims"
SetScenario = Callable[..., dict[str, Any]]


def send(c: TestClient | httpx.Client, key: str, base: str = PREFIX, **kw: Any) -> httpx.Response:
    return c.post(f"{base}/claims", json=claim(), headers={**auth(), "Idempotency-Key": key}, **kw)


# --- gating -----------------------------------------------------------------------------------


def _disable(monkeypatch: pytest.MonkeyPatch) -> None:
    from intakeflow.partner_sim.settings import get_sim_settings

    monkeypatch.setenv("INTAKEFLOW_PARTNER_SIM_FAULT_INJECTION_ENABLED", "false")
    get_sim_settings.cache_clear()


def _environment(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    from intakeflow.core.config import get_settings

    monkeypatch.setenv("INTAKEFLOW_ENVIRONMENT", name)
    get_settings.cache_clear()


def test_scenario_endpoints_are_404_when_flag_is_off(
    sim: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _disable(monkeypatch)
    r = sim.put(f"{PREFIX}/_scenario", json={"mode": "outage"}, headers=auth())
    assert r.status_code == 404
    assert sim.get(f"{PREFIX}/_scenario", headers=auth()).status_code == 404
    # Even an invalid body gets 404, so a disabled endpoint can't be probed via 422s.
    assert sim.put(f"{PREFIX}/_scenario", json={"mode": "nope"}, headers=auth()).status_code == 404


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_scenario_endpoints_are_404_outside_local_even_with_flag_on(
    sim: TestClient, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    _environment(monkeypatch, environment)
    r = sim.put(f"{PREFIX}/_scenario", json={"mode": "outage"}, headers=auth())
    assert r.status_code == 404
    assert sim.get(f"{PREFIX}/_status", headers=auth()).status_code == 404


def test_stored_scenario_is_ignored_once_injection_is_disabled(
    sim: TestClient, set_scenario: SetScenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_scenario(mode="server_error")
    assert send(sim, "key-gate-0001").status_code == 500
    _disable(monkeypatch)
    assert send(sim, "key-gate-0002").status_code == 201


def test_scenario_requires_partner_credentials(sim: TestClient) -> None:
    assert sim.put(f"{PREFIX}/_scenario", json={"mode": "outage"}).status_code == 401
    assert sim.get(f"{PREFIX}/_status").status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "explode"},
        {"mode": "server_error", "status_code": 418},
        {"mode": "server_error", "fail_count": 0},
        {"mode": "rate_limited", "retry_after_s": -1},
        {"mode": "outage", "duration_s": 0},
        {"mode": "slow", "delay_ms": 10_000},  # above INTAKEFLOW_PARTNER_SIM_MAX_DELAY_MS=5000
        {"mode": "outage", "surprise": True},
    ],
)
def test_invalid_scenarios_are_rejected(sim: TestClient, body: dict[str, Any]) -> None:
    r = sim.put(f"{PREFIX}/_scenario", json=body, headers=auth())
    assert r.status_code == 422
    assert sim.get(f"{PREFIX}/_scenario", headers=auth()).json() is None


def test_success_mode_clears_the_scenario(sim: TestClient, set_scenario: SetScenario) -> None:
    set_scenario(mode="outage")
    assert sim.get(f"{PREFIX}/_scenario", headers=auth()).json()["mode"] == "outage"
    set_scenario(mode="success")
    assert sim.get(f"{PREFIX}/_scenario", headers=auth()).json() is None
    assert send(sim, "key-clear-0001").status_code == 201


# --- pre-commit faults: nothing is persisted --------------------------------------------------


def test_rate_limited_returns_429_with_retry_after(
    sim: TestClient, set_scenario: SetScenario
) -> None:
    set_scenario(mode="rate_limited", retry_after_s=7)
    r = send(sim, "key-429-0001")
    assert r.status_code == 429
    assert r.headers["Retry-After"] == "7"
    s = status(sim)
    assert s["claims_total"] == 0
    assert s["requests_by_outcome"] == {"fault": 1}


@pytest.mark.parametrize("code", [500, 502, 503, 504])
def test_server_error_returns_configured_5xx(
    sim: TestClient, set_scenario: SetScenario, code: int
) -> None:
    set_scenario(mode="server_error", status_code=code)
    r = send(sim, "key-5xx-0001")
    assert r.status_code == code
    assert r.json()["code"] == "partner_error"
    assert status(sim)["claims_total"] == 0


def test_auth_failure_returns_401_even_with_valid_credentials(
    sim: TestClient, set_scenario: SetScenario
) -> None:
    set_scenario(mode="auth_failure")
    r = send(sim, "key-401-0001")
    assert r.status_code == 401
    assert status(sim)["claims_total"] == 0


def test_outage_returns_503_until_changed(sim: TestClient, set_scenario: SetScenario) -> None:
    set_scenario(mode="outage", retry_after_s=30)
    for i in range(5):
        r = send(sim, f"key-503-{i:04d}")
        assert r.status_code == 503
        assert r.headers["Retry-After"] == "30"
    assert status(sim)["claims_total"] == 0


def test_temporary_outage_recovers_after_its_duration(
    sim: TestClient, set_scenario: SetScenario
) -> None:
    view = set_scenario(mode="outage", duration_s=1)
    assert view["expires_at"] is not None
    assert send(sim, "key-tmp-0001").status_code == 503
    time.sleep(1.2)
    assert send(sim, "key-tmp-0001").status_code == 201
    assert status(sim)["scenario"]["active"] is False


def test_recovers_after_configured_number_of_failures(
    sim: TestClient, set_scenario: SetScenario
) -> None:
    """Prompt 10 demo 3 (partner side): 500 twice, then the same request succeeds."""
    set_scenario(mode="server_error", fail_count=2)
    codes = [send(sim, "key-recover-0001").status_code for _ in range(4)]
    assert codes == [500, 500, 201, 201]
    s = status(sim, idempotency_key="key-recover-0001")
    assert s["claims_total"] == 1
    assert s["requests_by_outcome"] == {"fault": 2, "accepted": 1, "replayed": 1}
    assert s["scenario"]["remaining_failures"] == 0
    assert s["scenario"]["active"] is False


def test_fail_count_is_exact_under_concurrency(live_url: str, set_scenario: SetScenario) -> None:
    set_scenario(mode="rate_limited", fail_count=3)

    def one(i: int) -> int:
        return send(httpx, f"key-conc-{i:04d}", base=live_url, timeout=15).status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        codes = list(pool.map(one, range(10)))
    assert codes.count(429) == 3
    assert codes.count(201) == 7


def test_connection_reset_is_a_transport_error_and_persists_nothing(
    live_url: str, set_scenario: SetScenario
) -> None:
    set_scenario(mode="connection_reset", fail_count=1)
    with httpx.Client(timeout=5) as c:
        with pytest.raises(httpx.TransportError):
            send(c, "key-reset-0001", base=live_url)
        assert status(c, base=live_url)["claims_total"] == 0
        # Retry with the same key: the partner never saw a committed request, so it accepts.
        assert send(c, "key-reset-0001", base=live_url).status_code == 201
        s = status(c, base=live_url)
    assert s["claims_total"] == 1
    assert s["requests_by_outcome"] == {"fault": 1, "accepted": 1}


# --- delays and post-commit faults ------------------------------------------------------------


def test_slow_response_delays_then_succeeds(live_url: str, set_scenario: SetScenario) -> None:
    set_scenario(mode="slow", delay_ms=800, fail_count=1)
    with httpx.Client(timeout=5) as c:
        started = time.monotonic()
        r = send(c, "key-slow-0001", base=live_url)
        elapsed = time.monotonic() - started
    assert r.status_code == 201
    assert elapsed >= 0.8


def test_commit_then_timeout_persists_and_retry_returns_the_stored_result(
    live_url: str, set_scenario: SetScenario
) -> None:
    """Prompt 10 demo 4 / failure mode F10, partner side: the partner commits, the caller times
    out with an unknown outcome, retries with the same key and gets the original answer."""
    set_scenario(mode="commit_then_timeout", delay_ms=2000, fail_count=1)
    with httpx.Client() as c:
        with pytest.raises(httpx.ReadTimeout):
            send(c, "key-timeout-0001", base=live_url, timeout=0.5)
        # The business effect already happened, before the response was sent.
        assert status(c, base=live_url)["claims_total"] == 1
        retry = send(c, "key-timeout-0001", base=live_url, timeout=5)
        assert retry.status_code == 201
        assert retry.headers["Idempotent-Replayed"] == "true"
        s = status(c, base=live_url, idempotency_key="key-timeout-0001")
    assert s["claims_total"] == 1
    assert retry.json()["claim_number"] == s["receipts"][0]["claim_number"]
    assert s["requests_by_outcome"] == {"accepted": 1, "replayed": 1}


def test_invalid_response_after_commit_then_retry_gets_valid_stored_response(
    sim: TestClient, set_scenario: SetScenario
) -> None:
    set_scenario(mode="invalid_response", fail_count=1)
    r = send(sim, "key-garbled-0001")
    assert r.status_code == 201
    with pytest.raises(ValueError):
        r.json()
    assert status(sim)["claims_total"] == 1
    retry = send(sim, "key-garbled-0001")
    assert retry.status_code == 201
    assert retry.json()["claim_number"].startswith("SIM-")
    assert status(sim)["claims_total"] == 1


def test_get_claim_and_status_are_not_affected_by_faults(
    sim: TestClient, set_scenario: SetScenario
) -> None:
    number = send(sim, "key-unaffected-1").json()["claim_number"]
    set_scenario(mode="outage")
    assert sim.get(f"{URL}/{number}", headers=auth()).status_code == 200
    assert status(sim)["scenario"]["mode"] == "outage"
