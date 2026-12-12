"""Application settings, loaded from environment variables (see .env.example)."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="DOCKET_", extra="ignore")

    # local | test | staging | production. Dev tokens, the simulated partner's status and
    # fault-injection endpoints and the demo proxy exist only in local and test.
    environment: Literal["local", "test", "staging", "production"] = "local"
    # Root log level for the JSON logs on stdout.
    log_level: str = "INFO"

    # SQLAlchemy URL of the Postgres database.
    database_url: str = "postgresql+psycopg://docket:docket@localhost:5432/docket"
    # Connect timeout for Postgres; readiness fails fast when the database is down.
    database_connect_timeout_s: int = Field(default=3, ge=1, le=30)
    # Redis is only a wake-up doorbell for workers; work is never lost without it.
    redis_url: str = "redis://localhost:6379/0"
    # Socket timeout for Redis calls.
    redis_timeout_s: float = Field(default=1.0, gt=0, le=10)

    # Root directory of the local file storage adapter.
    storage_dir: Path = Path("./var/storage")

    # -- Uploads
    # Largest accepted upload, in bytes.
    max_upload_bytes: int = Field(default=20 * 1024 * 1024, ge=1024)
    # Largest accepted PDF page count.
    max_pdf_pages: int = Field(default=200, ge=1)
    # Decompression-bomb guard for images (width x height x frames).
    max_image_pixels: int = Field(default=50_000_000, ge=1)
    # Identical content within this window is flagged as a possible duplicate, never merged.
    duplicate_window_days: int = Field(default=30, ge=0)

    # -- Durable jobs and workers
    # Worker lease on a processing job; renewed between pipeline stages.
    job_lease_s: int = Field(default=60, ge=5)
    # How often idle workers poll when no Redis wake-up arrives.
    worker_poll_interval_s: float = Field(default=2.0, gt=0)
    # Seconds between scheduled maintenance runs (reconciliation, orphan sweep, payload purge).
    # 0 disables the scheduler.
    scheduler_interval_s: int = Field(default=3600, ge=0)
    # Attempts per processing or inbound job before it is dead-lettered.
    processing_max_attempts: int = Field(default=3, ge=1, le=20)
    # Exponential backoff base for job retries (full jitter).
    retry_base_s: float = Field(default=2.0, gt=0)
    # Longest wait between job retries.
    retry_cap_s: float = Field(default=300.0, gt=0)

    # -- Outbound delivery to the claims system
    # Attempts per delivery operation before it is dead-lettered.
    delivery_max_attempts: int = Field(default=8, ge=1, le=50)
    # A delivery is dead-lettered once its next try would pass this age.
    delivery_max_age_s: int = Field(default=86_400, ge=1)
    # Exponential backoff base for delivery retries (full jitter).
    delivery_retry_base_s: float = Field(default=2.0, gt=0)
    # Longest backoff between delivery retries.
    delivery_retry_cap_s: float = Field(default=600.0, gt=0)
    # Partner Retry-After values are honoured up to this cap.
    delivery_retry_after_cap_s: float = Field(default=300.0, ge=0)
    # Connect timeout to the partner; a connect failure means the request was not sent.
    delivery_connect_timeout_s: float = Field(default=3.0, gt=0)
    # Read timeout; a timeout after sending is an unknown outcome, retried with the same key.
    delivery_read_timeout_s: float = Field(default=10.0, gt=0)
    # Worker lease on a delivery operation while its request is in flight.
    delivery_lease_s: int = Field(default=60, ge=5)

    # -- Alert thresholds shown by GET /operations/metrics (alerts[].firing).
    # Alert when current dead-lettered deliveries exceed this.
    alert_dead_letters_max: int = Field(default=0, ge=0)
    # Alert when the oldest due job or delivery waits longer than this.
    alert_oldest_job_age_s: float = Field(default=300, ge=0)
    # Alert when rejected or dead-lettered inbound events in the window exceed this.
    alert_failed_webhooks_max: int = Field(default=10, ge=0)
    # Alert when a partner's availability in the window falls below this.
    alert_partner_availability_min: float = Field(default=0.95, ge=0, le=1)
    # Alert when the processing completion rate in the window falls below this.
    alert_processing_completion_min: float = Field(default=0.9, ge=0, le=1)
    # Alert when open or claimed review tasks exceed this.
    alert_review_backlog_max: int = Field(default=50, ge=0)
    # Closed cases older than this are listed for retention review (report only, no deletion).
    retention_closed_case_days: int = Field(default=2555, ge=1)
    # Text/OCR engine: fixture (deterministic, offline), tesseract, or auto (tesseract if found).
    ocr_engine: Literal["fixture", "tesseract", "auto"] = "fixture"
    # Path to the tesseract executable; blank = look on PATH and the default install location.
    tesseract_cmd: str | None = None
    ocr_timeout_s: float = Field(default=60, gt=0, le=600)
    # Versioned provider pricing for usage estimates (default: the packaged local file).
    pricing_file: str | None = None

    # -- Reconciliation thresholds
    # A due delivery or queued job older than this is reported as stuck.
    reconciliation_stuck_after_s: int = Field(default=900, ge=1)
    # An outbox message unpublished for longer than this is reported.
    reconciliation_outbox_grace_s: int = Field(default=60, ge=0)

    # local issues dev tokens (local/test only); disabled refuses every token.
    auth_mode: Literal["local", "oidc", "disabled"] = "local"
    # OIDC (auth_mode=oidc): bearer JWTs from your identity provider are verified against its
    # JWKS. Users must already exist in Docket; roles come from Docket, not from the token.
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    oidc_email_claim: str = "email"
    # Claim holding the tenant slug; or pin every token to one tenant with oidc_default_tenant.
    oidc_tenant_claim: str = "tenant"
    oidc_default_tenant: str | None = None
    # Signs local development tokens. Must be supplied via the environment; no default.
    auth_secret: SecretStr = Field(min_length=32)
    # Lifetime of local development tokens.
    auth_token_ttl_s: int = Field(default=3600, ge=60, le=86400)

    # Comma-separated or a JSON list, so it survives shells that strip quotes from .env files.
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip()
            return (
                json.loads(v)
                if v.startswith("[")
                else [o.strip() for o in v.split(",") if o.strip()]
            )
        return v

    @model_validator(mode="after")
    def _require_oidc_settings(self) -> "Settings":
        if self.auth_mode == "oidc" and not (
            self.oidc_issuer and self.oidc_audience and self.oidc_jwks_url
        ):
            raise ValueError(
                "auth_mode=oidc needs DOCKET_OIDC_ISSUER, DOCKET_OIDC_AUDIENCE and "
                "DOCKET_OIDC_JWKS_URL"
            )
        return self

    @field_validator("auth_secret")
    @classmethod
    def _reject_placeholder(cls, v: SecretStr) -> SecretStr:
        if v.get_secret_value().startswith("change-me"):
            raise ValueError("DOCKET_AUTH_SECRET still has the placeholder value")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
