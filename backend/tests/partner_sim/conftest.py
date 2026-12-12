"""Fixtures for the simulated partner: its own FastAPI app (the router is mounted by the main
thread in production code), a TestClient, and a real uvicorn server for transport-level faults."""

import socket
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

PREFIX = "/sim/partner"
TOKEN = "sim-test-token-" + "y" * 24


def make_app() -> FastAPI:
    from intakeflow.core.correlation import CorrelationIdMiddleware
    from intakeflow.core.errors import install_error_handlers
    from intakeflow.partner_sim import router

    app = FastAPI()
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)
    app.include_router(router, prefix=PREFIX)
    return app


def claim(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "external_document_id": "doc-0001",
        "claim_reference": "CLM-2026-0001",
        "policy_reference": "POL-778812",
        "incident_date": "2026-09-14",
        "claim_amount": "1250.00",
        "currency": "USD",
        "claimant_name": "Avery Quinn",
        "source_document_type": "claim_form",
    }
    body.update(overrides)
    return body


def auth(token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def sim_env(env: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from intakeflow.core.db import get_engine
    from intakeflow.partner_sim.settings import get_sim_settings

    monkeypatch.setenv("INTAKEFLOW_PARTNER_SIM_API_TOKEN", TOKEN)
    monkeypatch.setenv("INTAKEFLOW_PARTNER_SIM_FAULT_INJECTION_ENABLED", "true")
    monkeypatch.setenv("INTAKEFLOW_PARTNER_SIM_MAX_DELAY_MS", "5000")
    get_sim_settings.cache_clear()
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "TRUNCATE sim_request_log, sim_scenarios, sim_idempotency_records, sim_claims "
                "RESTART IDENTITY"
            )
        )
    yield
    get_sim_settings.cache_clear()


@pytest.fixture
def sim(sim_env: None) -> Iterator[TestClient]:
    with TestClient(make_app(), raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def live_url(sim_env: None) -> Iterator[str]:
    """A real HTTP server, so timeouts and cut-off responses behave as on the network."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            make_app(), host="127.0.0.1", port=port, log_level="critical", lifespan="off"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}{PREFIX}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def set_scenario(sim: TestClient) -> Callable[..., dict[str, Any]]:
    def _set(**body: Any) -> dict[str, Any]:
        r = sim.put(f"{PREFIX}/_scenario", json=body, headers=auth())
        assert r.status_code == 200, r.text
        return r.json() or {}

    return _set


def status(client: TestClient | httpx.Client, base: str = PREFIX, **params: Any) -> Any:
    r = client.get(f"{base}/_status", params=params, headers=auth())
    assert r.status_code == 200, r.text
    return r.json()
