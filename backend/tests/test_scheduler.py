from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from docket.core.config import get_settings
from docket.core.db import get_sessionmaker
from docket.identity.models import Tenant
from docket.operations.models import ReconciliationRun
from docket.scheduler import Scheduler, run_maintenance
from docket.storage.deps import storage_from_settings


def _runs() -> int:
    with get_sessionmaker()() as s:
        return s.scalar(select(func.count()).select_from(ReconciliationRun)) or 0


def test_maintenance_queues_one_run_per_tenant_and_is_repeatable(
    client: TestClient, seeded: None
) -> None:
    with get_sessionmaker()() as s:
        tenants = s.scalar(select(func.count()).select_from(Tenant)) or 0
    before = _runs()
    run_maintenance(get_sessionmaker(), storage_from_settings(), get_settings())
    assert _runs() == before + tenants
    # A second pass while runs are still queued must not stack more runs or raise.
    run_maintenance(get_sessionmaker(), storage_from_settings(), get_settings())
    assert _runs() == before + tenants


def test_scheduler_runs_once_per_interval_and_zero_disables() -> None:
    assert Scheduler(0).due() is False
    sched = Scheduler(3600)
    assert sched.due() is True
    sched._last = 10**12  # just ran, far from due
    assert sched.due() is False
