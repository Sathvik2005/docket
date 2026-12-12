"""Local development tokens: base64url(json payload).base64url(HMAC-SHA256).

Development only. Production should replace this with an OIDC provider; the
`Principal` dependency is the only thing the rest of the app relies on.
"""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta

from intakeflow.core.clock import utcnow


class InvalidToken(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def issue(user_id: uuid.UUID, secret: str, ttl_s: int, now: datetime | None = None) -> str:
    now = now or utcnow()
    payload = {"sub": str(user_id), "exp": int((now + timedelta(seconds=ttl_s)).timestamp())}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify(token: str, secret: str, now: datetime | None = None) -> uuid.UUID:
    try:
        body, sig = token.split(".")
        expected = _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            raise InvalidToken("bad signature")
        payload = json.loads(_unb64(body))
        if int(payload["exp"]) < int((now or utcnow()).timestamp()):
            raise InvalidToken("expired")
        return uuid.UUID(payload["sub"])
    except InvalidToken:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise InvalidToken("malformed") from exc
