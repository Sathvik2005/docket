"""Delivery tests run the real worker code against the simulated partner on a real HTTP server."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from ..partner_sim.conftest import live_url, set_scenario, sim, sim_env

__all__ = ["live_url", "set_scenario", "sim", "sim_env"]


@pytest.fixture
def delivery_env(
    monkeypatch: pytest.MonkeyPatch,
    live_url: str,
    seeded: None,
) -> Iterator[str]:
    from intakeflow.core.config import get_settings
    from intakeflow.core.db import get_engine

    for k, v in {
        "INTAKEFLOW_DELIVERY_RETRY_BASE_S": "0.001",
        "INTAKEFLOW_DELIVERY_RETRY_CAP_S": "0.002",
        "INTAKEFLOW_DELIVERY_RETRY_AFTER_CAP_S": "0.05",
        "INTAKEFLOW_DELIVERY_READ_TIMEOUT_S": "1.0",
        "INTAKEFLOW_DELIVERY_CONNECT_TIMEOUT_S": "1.0",
        "INTAKEFLOW_DELIVERY_MAX_ATTEMPTS": "4",
    }.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    with get_engine().begin() as conn:
        # Operations left over from other tests must not reach this test's partner.
        conn.execute(
            text(
                "UPDATE delivery_operations SET state = 'cancelled' "
                "WHERE state IN ('ready', 'retry_scheduled', 'in_flight')"
            )
        )
        conn.execute(
            text("UPDATE outbox_messages SET published_at = now() WHERE published_at IS NULL")
        )
        conn.execute(
            text("UPDATE partners SET base_url = :u WHERE slug = 'northwind-claims-system'"),
            {"u": live_url},
        )
    yield live_url
    get_settings.cache_clear()


@pytest.fixture
def scenario(set_scenario: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    return set_scenario


@pytest.fixture
def sim_client(sim: TestClient) -> TestClient:
    return sim
