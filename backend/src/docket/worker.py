"""Background worker: `python -m docket.worker --queues <q1,q2,...> [--once]`.

Claims jobs from Postgres. Redis wake-ups shorten latency; when Redis is
unavailable the worker simply polls every WORKER_POLL_INTERVAL_S.
"""

import argparse
import logging
import os
import signal
import socket
import time
from collections.abc import Callable
from types import FrameType

from redis.exceptions import RedisError
from sqlalchemy.orm import Session, sessionmaker

import docket.models  # noqa: F401  (register every table)
from docket.core.config import Settings, get_settings
from docket.core.correlation import _current as _correlation
from docket.core.db import get_sessionmaker
from docket.core.logging import configure_logging
from docket.core.redis import get_blocking_redis
from docket.delivery import service as delivery_service
from docket.delivery import worker as delivery_worker
from docket.integrations import handler as inbound_handler
from docket.jobs import queue
from docket.operations import reconcile
from docket.processing import handler as processing_handler
from docket.scheduler import Scheduler
from docket.storage.base import Storage
from docket.storage.deps import storage_from_settings

log = logging.getLogger(__name__)

Handler = Callable[[queue.Claim, sessionmaker[Session], Storage, Settings], None]
HANDLERS: dict[str, Handler] = {
    "process_document_version": processing_handler.handle,
    "process_inbound_event": inbound_handler.handle,
    reconcile.JOB_KIND: reconcile.handle,
}


def run_one(
    queue_name: str,
    worker_id: str,
    sessions: sessionmaker[Session],
    storage: Storage,
    settings: Settings,
) -> bool:
    """Claim and run one job. Returns False when nothing was runnable."""
    if queue_name == delivery_service.QUEUE:
        # Deliveries are claimed from delivery_operations, not the generic job table.
        return delivery_worker.run_one(worker_id, sessions, settings)
    with sessions.begin() as s:
        claim = queue.claim(s, queue_name, worker_id, settings.job_lease_s)
    if claim is None:
        return False
    token = _correlation.set(claim.correlation_id)
    try:
        fn = HANDLERS.get(claim.kind)
        if fn is None:
            with sessions.begin() as s:
                queue.kill(s, claim, error_category="permanent", error_code="unknown_job_kind")
            return True
        log.info(
            "job_started",
            extra={"job_id": str(claim.job_id), "kind": claim.kind, "attempt": claim.attempts},
        )
        fn(claim, sessions, storage, settings)
    finally:
        _correlation.reset(token)
    return True


def drain(queue_name: str, max_jobs: int = 1000) -> int:
    """Run jobs until none are runnable. Used by tests and the demo."""
    settings = get_settings()
    sessions, storage = get_sessionmaker(), storage_from_settings()
    n = 0
    while n < max_jobs and run_one(queue_name, "drain", sessions, storage, settings):
        n += 1
    return n


def wait_for_work(queues: list[str], timeout_s: float) -> bool:
    """Block until a wake-up arrives or the poll interval passes. True if woken."""
    keys = [queue.WAKE_KEY.format(queue=q) for q in queues]
    try:
        return get_blocking_redis(timeout_s).blpop(keys, timeout=timeout_s) is not None
    except (RedisError, OSError) as exc:
        log.debug("worker_wake_unavailable", extra={"error_type": type(exc).__name__})
        time.sleep(timeout_s)
        return False


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--queues", default="processing,inbound,delivery,reconciliation")
    parser.add_argument("--once", action="store_true", help="drain and exit")
    args = parser.parse_args()
    settings = get_settings()
    configure_logging(settings.log_level)
    queues = [q.strip() for q in args.queues.split(",") if q.strip()]
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    sessions, storage = get_sessionmaker(), storage_from_settings()
    stopping = False
    scheduler = Scheduler(0 if args.once else settings.scheduler_interval_s)

    def _stop(_sig: int, _frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("worker_started", extra={"worker_id": worker_id, "queues": queues})
    while not stopping:
        scheduler.run_if_due(sessions, storage, settings)
        did_work = False
        for q in queues:
            while not stopping and run_one(q, worker_id, sessions, storage, settings):
                did_work = True
        if args.once:
            break
        if not did_work:
            wait_for_work(queues, settings.worker_poll_interval_s)
    log.info("worker_stopped", extra={"worker_id": worker_id})


if __name__ == "__main__":
    main()
