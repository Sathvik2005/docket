"""OpenID Connect bearer-token verification (AUTH_MODE=oidc).

The identity provider proves who the caller is; Docket still decides what they may do. A
verified token is mapped to a provisioned `User` by email within a tenant, and roles and
permissions come only from Docket's own database. Tokens for unknown or inactive users are
refused, and nothing is auto-provisioned.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import jwt
from jwt import PyJWKClient

from docket.core.config import Settings

log = logging.getLogger(__name__)

ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "PS256"]


class InvalidOidcToken(Exception):
    pass


@dataclass(frozen=True)
class OidcIdentity:
    email: str
    tenant_slug: str | None


@lru_cache
def _jwks_client(url: str) -> PyJWKClient:
    # PyJWKClient caches keys and refetches when it sees an unknown key id.
    return PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=5)


def _signing_key(token: str, settings: Settings) -> Any:
    return _jwks_client(settings.oidc_jwks_url).get_signing_key_from_jwt(token).key


def verify(token: str, settings: Settings) -> OidcIdentity:
    try:
        claims = jwt.decode(
            token,
            _signing_key(token, settings),
            algorithms=ALGORITHMS,
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iss", "aud"]},
            leeway=30,
        )
    except (jwt.PyJWTError, OSError) as exc:
        log.info("oidc_token_rejected", extra={"error_type": type(exc).__name__})
        raise InvalidOidcToken("rejected") from exc
    email = claims.get(settings.oidc_email_claim)
    if not isinstance(email, str) or not email or claims.get("email_verified") is False:
        raise InvalidOidcToken("no verified email")
    tenant = settings.oidc_default_tenant or claims.get(settings.oidc_tenant_claim)
    return OidcIdentity(
        email=email.lower(), tenant_slug=tenant if isinstance(tenant, str) else None
    )
