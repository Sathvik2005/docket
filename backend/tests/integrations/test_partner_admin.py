from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from docket.integrations.settings import get_webhook_settings
from tests.helpers import ADMIN, REVIEWER, login

from .conftest import send

NEW = {"slug": "contoso-claims", "name": "Contoso Claims (fictional)"}
OTHER = {"slug": "fabrikam-claims", "name": "Fabrikam Claims (fictional)"}


def test_create_and_update_partner(client: TestClient, seeded: None) -> None:
    h = login(client, ADMIN)
    r = client.post(
        "/api/v1/integrations", json=NEW | {"inbound_hmac_secret_ref": "CONTOSO_SECRET"}, headers=h
    )
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["webhook_url"] == "/api/v1/webhooks/contoso-claims" and p["version"] == 1

    ok = client.patch(
        f"/api/v1/integrations/{p['id']}",
        json={"expected_version": 1, "is_enabled": False},
        headers=h,
    )
    assert ok.status_code == 200 and ok.json()["is_enabled"] is False
    stale = client.patch(
        f"/api/v1/integrations/{p['id']}", json={"expected_version": 1, "name": "x"}, headers=h
    )
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"


def test_partner_validation_and_permissions(client: TestClient, seeded: None) -> None:
    h = login(client, ADMIN)
    assert client.post("/api/v1/integrations", json=OTHER, headers=h).status_code == 201
    dup = client.post("/api/v1/integrations", json=OTHER, headers=h)
    assert dup.status_code == 409 and dup.json()["code"] == "partner_slug_taken"
    bad = client.post(
        "/api/v1/integrations",
        json={"slug": "other-partner", "name": "n", "auth_secret_ref": "not a name!"},
        headers=h,
    )
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_secret_ref"
    assert (
        client.post("/api/v1/integrations", json=NEW, headers=login(client, REVIEWER)).status_code
        == 403
    )
    assert login(client, ADMIN)  # admins hold integrations:manage too


def test_webhook_rate_limit_answers_429_with_retry_after(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCKET_WEBHOOK_RATE_LIMIT_PER_MIN", "2")
    get_webhook_settings.cache_clear()
    try:
        codes = [send(client, {"event_id": f"e{i}"}).status_code for i in range(4)]
    finally:
        get_webhook_settings.cache_clear()
    assert codes[2:] == [429, 429]
    limited = send(client, {"event_id": "e9"})
    assert limited.headers["retry-after"].isdigit() and limited.json()["code"] == "rate_limited"
