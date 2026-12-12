"""Turn a processing attempt's `provider_usage` into priced usage records."""

import math
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from intakeflow.core.config import get_settings
from intakeflow.documents.models import ProcessingAttempt
from intakeflow.usage import pricing
from intakeflow.usage.models import ProviderUsageRecord

# stage key in PipelineContext.usage -> (provider key, version key, billable unit keys)
_STAGES: dict[str, tuple[str, str]] = {
    "text": ("provider", "version"),
    "classification": ("provider", "engine_version"),
    "extraction": ("provider", "extractor"),
}
_UNIT_KEYS = ("pages", "characters", "instances", "model_calls", "input_tokens", "output_tokens")
CHARS_PER_TOKEN = 4  # documented heuristic; results are labelled estimates


def _units(stage: dict[str, Any]) -> dict[str, int]:
    return {k: int(stage[k]) for k in _UNIT_KEYS if isinstance(stage.get(k), int | float)}


def _cost(units: dict[str, int], price: pricing.ProviderPrice) -> Decimal:
    total = sum(
        (Decimal(units.get(unit, 0)) * p for unit, p in price.unit_prices.items()), Decimal(0)
    )
    return total.quantize(Decimal("0.000001"))


def record_attempt(s: Session, attempt: ProcessingAttempt, usage: dict[str, Any]) -> int:
    table = pricing.load(get_settings().pricing_file)
    n = 0
    for stage_key, (provider_key, version_key) in _STAGES.items():
        stage = usage.get(stage_key)
        if not isinstance(stage, dict) or not stage.get(provider_key):
            continue
        provider = str(stage[provider_key])
        price = table.for_provider(provider)
        reported = stage.get("reported")
        if isinstance(reported, dict):
            kind, units = "actual", _units(reported)
        elif price is not None and price.billing == "local":
            kind, units = "synthetic", _units(stage)
        else:
            kind, units = "estimated", _units(stage)
        chars = units.get("characters")
        est_tokens = math.ceil(chars / CHARS_PER_TOKEN) if chars and kind != "actual" else None
        priced_units = dict(units)
        if est_tokens is not None and "input_tokens" not in priced_units:
            priced_units["input_tokens"] = est_tokens
        if price is None:
            cost, basis = None, "no_pricing"
        elif price.billing == "local":
            cost, basis = Decimal(0), "local_no_charge"
        else:
            cost, basis = _cost(priced_units, price), "priced"
        s.add(
            ProviderUsageRecord(
                tenant_id=attempt.tenant_id,
                attempt_id=attempt.id,
                document_version_id=attempt.document_version_id,
                stage=stage_key,
                provider=provider[:64],
                provider_version=str(stage.get(version_key, "?"))[:64],
                usage_kind=kind,
                units=units,
                estimated_input_tokens=est_tokens,
                estimated_cost=cost,
                currency=table.currency,
                cost_basis=basis,
                pricing_version=table.version,
                correlation_id=attempt.correlation_id,
            )
        )
        n += 1
    return n
