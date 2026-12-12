"""Postgres-backed durable job queue with leases and fencing tokens.

- `enqueue` writes the job in the caller's transaction (same commit as the
  business change), then rings Redis after commit to wake a worker early.
- `claim` takes one runnable job with `FOR UPDATE SKIP LOCKED`. A job is
  runnable when queued and due, or when leased but its lease expired (the
  previous worker is presumed dead). Every claim increments `claim_token`.
- All later writes (`heartbeat`, `succeed`, `retry`, `kill`) are conditional
  on the caller's token. A stale worker gets `StaleClaim` and must abandon
  its transaction, so it cannot overwrite newer state.
"""

import logging
import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy import event, select, update
from sqlalchemy.orm import Session, SessionTransaction

from intakeflow.core.clock import utcnow
from intakeflow.core.correlation import get_correlation_id
from intakeflow.core.redis import get_redis
from intakeflow.jobs.models import ProcessingJob

log = logging.getLogger(__name__)

WAKE_KEY = "intakeflow:wake:{queue}"


class StaleClaim(Exception):
    """The job was re-claimed by someone else; this worker's claim is void."""


@dataclass(frozen=True)
class Claim:
    job_id: uuid.UUID
    token: int
    queue: str
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    tenant_id: uuid.UUID | None
    correlation_id: str | None


def _ring(queue: str) -> None:
    try:
        r = get_redis()
        r.lpush(WAKE_KEY.format(queue=queue), "1")
        r.ltrim(WAKE_KEY.format(queue=queue), 0, 100)
    except (RedisError, OSError) as exc:
        # Work is already durable in Postgres; workers will find it by polling.
        log.warning("job_wake_failed", extra={"queue": queue, "error_type": type(exc).__name__})


def _notify_after_commit(session: Session, queue: str) -> None:
    """Ring Redis when the *root* transaction ends.

    `after_commit` also fires when a SAVEPOINT is released, which would wake
    workers before the job is visible to them. Ringing after a rollback is
    harmless (a worker wakes and finds nothing), so only timing matters here.
    """
    session.info.setdefault("wake_queues", set()).add(queue)
    if not session.info.get("wake_listener"):
        session.info["wake_listener"] = True
        event.listen(session, "after_transaction_end", _ring_on_root_end)


def _ring_on_root_end(sess: Session, trans: SessionTransaction) -> None:
    if trans.parent is None:
        for q in sess.info.pop("wake_queues", set()):
            _ring(q)


def enqueue(
    session: Session,
    *,
    queue: str,
    kind: str,
    payload: dict[str, Any],
    max_attempts: int,
    tenant_id: uuid.UUID | None = None,
    dedupe_key: str | None = None,
    run_after: datetime | None = None,
) -> ProcessingJob:
    job = ProcessingJob(
        tenant_id=tenant_id,
        queue=queue,
        kind=kind,
        payload=payload,
        dedupe_key=dedupe_key,
        status="queued",
        attempts=0,
        max_attempts=max_attempts,
        run_after=run_after or utcnow(),
        claim_token=0,
        correlation_id=get_correlation_id(),
    )
    session.add(job)
    session.flush()
    _notify_after_commit(session, queue)
    return job


def claim(session: Session, queue: str, worker_id: str, lease_s: int) -> Claim | None:
    """Claim one job. The caller should commit promptly to publish the lease."""
    now = utcnow()
    job = session.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.queue == queue,
            (
                (ProcessingJob.status == "queued") & (ProcessingJob.run_after <= now)
                | (ProcessingJob.status == "leased") & (ProcessingJob.lease_expires_at < now)
            ),
        )
        .order_by(ProcessingJob.run_after)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    if job.status == "leased":
        log.warning(
            "job_lease_expired_reclaimed",
            extra={"job_id": str(job.id), "previous_owner": job.lease_owner},
        )
    job.status = "leased"
    job.lease_owner = worker_id
    job.lease_expires_at = now + timedelta(seconds=lease_s)
    job.claim_token += 1
    job.attempts += 1
    session.flush()
    return Claim(
        job_id=job.id,
        token=job.claim_token,
        queue=job.queue,
        kind=job.kind,
        payload=dict(job.payload),
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        tenant_id=job.tenant_id,
        correlation_id=job.correlation_id,
    )


def _fenced_update(session: Session, c: Claim, **values: Any) -> None:
    result = session.execute(
        update(ProcessingJob)
        .where(
            ProcessingJob.id == c.job_id,
            ProcessingJob.claim_token == c.token,
            ProcessingJob.status == "leased",
        )
        .values(updated_at=utcnow(), **values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:  # type: ignore[attr-defined]
        raise StaleClaim(str(c.job_id))


def assert_current(session: Session, c: Claim) -> None:
    """Lock the job row and verify this claim still owns it.

    Call this inside the transaction that writes business state, before the
    writes, so that a stale worker's business writes roll back too.
    """
    token = session.scalar(
        select(ProcessingJob.claim_token)
        .where(ProcessingJob.id == c.job_id, ProcessingJob.status == "leased")
        .with_for_update()
    )
    if token != c.token:
        raise StaleClaim(str(c.job_id))


def heartbeat(session: Session, c: Claim, lease_s: int) -> None:
    _fenced_update(session, c, lease_expires_at=utcnow() + timedelta(seconds=lease_s))


def succeed(session: Session, c: Claim) -> None:
    _fenced_update(
        session,
        c,
        status="succeeded",
        lease_owner=None,
        lease_expires_at=None,
        finished_at=utcnow(),
        last_error_category=None,
        last_error_code=None,
    )


def backoff_s(attempt: int, base_s: float, cap_s: float) -> float:
    """Exponential backoff with full jitter."""
    return random.uniform(0, min(cap_s, base_s * (2 ** max(attempt - 1, 0))))  # noqa: S311


def retry_or_kill(session: Session, c: Claim, *, error_code: str, delay_s: float) -> str:
    """Transient failure: requeue with delay, or mark dead when attempts are exhausted."""
    if c.attempts >= c.max_attempts:
        kill(session, c, error_category="exhausted", error_code=error_code)
        return "dead"
    _fenced_update(
        session,
        c,
        status="queued",
        lease_owner=None,
        lease_expires_at=None,
        run_after=utcnow() + timedelta(seconds=delay_s),
        last_error_category="transient",
        last_error_code=error_code,
    )
    return "queued"


def kill(session: Session, c: Claim, *, error_category: str, error_code: str) -> None:
    """Permanent failure: stop retrying and keep the job visible as dead."""
    _fenced_update(
        session,
        c,
        status="dead",
        lease_owner=None,
        lease_expires_at=None,
        finished_at=utcnow(),
        last_error_category=error_category,
        last_error_code=error_code,
    )
