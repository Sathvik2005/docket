from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from docket.core.config import get_settings
from docket.identity import oidc
from tests.helpers import ADMIN

ISSUER, AUDIENCE = "https://idp.example", "docket-api"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def mint(key: Any = KEY, **overrides: Any) -> str:
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "exp": int(time.time()) + 300,
        "email": ADMIN,
        "tenant": "acme-insurance",
    } | overrides
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})


@pytest.fixture
def oidc_client(env: None, seeded: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    from docket.main import create_app

    monkeypatch.setenv("DOCKET_AUTH_MODE", "oidc")
    monkeypatch.setenv("DOCKET_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("DOCKET_OIDC_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("DOCKET_OIDC_JWKS_URL", f"{ISSUER}/jwks.json")
    get_settings.cache_clear()
    # The IdP's key set is faked: the token's own signature is still verified for real.
    monkeypatch.setattr(oidc, "_signing_key", lambda _t, _s: KEY.public_key())
    with TestClient(create_app(), raise_server_exceptions=False) as c:
        yield c
    get_settings.cache_clear()


def get_me(c: TestClient, token: str) -> int:
    return c.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code


def test_valid_token_maps_to_the_provisioned_user(oidc_client: TestClient) -> None:
    r = oidc_client.get("/api/v1/me", headers={"Authorization": f"Bearer {mint()}"})
    assert r.status_code == 200 and r.json()["email"] == ADMIN


@pytest.mark.parametrize(
    "token",
    [
        mint(OTHER_KEY),  # signed by someone else
        mint(exp=int(time.time()) - 3600),  # expired
        mint(aud="another-api"),
        mint(iss="https://evil.example"),
        mint(email="nobody@acme.example"),  # not provisioned in Docket
        mint(tenant="globex-insurance-does-not-exist"),
        mint(email_verified=False),
        "garbage",
    ],
)
def test_bad_tokens_are_refused(oidc_client: TestClient, token: str) -> None:
    assert get_me(oidc_client, token) == 401


def test_local_dev_tokens_are_not_accepted_in_oidc_mode(oidc_client: TestClient) -> None:
    assert oidc_client.post(
        "/api/v1/auth/dev-token", json={"tenant": "acme-insurance", "email": ADMIN}
    ).status_code in (
        403,
        404,
    )


def test_oidc_mode_requires_its_settings(monkeypatch: pytest.MonkeyPatch, env: None) -> None:
    monkeypatch.setenv("DOCKET_AUTH_MODE", "oidc")
    get_settings.cache_clear()
    try:
        with pytest.raises(ValueError, match="DOCKET_OIDC_ISSUER"):
            get_settings()
    finally:
        get_settings.cache_clear()
