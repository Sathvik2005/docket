import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from intakeflow.core.clock import utcnow
from intakeflow.identity import tokens

from .conftest import TEST_SECRET


def _login(client: TestClient, email: str = "reviewer@acme.example") -> str:
    r = client.post("/api/v1/auth/dev-token", json={"tenant": "acme-insurance", "email": email})
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


def test_me_requires_authentication(client: TestClient) -> None:
    r = client.get("/api/v1/me")
    assert r.status_code == 401
    assert r.json()["code"] == "unauthenticated"


def test_me_returns_seeded_user(client: TestClient, seeded: None) -> None:
    token = _login(client)
    r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["email"] == "reviewer@acme.example"


def test_unknown_user_cannot_get_token(client: TestClient, seeded: None) -> None:
    r = client.post(
        "/api/v1/auth/dev-token", json={"tenant": "acme-insurance", "email": "x@y.example"}
    )
    assert r.status_code == 401


@pytest.mark.parametrize("header", ["Bearer garbage", "Bearer a.b", "Basic abc", "Bearer "])
def test_malformed_tokens_rejected(client: TestClient, header: str) -> None:
    assert client.get("/api/v1/me", headers={"Authorization": header}).status_code == 401


def test_forged_and_expired_tokens_rejected(client: TestClient, seeded: None) -> None:
    good = _login(client)
    forged = tokens.issue(uuid.uuid4(), "another-secret-" + "y" * 32, 3600)
    expired = tokens.issue(uuid.uuid4(), TEST_SECRET, 60, now=utcnow() - timedelta(hours=2))
    tampered = good[:-2] + ("AA" if not good.endswith("AA") else "BB")
    for t in (forged, expired, tampered):
        assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {t}"}).status_code == 401


def test_dev_token_disabled_outside_local(client: TestClient, seeded: None, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from intakeflow.core import config

    monkeypatch.setenv("INTAKEFLOW_ENVIRONMENT", "production")
    config.get_settings.cache_clear()
    r = client.post(
        "/api/v1/auth/dev-token", json={"tenant": "acme-insurance", "email": "admin@acme.example"}
    )
    assert r.status_code == 404


def test_placeholder_secret_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    from intakeflow.core.config import Settings

    monkeypatch.setenv("INTAKEFLOW_AUTH_SECRET", "change-me-" + "z" * 32)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://a.example", ["http://a.example"]),
        ("http://a.example, http://b.example", ["http://a.example", "http://b.example"]),
        ('["http://a.example"]', ["http://a.example"]),
        ("[http://a.example]", None),  # what a shell leaves of a quoted JSON list: rejected
    ],
)
def test_cors_origins_parsing(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: list[str] | None
) -> None:
    from intakeflow.core.config import Settings

    monkeypatch.setenv("INTAKEFLOW_AUTH_SECRET", "s" * 40)
    monkeypatch.setenv("INTAKEFLOW_CORS_ORIGINS", raw)
    if expected is None:
        with pytest.raises(ValueError):
            Settings()
    else:
        assert Settings().cors_origins == expected
