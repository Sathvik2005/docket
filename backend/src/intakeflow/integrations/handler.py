"""Worker handler for `process_inbound_event` jobs (queue `inbound`).

Two short transactions, both fenced by the job's claim token:
1. start: event → processing, attempt counted (visible while the work runs);
2. work: normalize (create or link the document) and finish, all or nothing.
A transient failure reschedules the job and the event (`retry_scheduled`);
a permanent one, or exhausted attempts, dead-letters both, visibly.
"""

import logging
import uuid

from redis.exceptions import RedisError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from intakeflow.audit import service as audit
from intakeflow.audit.service import Actor
from intakeflow.core.clock import utcnow
from intakeflow.core.config import Settings
from intakeflow.core.errors import AppError
from intakeflow.integrations import service
from intakeflow.integrations.models import InboundEvent, Partner
from intakeflow.integrations.states import EventState as ES
from intakeflow.jobs import queue
from intakeflow.storage.base import Storage, StorageError

log = logging.getLogger(__name__)


def _actor(tenant_id: uuid.UUID) -> Actor:
    return Actor("system", "worker", tenant_id)


def _load(s: Session, c: queue.Claim) -> InboundEvent | None:
    queue.assert_current(s, c)
    return s.get(InboundEvent, uuid.UUID(c.payload["inbound_event_id"]), with_for_update=True)


def _fail(
    sessions: sessionmaker[Session],
    settings: Settings,
    c: queue.Claim,
    *,
    permanent: bool,
    code: str,
) -> None:
    try:
        _record_failure(sessions, settings, c, permanent=permanent, code=code)
    except queue.StaleClaim:
        log.warning("inbound_event_stale_claim", extra={"job_id": str(c.job_id)})


def _record_failure(
    sessions: sessionmaker[Session],
    settings: Settings,
    c: queue.Claim,
    *,
    permanent: bool,
    code: str,
) -> None:
    with sessions.begin() as s:
        ev = _load(s, c)
        if ev is None:
            queue.kill(s, c, error_category="permanent", error_code="event_missing")
            return
        actor = _actor(ev.tenant_id)
        if permanent:
            queue.kill(s, c, error_category="permanent", error_code=code)
            outcome = "dead"
        else:
            delay = queue.backoff_s(c.attempts, settings.retry_base_s, settings.retry_cap_s)
            outcome = queue.retry_or_kill(s, c, error_code=code, delay_s=delay)
        ev.last_error_category = "permanent" if permanent else "transient"
        ev.last_error_code = code
        if outcome == "dead":
            service.transition(
                s,
                ev,
                ES.DEAD_LETTERED,
                "permanent_error" if permanent else "attempts_exhausted",
                actor,
            )
            audit.record(
                s,
                actor,
                "inbound_event.dead_lettered",
                outcome="failed",
                entity_type="inbound_event",
                entity_id=ev.id,
                from_state=ES.PROCESSING,
                to_state=ES.DEAD_LETTERED,
                reason_code=code,
                details={"attempts": ev.attempts, "max_attempts": c.max_attempts},
            )
        else:
            service.transition(s, ev, ES.RETRY_SCHEDULED, f"transient:{code}", actor)
    log.warning(
        "inbound_event_failed",
        extra={"job_id": str(c.job_id), "code": code, "permanent": permanent, "outcome": outcome},
    )


def handle(
    c: queue.Claim, sessions: sessionmaker[Session], storage: Storage, settings: Settings
) -> None:
    try:
        with sessions.begin() as s:
            ev = _load(s, c)
            if ev is None:
                queue.kill(s, c, error_category="permanent", error_code="event_missing")
                return
            if ev.state in (ES.QUEUED, ES.RETRY_SCHEDULED):
                service.transition(s, ev, ES.PROCESSING, "job_claimed", _actor(ev.tenant_id))
            elif ev.state != ES.PROCESSING:
                # Already finished (e.g. resolved by an operator): nothing to do.
                queue.succeed(s, c)
                return
            ev.attempts += 1

        with sessions.begin() as s:
            ev = _load(s, c)
            assert ev is not None
            partner = s.get(Partner, ev.partner_id)
            assert partner is not None
            outcome = service.normalize(s, storage, settings, ev, partner)
            ev.normalized_outcome = outcome
            ev.processed_at = utcnow()
            ev.last_error_category = ev.last_error_code = None
            service.strip_content(ev)
            service.transition(s, ev, ES.PROCESSED, outcome, _actor(ev.tenant_id))
            audit.record(
                s,
                _actor(ev.tenant_id),
                "inbound_event.processed",
                entity_type="inbound_event",
                entity_id=ev.id,
                from_state=ES.PROCESSING,
                to_state=ES.PROCESSED,
                details={
                    "outcome": outcome,
                    "document_id": str(ev.document_id) if ev.document_id else None,
                    "document_version_id": (
                        str(ev.document_version_id) if ev.document_version_id else None
                    ),
                },
            )
            queue.succeed(s, c)
        log.info("inbound_event_processed", extra={"job_id": str(c.job_id), "outcome": outcome})
    except queue.StaleClaim:
        log.warning("inbound_event_stale_claim", extra={"job_id": str(c.job_id)})
    except service.PermanentEventError as exc:
        _fail(sessions, settings, c, permanent=True, code=exc.code)
    except AppError as exc:
        _fail(sessions, settings, c, permanent=exc.status < 500, code=exc.code)
    except (StorageError, DBAPIError, RedisError, OSError) as exc:
        _fail(sessions, settings, c, permanent=False, code=type(exc).__name__.lower()[:64])
