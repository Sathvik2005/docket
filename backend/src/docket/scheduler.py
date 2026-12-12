"""Scheduled maintenance, run from the worker loop (no extra service or cron needed).

Every `scheduler_interval_s` seconds each worker tries: queue a reconciliation run for every
tenant, sweep orphaned files, and purge old inbound-webhook payloads. All three are safe to
run from several workers at once: reconciliation allows one active run per tenant, and the
sweep and purge are idempotent.
"""

from __future__ import annotations

import logging
import time
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from docket.audit.service import Actor
from docket.core.clock import utcnow
from docket.core.config import Settings
from docket.core.errors import AppError
from docket.documents.service import sweep_orphans
from docket.identity.models import Tenant
from docket.integrations.service import purge_payloads
from docket.integrations.settings import get_webhook_settings
from docket.operations.reconcile import request_run
from docket.storage.base import Storage

log = logging.getLogger(__name__)

ORPHAN_MIN_AGE = timedelta(days=1)


def run_maintenance(sessions: sessionmaker[Session], storage: Storage, settings: Settings) -> None:
    """One pass of every scheduled task. A failing task is logged and does not stop the rest."""
    try:
        with sessions() as s:
            tenant_ids = list(s.scalars(select(Tenant.id)))
        for tenant_id in tenant_ids:
            try:
                with sessions.begin() as s:
                    request_run(s, tenant_id, Actor("system", "scheduler", tenant_id), settings)
            except AppError as exc:
                if exc.code != "reconciliation_running":
                    raise
    except Exception:
        log.exception("scheduled_reconciliation_failed")
    try:
        with sessions.begin() as s:
            removed = sweep_orphans(s, storage, utcnow() - ORPHAN_MIN_AGE)
        log.info("scheduled_orphan_sweep", extra={"removed": len(removed)})
    except Exception:
        log.exception("scheduled_orphan_sweep_failed")
    try:
        with sessions.begin() as s:
            purged = purge_payloads(s, utcnow(), get_webhook_settings().payload_retention_days)
        log.info("scheduled_payload_purge", extra={"purged": purged})
    except Exception:
        log.exception("scheduled_payload_purge_failed")


class Scheduler:
    """Runs `run_maintenance` at most once per interval (the first call runs it)."""

    def __init__(self, interval_s: int) -> None:
        self.interval_s = interval_s
        self._last: float | None = None

    def due(self) -> bool:
        if self.interval_s <= 0:
            return False
        return self._last is None or time.monotonic() - self._last >= self.interval_s

    def run_if_due(
        self, sessions: sessionmaker[Session], storage: Storage, settings: Settings
    ) -> bool:
        if not self.due():
            return False
        self._last = time.monotonic()
        run_maintenance(sessions, storage, settings)
        return True
