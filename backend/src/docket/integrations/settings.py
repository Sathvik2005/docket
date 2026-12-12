"""Settings owned by the inbound webhook integration (env prefix DOCKET_WEBHOOK_)."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WebhookSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="DOCKET_WEBHOOK_", extra="ignore")

    # Whole request body, read in chunks and refused as soon as it exceeds this.
    # A base64 document is ~4/3 of its decoded size; the decoded file is also
    # checked against DOCKET_MAX_UPLOAD_BYTES by the upload validator.
    max_body_bytes: int = Field(default=8 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    # Signed timestamps further than this from server time (either direction) are refused.
    timestamp_tolerance_s: int = Field(default=300, ge=30, le=3600)
    # Shortest acceptable HMAC secret; a shorter configured secret is a misconfiguration.
    min_secret_length: int = Field(default=32, ge=16)
    # Raw payloads of finished events are purged after this many days (0 disables).
    payload_retention_days: int = Field(default=30, ge=0)
    # Webhook requests accepted per partner per minute, per API process (0 disables).
    rate_limit_per_min: int = Field(default=600, ge=0)
    # Processing attempts per inbound event before it is dead-lettered.
    max_attempts: int = Field(default=5, ge=1, le=20)


@lru_cache
def get_webhook_settings() -> WebhookSettings:
    return WebhookSettings()
