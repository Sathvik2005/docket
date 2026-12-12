"""Webhook signature scheme (demo HMAC, docs/integrations/webhooks.md).

    signed_payload = f"{X-IntakeFlow-Timestamp}." + raw_body_bytes
    X-IntakeFlow-Signature: v1=hex(HMAC-SHA256(secret, signed_payload))

Several `v1=` entries separated by commas are accepted so a partner can sign
with an old and a new secret while rotating. Comparison is constant-time.
"""

import hashlib
import hmac
import re
import time

SCHEME = "v1"
_TIMESTAMP = re.compile(r"^\d{1,12}$")
_ENTRY = re.compile(r"^v1=([0-9a-f]{64})$")


def sign(secret: str, timestamp: int | str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"{SCHEME}={mac.hexdigest()}"


def headers(
    secret: str, body: bytes, event_id: str, timestamp: int | None = None
) -> dict[str, str]:
    """Headers a partner sends. Used by tests and the demo sender."""
    ts = int(time.time()) if timestamp is None else timestamp
    return {
        "Content-Type": "application/json",
        "X-IntakeFlow-Timestamp": str(ts),
        "X-IntakeFlow-Signature": sign(secret, ts, body),
        "X-IntakeFlow-Event-Id": event_id,
    }


def parse_timestamp(value: str | None) -> int | None:
    if value is None or not _TIMESTAMP.match(value.strip()):
        return None
    return int(value.strip())


def verify(secret: str, timestamp: str, body: bytes, header: str) -> bool:
    expected = sign(secret, timestamp, body).split("=", 1)[1]
    ok = False
    for part in header.split(",")[:5]:
        m = _ENTRY.match(part.strip().lower())
        # Evaluate every entry so timing does not reveal which one matched.
        if m is not None and hmac.compare_digest(m.group(1), expected):
            ok = True
    return ok
