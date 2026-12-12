import hashlib
import io
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError

from intakeflow.core.clock import utcnow
from intakeflow.core.db import get_sessionmaker
from intakeflow.documents import service
from intakeflow.documents.models import Document, LifecycleEvent
from intakeflow.jobs.models import ProcessingJob
from intakeflow.storage.base import StorageError
from intakeflow.storage.deps import get_storage, storage_from_settings
from intakeflow.worker import drain

from . import fixtures
from .helpers import GLOBEX, INTAKE, INTEGRATIONS, REVIEWER, login


def upload(
    client: TestClient,
    data: bytes | None = None,
    name: str = "claim.pdf",
    mime: str = "application/pdf",
    who: str = INTAKE,
    tenant: str = "acme-insurance",
    **extra: str,
):  # type: ignore[no-untyped-def]
    headers = login(client, who, tenant)
    if "idempotency_key" in extra:
        headers["Idempotency-Key"] = extra.pop("idempotency_key")
    return client.post(
        "/api/v1/documents",
        files={"file": (name, data if data is not None else fixtures.pdf(), mime)},
        data=extra,
        headers=headers,
    )


def doc_count() -> int:
    with get_sessionmaker()() as s:
        return int(s.scalar(select(func.count()).select_from(Document)) or 0)


def unique_pdf() -> bytes:
    # Different bytes each call so duplicate detection doesn't interfere.
    w = PdfWriter()
    w.add_blank_page(width=612, height=792)
    w.add_metadata({"/Title": uuid.uuid4().hex})
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


# --- valid upload ------------------------------------------------------------------------


def test_valid_upload_is_accepted_and_queued(client: TestClient, seeded: None) -> None:
    r = upload(client, unique_pdf(), external_reference="BRK-2026-0001")
    assert r.status_code == 202, r.text
    body = r.json()
    assert r.headers["location"] == f"/api/v1/documents/{body['id']}"
    assert body["status"] == "queued" and body["processing_state"] == "queued"
    assert body["review_state"] == "not_started" and body["delivery_state"] == "not_ready"
    assert body["current_version"]["file"]["mime_type"] == "application/pdf"
    with get_sessionmaker()() as s:
        jobs = s.scalars(
            select(ProcessingJob).where(
                ProcessingJob.payload["document_version_id"].as_string()
                == body["current_version"]["id"]
            )
        ).all()
        assert [j.status for j in jobs] == ["queued"]
        states = [
            (e.from_state, e.to_state)
            for e in s.scalars(
                select(LifecycleEvent)
                .where(LifecycleEvent.document_id == uuid.UUID(body["id"]))
                .order_by(LifecycleEvent.created_at)
            )
        ]
        assert states == [(None, "received"), ("received", "queued")]


def test_upload_requires_permission(client: TestClient, seeded: None) -> None:
    assert upload(client, who=REVIEWER).status_code == 403
    assert upload(client, who=INTEGRATIONS).status_code == 403


@pytest.mark.parametrize(
    ("data", "name", "mime", "status", "code"),
    [
        (b"", "a.pdf", "application/pdf", 422, "empty_file"),
        (b"%PDF-1.4 broken", "a.pdf", "application/pdf", 422, "corrupt_document"),
        (b"PK\x03\x04zip", "a.docx", "application/zip", 415, "unsupported_media_type"),
    ],
)
def test_invalid_uploads_create_nothing(
    client: TestClient, seeded: None, data: bytes, name: str, mime: str, status: int, code: str
) -> None:
    before = doc_count()
    r = upload(client, data, name, mime)
    assert (r.status_code, r.json()["code"]) == (status, code)
    assert doc_count() == before


def test_oversized_upload(client: TestClient, seeded: None, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from intakeflow.core import config

    monkeypatch.setenv("INTAKEFLOW_MAX_UPLOAD_BYTES", "2048")
    config.get_settings.cache_clear()
    r = upload(client, fixtures.pdf(1) + b"\n%" + b"x" * 5000)
    assert r.status_code == 413 and r.json()["code"] == "payload_too_large"


# --- infrastructure failures ------------------------------------------------------------


class BrokenStorage:
    backend = "broken"

    def put(self, key: str, data: bytes) -> None:
        raise StorageError("OSError")

    def read(self, key: str) -> bytes:
        raise StorageError("OSError")


def test_storage_failure_returns_503_and_creates_nothing(client: TestClient, seeded: None) -> None:
    client.app.dependency_overrides[get_storage] = lambda: BrokenStorage()  # type: ignore[attr-defined]
    before = doc_count()
    r = upload(client, unique_pdf())
    assert r.status_code == 503 and r.json()["code"] == "storage_unavailable"
    assert doc_count() == before


def test_database_failure_during_job_creation_leaves_no_queued_document(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*a: object, **k: object) -> None:
        raise OperationalError("INSERT", {}, Exception("connection lost"))

    monkeypatch.setattr(service.queue, "enqueue", boom)
    before = doc_count()
    data = unique_pdf()
    r = upload(client, data)
    assert r.status_code == 503 and r.json()["code"] == "database_unavailable"
    assert doc_count() == before  # nothing half-created, nothing "queued" without a job

    # The file was written before the transaction failed; the sweep removes it.
    storage = storage_from_settings()
    with get_sessionmaker()() as s:
        removed = service.sweep_orphans(s, storage, older_than=utcnow() + timedelta(seconds=1))
    assert any(k.endswith(hashlib.sha256(data).hexdigest()) for k in removed)


def test_redis_down_still_accepts_and_work_is_not_lost(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from redis import Redis

    from intakeflow.jobs import queue

    monkeypatch.setattr(
        queue,
        "get_redis",
        lambda: Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.1),
    )
    r = upload(client, unique_pdf())
    assert r.status_code == 202
    drain("processing")
    doc = client.get(f"/api/v1/documents/{r.json()['id']}", headers=login(client, INTAKE)).json()
    assert doc["processing_state"] == "processed"


# --- duplicate policy and idempotency -----------------------------------------------------


def test_identical_content_is_flagged_not_merged(client: TestClient, seeded: None) -> None:
    data = unique_pdf()
    first = upload(client, data).json()
    second = upload(client, data).json()
    assert second["id"] != first["id"]
    assert second["possible_duplicate_of"] == first["id"]
    assert first["possible_duplicate_of"] is None


def test_duplicate_detection_is_tenant_scoped(client: TestClient, seeded: None) -> None:
    data = unique_pdf()
    upload(client, data)
    other = upload(client, data, who=GLOBEX, tenant="globex-claims").json()
    assert other["possible_duplicate_of"] is None


def test_duplicate_window_zero_disables_flag(client: TestClient, seeded: None, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from intakeflow.core import config

    data = unique_pdf()
    upload(client, data)
    monkeypatch.setenv("INTAKEFLOW_DUPLICATE_WINDOW_DAYS", "0")
    config.get_settings.cache_clear()
    assert upload(client, data).json()["possible_duplicate_of"] is None


def test_idempotency_key_replays_and_conflicts(client: TestClient, seeded: None) -> None:
    key = f"broker-{uuid.uuid4().hex}"
    data = unique_pdf()
    first = upload(client, data, idempotency_key=key)
    again = upload(client, data, idempotency_key=key)
    assert first.status_code == 202 and again.status_code == 200
    assert again.headers["idempotent-replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]
    conflict = upload(client, unique_pdf(), idempotency_key=key)
    assert conflict.status_code == 409 and conflict.json()["code"] == "idempotency_conflict"


def test_invalid_idempotency_key_rejected(client: TestClient, seeded: None) -> None:
    assert upload(client, idempotency_key="bad key!").status_code == 422


# --- download authorization ------------------------------------------------------------


def test_download_authorization(client: TestClient, seeded: None) -> None:
    data = unique_pdf()
    doc = upload(client, data).json()
    url = f"/api/v1/documents/{doc['id']}/versions/{doc['current_version']['id']}/content"

    ok = client.get(url, headers=login(client, REVIEWER))
    assert ok.status_code == 200 and ok.content == data
    assert ok.headers["x-content-type-options"] == "nosniff"
    assert ok.headers["content-disposition"].startswith("attachment;")

    assert client.get(url, headers=login(client, INTEGRATIONS)).status_code == 403
    assert client.get(url, headers=login(client, GLOBEX, "globex-claims")).status_code == 404
    assert client.get(url).status_code == 401

    other_version = f"/api/v1/documents/{doc['id']}/versions/{uuid.uuid4()}/content"
    assert client.get(other_version, headers=login(client, REVIEWER)).status_code == 404


def test_cross_tenant_document_is_not_found(client: TestClient, seeded: None) -> None:
    doc = upload(client, unique_pdf()).json()
    r = client.get(f"/api/v1/documents/{doc['id']}", headers=login(client, GLOBEX, "globex-claims"))
    assert r.status_code == 404
    listing = client.get("/api/v1/documents", headers=login(client, GLOBEX, "globex-claims")).json()
    assert doc["id"] not in {d["id"] for d in listing["items"]}


# --- processing, reprocessing, preservation -----------------------------------------------


def test_worker_processes_queued_document(client: TestClient, seeded: None) -> None:
    doc = upload(client, unique_pdf()).json()
    drain("processing")
    versions = client.get(
        f"/api/v1/documents/{doc['id']}/versions", headers=login(client, INTAKE)
    ).json()
    assert versions[0]["processing_state"] == "processed"
    [attempt] = versions[0]["attempts"]
    assert attempt["status"] == "succeeded" and attempt["processing_version"].startswith(
        "pipeline-"
    )


def test_reprocessing_creates_new_attempt_and_keeps_old(client: TestClient, seeded: None) -> None:
    intake = login(client, INTAKE)
    doc = upload(client, unique_pdf()).json()
    drain("processing")
    r = client.post(
        f"/api/v1/documents/{doc['id']}/process", json={"reason": "rule update"}, headers=intake
    )
    assert r.status_code == 202 and r.json()["processing_state"] == "queued"
    again = client.post(
        f"/api/v1/documents/{doc['id']}/process", json={"reason": "double click"}, headers=intake
    )
    assert again.status_code == 409 and again.json()["code"] == "already_queued"
    drain("processing")
    [v] = client.get(f"/api/v1/documents/{doc['id']}/versions", headers=intake).json()
    assert [a["attempt_number"] for a in v["attempts"]] == [1, 2]
    assert all(a["status"] == "succeeded" for a in v["attempts"])


def test_reprocess_requires_permission(client: TestClient, seeded: None) -> None:
    doc = upload(client, unique_pdf()).json()
    drain("processing")
    r = client.post(
        f"/api/v1/documents/{doc['id']}/process",
        json={"reason": "try"},
        headers=login(client, REVIEWER),
    )
    assert r.status_code == 403


def test_new_version_upload(client: TestClient, seeded: None) -> None:
    intake = login(client, INTAKE)
    doc = upload(client, unique_pdf()).json()
    r = client.post(
        f"/api/v1/documents/{doc['id']}/versions",
        files={"file": ("corrected.pdf", unique_pdf(), "application/pdf")},
        headers=intake,
    )
    assert r.status_code == 202
    assert r.json()["current_version"]["version_number"] == 2
    versions = client.get(f"/api/v1/documents/{doc['id']}/versions", headers=intake).json()
    assert [v["version_number"] for v in versions] == [1, 2]


# --- listing, timeline, archive ----------------------------------------------------------


def test_listing_filters_and_pagination(client: TestClient, seeded: None) -> None:
    ref = f"REF-{uuid.uuid4().hex[:8]}"
    for _ in range(3):
        upload(client, unique_pdf(), external_reference=ref)
    intake = login(client, INTAKE)
    page = client.get("/api/v1/documents", params={"q": ref, "limit": 2}, headers=intake).json()
    assert len(page["items"]) == 2 and page["next_cursor"]
    rest = client.get(
        "/api/v1/documents",
        params={"q": ref, "limit": 2, "cursor": page["next_cursor"]},
        headers=intake,
    ).json()
    assert len(rest["items"]) == 1
    queued = client.get(
        "/api/v1/documents", params={"q": ref, "status": "queued"}, headers=intake
    ).json()
    assert len(queued["items"]) == 3
    assert (
        client.get(
            "/api/v1/documents", params={"q": ref, "status": "delivered"}, headers=intake
        ).json()["items"]
        == []
    )


def test_timeline_merges_lifecycle_and_audit(client: TestClient, seeded: None) -> None:
    doc = upload(client, unique_pdf()).json()
    drain("processing")
    tl = client.get(f"/api/v1/documents/{doc['id']}/timeline", headers=login(client, INTAKE)).json()
    kinds = [(e["kind"], e.get("to_state"), e.get("action")) for e in tl]
    assert ("audit", "queued", "document.uploaded") in kinds
    lifecycle = [e["to_state"] for e in tl if e["kind"] == "lifecycle"]
    # a blank PDF has no text layer, so classification holds it for review
    assert lifecycle == ["received", "queued", "processing", "processed", "review_required"]


def test_archive(client: TestClient, seeded: None) -> None:
    intake = login(client, INTAKE)
    doc = upload(client, unique_pdf()).json()
    r = client.post(
        f"/api/v1/documents/{doc['id']}/archive", json={"reason": "test data"}, headers=intake
    )
    assert r.status_code == 200 and r.json()["status"] == "archived"
    listed = client.get("/api/v1/documents", headers=intake).json()["items"]
    assert doc["id"] not in {d["id"] for d in listed}


def test_correlation_id_flows_to_document_and_job(client: TestClient, seeded: None) -> None:
    headers = {**login(client, INTAKE), "X-Correlation-ID": "broker-corr-777"}
    r = client.post(
        "/api/v1/documents",
        files={"file": ("c.pdf", unique_pdf(), "application/pdf")},
        headers=headers,
    )
    assert r.json()["correlation_id"] == "broker-corr-777"
    with get_sessionmaker()() as s:
        n = s.scalar(
            text("SELECT count(*) FROM processing_jobs WHERE correlation_id = 'broker-corr-777'")
        )
    assert n == 1
