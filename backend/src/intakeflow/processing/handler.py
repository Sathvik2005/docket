"""Worker handler for `process_document_version` jobs.

Three short transactions, each fenced by the job's claim token:
1. start: mark the version processing and open an attempt row;
2. (outside a transaction) run the pipeline, heartbeating the lease;
3. finish: record success or failure on the attempt, version and job.
A stale claim at any point aborts that transaction; the newer claim wins.
"""

import logging
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from intakeflow.audit.service import Actor
from intakeflow.core.clock import utcnow
from intakeflow.core.config import Settings
from intakeflow.documents.lifecycle import record_transition
from intakeflow.documents.models import DocumentVersion, ProcessingAttempt, StoredFile
from intakeflow.documents.states import ProcessingState as PS
from intakeflow.extraction import persist
from intakeflow.jobs import queue
from intakeflow.processing import pipeline
from intakeflow.storage.base import Storage
from intakeflow.usage import service as usage_service

log = logging.getLogger(__name__)
SYSTEM = Actor("system", "worker", None)


def _actor(tenant_id: uuid.UUID) -> Actor:
    return Actor("system", "worker", tenant_id)


def _transition(s: Session, v: DocumentVersion, to: str, cause: str) -> None:
    record_transition(
        s,
        tenant_id=v.tenant_id,
        document_id=v.document_id,
        entity_type="document_version",
        entity_id=v.id,
        machine="processing",
        from_state=v.processing_state,
        to_state=to,
        cause=cause,
        actor=_actor(v.tenant_id),
    )
    v.processing_state = to


def _start(s: Session, claim: queue.Claim) -> tuple[uuid.UUID, uuid.UUID]:
    queue.assert_current(s, claim)
    version_id = uuid.UUID(claim.payload["document_version_id"])
    v = s.get(DocumentVersion, version_id, with_for_update=True)
    if v is None:
        raise pipeline.PermanentError("version_missing", "Document version no longer exists")
    # Attempts left 'running' by an earlier, now-expired claim are closed out.
    s.execute(
        update(ProcessingAttempt)
        .where(
            ProcessingAttempt.document_version_id == v.id,
            ProcessingAttempt.status == "running",
            ProcessingAttempt.claim_token < claim.token,
        )
        .values(status="abandoned", finished_at=utcnow(), error_code="lease_expired")
    )
    if v.processing_state == PS.PROCESSING:
        _transition(s, v, PS.QUEUED, "lease_expired")
    _transition(s, v, PS.PROCESSING, "worker_claimed")
    number = (
        s.scalar(
            select(func.coalesce(func.max(ProcessingAttempt.attempt_number), 0)).where(
                ProcessingAttempt.document_version_id == v.id
            )
        )
        or 0
    ) + 1
    attempt = ProcessingAttempt(
        tenant_id=v.tenant_id,
        document_version_id=v.id,
        job_id=claim.job_id,
        claim_token=claim.token,
        attempt_number=number,
        processing_version=pipeline.PIPELINE_VERSION,
        status="running",
        correlation_id=claim.correlation_id,
    )
    s.add(attempt)
    s.flush()
    return v.id, attempt.id


def handle(
    claim: queue.Claim, sessions: sessionmaker[Session], storage: Storage, settings: Settings
) -> None:
    try:
        with sessions.begin() as s:
            version_id, attempt_id = _start(s, claim)
    except queue.StaleClaim:
        log.warning("job_claim_stale_at_start", extra={"job_id": str(claim.job_id)})
        return
    except pipeline.PermanentError as exc:
        with sessions.begin() as s:
            queue.kill(s, claim, error_category="permanent", error_code=exc.code)
        return

    stage_reached = "start"
    error: pipeline.StageError | None = None
    with sessions() as s:
        v = s.get(DocumentVersion, version_id)
        assert v is not None
        stored = s.get(StoredFile, v.stored_file_id)
        assert stored is not None
        schemas = persist.snapshot_schemas(s, v.tenant_id)
        s.expunge_all()
    ctx = pipeline.PipelineContext(
        version=v,
        stored_file=stored,
        storage=storage,
        schemas=schemas,
        received_on=v.created_at.date(),
    )

    def on_stage(name: str) -> None:
        nonlocal stage_reached
        stage_reached = name
        with sessions.begin() as hs:
            queue.heartbeat(hs, claim, settings.job_lease_s)

    try:
        stage_reached = pipeline.run(ctx, on_stage)
    except queue.StaleClaim:
        log.warning("job_claim_stale_during_run", extra={"job_id": str(claim.job_id)})
        return
    except pipeline.StageError as exc:
        error = exc
    except Exception as exc:  # unexpected bugs are treated as transient, bounded by max_attempts
        log.exception("pipeline_unexpected_error", extra={"job_id": str(claim.job_id)})
        error = pipeline.TransientError("unexpected_error", type(exc).__name__)

    try:
        with sessions.begin() as s:
            _finish(s, claim, version_id, attempt_id, stage_reached, ctx, error, settings)
    except queue.StaleClaim:
        log.warning("job_claim_stale_at_finish", extra={"job_id": str(claim.job_id)})


def _finish(
    s: Session,
    claim: queue.Claim,
    version_id: uuid.UUID,
    attempt_id: uuid.UUID,
    stage_reached: str,
    ctx: pipeline.PipelineContext,
    error: pipeline.StageError | None,
    settings: Settings,
) -> None:
    queue.assert_current(s, claim)
    v = s.get(DocumentVersion, version_id, with_for_update=True)
    attempt = s.get(ProcessingAttempt, attempt_id)
    assert v is not None and attempt is not None
    attempt.finished_at = utcnow()
    attempt.stage_reached = stage_reached
    attempt.provider_usage = ctx.usage
    usage_service.record_attempt(s, attempt, ctx.usage)
    attempt.processing_version = ctx.processing_version[:100]
    if error is None:
        attempt.status = "succeeded"
        _transition(s, v, PS.PROCESSED, "pipeline_succeeded")
        persist.persist(s, v, attempt, ctx, _actor(v.tenant_id))
        queue.succeed(s, claim)
        log.info(
            "processing_succeeded",
            extra={"document_version_id": str(v.id), "attempt": attempt.attempt_number},
        )
        return
    attempt.status = "failed"
    attempt.error_code = error.code
    attempt.error_detail_safe = error.safe_detail[:500]
    if isinstance(error, pipeline.TransientError):
        attempt.error_category = "transient"
        outcome = queue.retry_or_kill(
            s,
            claim,
            error_code=error.code,
            delay_s=queue.backoff_s(claim.attempts, settings.retry_base_s, settings.retry_cap_s),
        )
        _transition(
            s,
            v,
            PS.QUEUED if outcome == "queued" else PS.FAILED,
            "retry_scheduled" if outcome == "queued" else "retries_exhausted",
        )
    else:
        attempt.error_category = "permanent"
        queue.kill(s, claim, error_category="permanent", error_code=error.code)
        _transition(s, v, PS.FAILED, "permanent_failure")
    log.warning(
        "processing_failed",
        extra={
            "document_version_id": str(v.id),
            "attempt": attempt.attempt_number,
            "error_code": error.code,
            "error_category": attempt.error_category,
        },
    )
