"""Settings owned by the simulated partner. Kept out of core on purpose: the sim is
conceptually an external system and must be removable without touching the app."""

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from intakeflow.core.config import get_settings

# Fault injection is only ever possible in these environments, whatever the flag says.
FAULT_INJECTION_ENVIRONMENTS = frozenset({"local", "test"})


class PartnerSimSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="INTAKEFLOW_PARTNER_SIM_", extra="ignore"
    )

    # Bearer token the simulated partner expects from IntakeFlow. No default: when unset the
    # sim answers 503 "not configured" instead of accepting unauthenticated traffic.
    api_token: SecretStr | None = Field(default=None, min_length=16)
    # Allows PUT /_scenario; honoured only when INTAKEFLOW_ENVIRONMENT is local or test.
    fault_injection_enabled: bool = False
    # Upper bound for any injected delay, so a scenario can't tie up workers indefinitely.
    max_delay_ms: int = Field(default=30_000, ge=0, le=120_000)
    # Largest claim submission the sim accepts.
    max_body_bytes: int = Field(default=64 * 1024, ge=1024, le=1024 * 1024)

    @field_validator("api_token")
    @classmethod
    def _reject_placeholder(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and v.get_secret_value().startswith("change-me"):
            raise ValueError("INTAKEFLOW_PARTNER_SIM_API_TOKEN still has the placeholder value")
        return v


@lru_cache
def get_sim_settings() -> PartnerSimSettings:
    return PartnerSimSettings()


def fault_injection_allowed() -> bool:
    """Both conditions, checked on every request: environment is local/test AND the flag is on."""
    return (
        get_settings().environment in FAULT_INJECTION_ENVIRONMENTS
        and get_sim_settings().fault_injection_enabled
    )


def status_endpoint_allowed() -> bool:
    """`/_status` receipts are readable in local/test only (reconciliation reads them)."""
    return get_settings().environment in FAULT_INJECTION_ENVIRONMENTS
