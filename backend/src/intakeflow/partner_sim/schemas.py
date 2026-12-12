"""Request/response contracts of the simulated claims-management API."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from intakeflow.core.clock import utcnow

IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9._:-]{8,128}$"
CLAIM_NUMBER_PATTERN = r"^SIM-[0-9A-F]{16}$"

Reference = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{3,39}$")]


class ClaimSubmission(BaseModel):
    """The record IntakeFlow delivers. Unknown fields are rejected so contract drift between
    the delivery payload and the partner shows up as a 422, not as silently dropped data."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    external_document_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:-]{1,128}$")]
    claim_reference: Reference
    policy_reference: Reference
    incident_date: date
    claim_amount: Annotated[Decimal, Field(gt=0, le=Decimal("10000000"), decimal_places=2)]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    claimant_name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    source_document_type: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{0,63}$")]

    @field_validator("incident_date")
    @classmethod
    def _not_in_future(cls, v: date) -> date:
        if v > utcnow().date():
            raise ValueError("incident_date is in the future (UTC)")
        return v


class ScenarioMode(StrEnum):
    SUCCESS = "success"
    RATE_LIMITED = "rate_limited"  # 429 + Retry-After, nothing persisted
    SERVER_ERROR = "server_error"  # 5xx, nothing persisted
    SLOW = "slow"  # delay, then normal processing
    CONNECTION_RESET = "connection_reset"  # response cut off mid-body, nothing persisted
    INVALID_RESPONSE = "invalid_response"  # persisted, then a malformed response body
    AUTH_FAILURE = "auth_failure"  # 401 even with the right credentials
    OUTAGE = "outage"  # 503 + Retry-After, nothing persisted
    COMMIT_THEN_TIMEOUT = "commit_then_timeout"  # persisted, response delayed past the timeout


# Faults answered before the partner touches its data.
PRE_COMMIT_FAULTS = frozenset(
    {
        ScenarioMode.RATE_LIMITED,
        ScenarioMode.SERVER_ERROR,
        ScenarioMode.CONNECTION_RESET,
        ScenarioMode.AUTH_FAILURE,
        ScenarioMode.OUTAGE,
    }
)


class ScenarioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: ScenarioMode
    # Apply to the next N claim submissions, then recover. Omitted = until changed.
    fail_count: int | None = Field(default=None, ge=1, le=10_000)
    # Apply for this many seconds, then recover (temporary outage). Omitted = no time limit.
    duration_s: int | None = Field(default=None, ge=1, le=86_400)
    retry_after_s: int = Field(default=2, ge=0, le=3600)
    status_code: Literal[500, 502, 503, 504] = 500
    delay_ms: int = Field(default=2000, ge=0)

    def config(self) -> dict[str, Any]:
        return {
            "retry_after_s": self.retry_after_s,
            "status_code": self.status_code,
            "delay_ms": self.delay_ms,
        }


class ScenarioView(BaseModel):
    mode: ScenarioMode
    config: dict[str, Any]
    remaining_failures: int | None
    expires_at: datetime | None
    active: bool


class ClaimReceipt(BaseModel):
    claim_number: str
    external_document_id: str
    idempotency_key: str
    received_at: datetime
    correlation_id: str | None


class StatusView(BaseModel):
    fault_injection_enabled: bool
    scenario: ScenarioView | None
    claims_total: int
    duplicate_external_document_ids: list[str]
    receipts: list[ClaimReceipt]
    requests_total: int
    requests_by_outcome: dict[str, int]
