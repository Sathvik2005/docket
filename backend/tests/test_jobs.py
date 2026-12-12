"""Durable job queue and processing worker: retries, failures, leases, stale workers."""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from intakeflow.core.clock import utcnow
from intakeflow.core.config import get_settings
from intakeflow.core.db import get_sessionmaker
from intakeflow.documents.models import DocumentVersion, ProcessingAttempt, StoredFile
from intakeflow.jobs import queue
from intakeflow.jobs.models import ProcessingJob
from intakeflow.processing import handler, pipeline
from intakeflow.storage.deps import storage_from_settings
from intakeflow.worker import drain

from .helpers import INTAKE, login
from .test_documents import unique_pdf, upload


@pytest.fixture
def stages() -> Iterator[list[tuple[str, pipeline.Stage]]]:
    original = list(pipeline.STAGES)
    yield pipeline.STAGES
    pipeline.STAGES[:] = original


def _versions(client: TestClient, doc_id: str) -> list[dict]:  # type: ignore[type-arg]
    return client.get(  # type: ignore[no-any-return]
        f"/api/v1/documents/{doc_id}/versions", headers=login(client, INTAKE)
    ).json()


def _job_for(version_id: str) -> ProcessingJob:
    with get_sessionmaker()() as s:
        job = s.scalars(
            select(ProcessingJob)
            .where(ProcessingJob.payload["document_version_id"].as_string() == version_id)
            .order_by(ProcessingJob.created_at.desc())
        ).first()
        assert job is not None
        return job


def _make_due(job_id: uuid.UUID) -> None:
    with get_sessionmaker().begin() as s:
        s.execute(
            update(ProcessingJob).where(ProcessingJob.id == job_id).values(run_after=utcnow())
        )


def test_permanent_failure_is_visible_and_not_retried(
    client: TestClient, seeded: None, stages: list
) -> None:  # type: ignore[type-arg]
    def bad_layout(ctx: pipeline.PipelineContext) -> None:
        raise pipeline.PermanentError("unsupported_layout", "Layout not supported")

    drain("processing")
    stages.append(("classify", bad_layout))
    doc = upload(client, unique_pdf()).json()
    assert drain("processing") == 1
    [v] = _versions(client, doc["id"])
    assert v["processing_state"] == "failed"
    [a] = v["attempts"]
    assert (a["status"], a["error_category"], a["error_code"], a["stage_reached"]) == (
        "failed",
        "permanent",
        "unsupported_layout",
        "classify",
    )
    job = _job_for(v["id"])
    assert (job.status, job.attempts, job.last_error_code) == ("dead", 1, "unsupported_layout")
    status = client.get(f"/api/v1/documents/{doc['id']}", headers=login(client, INTAKE)).json()
    assert status["status"] == "failed"


def test_transient_failure_retries_then_succeeds(
    client: TestClient, seeded: None, stages: list
) -> None:  # type: ignore[type-arg]
    calls = {"n": 0}

    def flaky(ctx: pipeline.PipelineContext) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise pipeline.TransientError("provider_timeout", "OCR provider timed out")

    stages.append(("ocr", flaky))
    doc = upload(client, unique_pdf()).json()
    drain("processing")
    [v] = _versions(client, doc["id"])
    if v["processing_state"] == "queued":  # backoff not yet elapsed
        _make_due(_job_for(v["id"]).id)
        drain("processing")
        [v] = _versions(client, doc["id"])
    assert v["processing_state"] == "processed"
    assert [(a["status"], a["error_code"]) for a in v["attempts"]] == [
        ("failed", "provider_timeout"),
        ("succeeded", None),
    ]


def test_retries_are_bounded(client: TestClient, seeded: None, stages: list) -> None:  # type: ignore[type-arg]
    def always_down(ctx: pipeline.PipelineContext) -> None:
        raise pipeline.TransientError("provider_unavailable", "Provider unavailable")

    stages.append(("ocr", always_down))
    doc = upload(client, unique_pdf()).json()
    version_id = _versions(client, doc["id"])[0]["id"]
    for _ in range(get_settings().processing_max_attempts + 2):
        _make_due(_job_for(version_id).id)
        drain("processing")
    [v] = _versions(client, doc["id"])
    assert v["processing_state"] == "failed"
    assert len(v["attempts"]) == get_settings().processing_max_attempts
    job = _job_for(version_id)
    assert (job.status, job.last_error_category) == ("dead", "exhausted")


def test_failed_reprocessing_preserves_earlier_success(
    client: TestClient, seeded: None, stages: list
) -> None:  # type: ignore[type-arg]
    doc = upload(client, unique_pdf()).json()
    drain("processing")

    def broken(ctx: pipeline.PipelineContext) -> None:
        raise pipeline.PermanentError("invalid_model_output", "Provider returned invalid output")

    stages.append(("extract", broken))
    client.post(
        f"/api/v1/documents/{doc['id']}/process",
        json={"reason": "new rules"},
        headers=login(client, INTAKE),
    )
    drain("processing")
    [v] = _versions(client, doc["id"])
    assert [a["status"] for a in v["attempts"]] == ["succeeded", "failed"]
    assert v["attempts"][0]["finished_at"] is not None  # first attempt untouched


def test_integrity_mismatch_is_permanent(client: TestClient, seeded: None) -> None:
    doc = upload(client, unique_pdf()).json()
    with get_sessionmaker()() as s:
        v = s.get(DocumentVersion, uuid.UUID(doc["current_version"]["id"]))
        assert v is not None
        f = s.get(StoredFile, v.stored_file_id)
        assert f is not None
    (get_settings().storage_dir / f.storage_key).write_bytes(b"tampered")
    drain("processing")
    [v2] = _versions(client, doc["id"])
    assert v2["processing_state"] == "failed"
    assert v2["attempts"][0]["error_code"] == "integrity_mismatch"


# --- leases and stale workers ----------------------------------------------------------


def _claim(worker: str, lease_s: int = 30) -> queue.Claim:
    with get_sessionmaker().begin() as s:
        c = queue.claim(s, "processing", worker, lease_s)
    assert c is not None
    return c


def _drain_others() -> None:
    drain("processing")


def test_expired_lease_is_reclaimed_and_stale_worker_is_fenced(
    client: TestClient, seeded: None
) -> None:
    _drain_others()
    doc = upload(client, unique_pdf()).json()
    first = _claim("worker-a")
    # worker-a stalls; its lease expires
    with get_sessionmaker().begin() as s:
        s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == first.job_id)
            .values(lease_expires_at=utcnow())
        )
    second = _claim("worker-b")
    assert second.job_id == first.job_id and second.token == first.token + 1

    # worker-a wakes up: none of its writes may land
    with pytest.raises(queue.StaleClaim), get_sessionmaker().begin() as s:
        queue.succeed(s, first)
    with pytest.raises(queue.StaleClaim), get_sessionmaker().begin() as s:
        queue.heartbeat(s, first, 30)

    sessions = get_sessionmaker()
    settings = get_settings()
    handler.handle(second, sessions, storage_from_settings(), settings)
    handler.handle(first, sessions, storage_from_settings(), settings)  # stale: must be a no-op

    [v] = _versions(client, doc["id"])
    assert v["processing_state"] == "processed"
    assert [a["status"] for a in v["attempts"]] == ["succeeded"]
    with sessions() as s:
        job = s.get(ProcessingJob, first.job_id)
        assert job is not None and job.status == "succeeded" and job.claim_token == 2


def test_worker_crash_mid_run_is_recovered(client: TestClient, seeded: None, stages: list) -> None:  # type: ignore[type-arg]
    _drain_others()
    doc = upload(client, unique_pdf()).json()
    crashed = _claim("worker-crashed")
    sessions = get_sessionmaker()
    # Simulate the start transaction having committed, then the process dying.
    with sessions.begin() as s:
        handler._start(s, crashed)
    with sessions.begin() as s:
        s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == crashed.job_id)
            .values(lease_expires_at=utcnow())
        )
    drain("processing")
    [v] = _versions(client, doc["id"])
    assert v["processing_state"] == "processed"
    assert [(a["status"]) for a in v["attempts"]] == ["abandoned", "succeeded"]
    with sessions() as s:
        attempts = s.scalars(
            select(ProcessingAttempt.claim_token)
            .where(ProcessingAttempt.document_version_id == uuid.UUID(v["id"]))
            .order_by(ProcessingAttempt.attempt_number)
        ).all()
    assert attempts == [crashed.token, crashed.token + 1]


def test_concurrent_claims_never_share_a_job(client: TestClient, seeded: None) -> None:
    _drain_others()
    for _ in range(4):
        upload(client, unique_pdf())
    sessions = get_sessionmaker()
    s1, s2 = sessions(), sessions()
    try:
        s1.begin()
        s2.begin()
        a = queue.claim(s1, "processing", "a", 30)
        b = queue.claim(s2, "processing", "b", 30)  # SKIP LOCKED: must not block or duplicate
        assert a is not None and b is not None and a.job_id != b.job_id
        s1.commit()
        s2.commit()
    finally:
        s1.close()
        s2.close()
    _drain_others_with_expired_leases()


def _drain_others_with_expired_leases() -> None:
    with get_sessionmaker().begin() as s:
        s.execute(
            update(ProcessingJob)
            .where(ProcessingJob.status == "leased")
            .values(lease_expires_at=utcnow())
        )
    drain("processing")


def test_unknown_job_kind_goes_dead(env: None) -> None:
    with get_sessionmaker().begin() as s:
        job = queue.enqueue(s, queue="processing", kind="mystery", payload={}, max_attempts=3)
        job_id = job.id
    _drain_others()
    with get_sessionmaker()() as s:
        j = s.get(ProcessingJob, job_id)
        assert j is not None and (j.status, j.last_error_code) == ("dead", "unknown_job_kind")


def test_backoff_has_jitter_and_cap() -> None:
    values = {queue.backoff_s(5, 1.0, 10.0) for _ in range(50)}
    assert len(values) > 1 and all(0 <= v <= 10.0 for v in values)
    assert all(queue.backoff_s(1, 1.0, 10.0) <= 1.0 for _ in range(20))


def test_worker_process_starts_and_drains(env: None) -> None:
    """Run the real worker entry point in a fresh interpreter (catches import/mapping bugs)."""
    import os
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-m", "intakeflow.worker", "--queues", "processing", "--once"],
        env={**os.environ},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert '"worker_stopped"' in result.stdout


def test_redis_wake_up_interrupts_the_poll_wait(env: None) -> None:
    import threading
    import time

    from intakeflow.worker import wait_for_work

    def ring_soon() -> None:
        time.sleep(0.2)
        queue._ring("wake-test")

    threading.Thread(target=ring_soon).start()
    start = time.monotonic()
    woke = wait_for_work(["wake-test"], timeout_s=3.0)
    assert woke and time.monotonic() - start < 1.5


def test_wake_up_is_sent_only_after_the_job_is_visible(
    env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a SAVEPOINT release must not ring before the outer commit."""
    from sqlalchemy import func

    seen: list[int] = []

    def ring(q: str) -> None:
        with get_sessionmaker()() as other:
            seen.append(
                int(
                    other.scalar(
                        select(func.count())
                        .select_from(ProcessingJob)
                        .where(ProcessingJob.queue == q)
                    )
                    or 0
                )
            )

    monkeypatch.setattr(queue, "_ring", ring)
    with get_sessionmaker().begin() as s:
        with s.begin_nested():
            queue.enqueue(s, queue="visibility-test", kind="x", payload={}, max_attempts=1)
        assert seen == []  # not yet: still inside the outer transaction
    assert seen == [1]
