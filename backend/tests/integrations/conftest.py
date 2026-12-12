"""Fixtures for inbound webhooks. The routers are mounted on the real app here; the main
thread mounts them in `main.py` on merge."""

import base64
import hashlib
import io
import json
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

SECRET = "whsec-test-" + "w" * 32
SECRET_ENV = "INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET"
SLUG = "northwind-broker"
URL = f"/api/v1/webhooks/{SLUG}"


@pytest.fixture
def wh_env(env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from intakeflow.integrations.settings import get_webhook_settings

    monkeypatch.setenv(SECRET_ENV, SECRET)
    get_webhook_settings.cache_clear()
    yield
    get_webhook_settings.cache_clear()


@pytest.fixture
def client(wh_env: None) -> Iterator[TestClient]:
    from intakeflow.main import create_app

    app = create_app()
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def unique_pdf() -> bytes:
    w = PdfWriter()
    w.add_blank_page(width=612, height=792)
    w.add_metadata({"/Title": uuid.uuid4().hex})
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def event(
    *,
    event_id: str | None = None,
    claim_reference: str | None = None,
    content: bytes | None = None,
    event_type: str = "claim.document_submitted",
    **top: Any,
) -> dict[str, Any]:
    content = unique_pdf() if content is None else content
    data: dict[str, Any] = {
        "claim_reference": claim_reference or f"CLM-{uuid.uuid4().hex[:10]}",
        "policy_reference": "POL-778812",
        "document": {
            "filename": "claim-form.pdf",
            "content_type": "application/pdf",
            "content_base64": base64.b64encode(content).decode(),
            "sha256": hashlib.sha256(content).hexdigest(),
        },
    }
    if event_type == "partner.ping":
        data = {"note": "hello"}
    return {
        "event_id": event_id or f"evt_{uuid.uuid4().hex}",
        "event_type": event_type,
        "occurred_at": "2026-10-26T12:00:00Z",
        "data": data,
        **top,
    }


def raw(body: dict[str, Any]) -> bytes:
    return json.dumps(body, separators=(",", ":")).encode()


def send(
    client: TestClient,
    body: dict[str, Any] | bytes,
    *,
    event_id: str | None = None,
    ts: int | None = None,
    secret: str = SECRET,
    headers: dict[str, str] | None = None,
    url: str = URL,
) -> Any:
    from intakeflow.integrations import signing

    data = body if isinstance(body, bytes) else raw(body)
    eid = event_id if event_id is not None else (body["event_id"] if isinstance(body, dict) else "")
    h = signing.headers(secret, data, eid, int(time.time()) if ts is None else ts)
    h.update(headers or {})
    return client.post(url, content=data, headers=h)


def drain_inbound() -> int:
    from intakeflow.worker import drain

    return drain("inbound")
