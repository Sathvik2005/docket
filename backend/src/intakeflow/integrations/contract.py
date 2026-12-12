"""Inbound webhook contract: the envelope and the supported event types.

The envelope is signed as a whole. `event_id` must also be sent in the
`X-IntakeFlow-Event-Id` header and the two must match, so the dedupe key is
covered by the signature. Identity and tenant come only from the partner
row resolved from the URL and the verified signature: fields such as
`tenant_id`, `verified` or `source` in a payload are ignored.
"""

import base64
import binascii
import hashlib
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

EVENT_ID_PATTERN = r"^[A-Za-z0-9._:-]{8,128}$"
EventId = Annotated[str, StringConstraints(pattern=EVENT_ID_PATTERN)]
Reference = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{2,99}$")
]

DOCUMENT_SUBMITTED = "claim.document_submitted"
PING = "partner.ping"
SUPPORTED_EVENT_TYPES = frozenset({DOCUMENT_SUBMITTED, PING})


class Envelope(BaseModel):
    # Unknown top-level fields are tolerated (and ignored) for forward compatibility.
    model_config = ConfigDict(extra="ignore")

    event_id: EventId
    event_type: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    occurred_at: AwareDatetime
    data: dict[str, Any]


class Attachment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    content_type: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    content_base64: Annotated[str, StringConstraints(min_length=4)]
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None


class DocumentSubmitted(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_reference: Reference
    policy_reference: Reference | None = None
    document: Attachment


class Ping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: Annotated[str, StringConstraints(max_length=200)] | None = None


DATA_MODELS: dict[str, type[BaseModel]] = {DOCUMENT_SUBMITTED: DocumentSubmitted, PING: Ping}


class ContentError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def decode_attachment(att: Attachment) -> bytes:
    """Strict base64 decode plus the optional integrity hash. Raises ContentError."""
    try:
        data = base64.b64decode(att.content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ContentError("invalid_base64") from exc
    if not data:
        raise ContentError("empty_file")
    if att.sha256 is not None and hashlib.sha256(data).hexdigest() != att.sha256:
        raise ContentError("content_hash_mismatch")
    return data


class EventAccepted(BaseModel):
    id: str
    partner_event_id: str
    event_type: str
    state: str
    duplicate: bool = False
    document_id: str | None = None
    received_at: datetime
    correlation_id: str | None


Kind = Literal["created_document", "new_version", "linked_existing", "acknowledged"]
