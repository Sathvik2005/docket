"""Versioned pricing configuration for provider usage estimates.

The file names its own `version`; every usage record stores the version it was
priced with, so changing prices never reinterprets earlier estimates.
Providers are `local` (no charge) or `metered` with `unit_prices` per unit
(for example `pages`, `input_tokens`, `output_tokens`). A provider missing from
the file gets no cost estimate rather than a guessed one.
"""

import json
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT_FILE = Path(__file__).parent / "pricing" / "local-2026-10-26.json"


@dataclass(frozen=True)
class ProviderPrice:
    billing: str  # local | metered
    unit_prices: dict[str, Decimal]


@dataclass(frozen=True)
class Pricing:
    version: str
    currency: str
    providers: dict[str, ProviderPrice]

    def for_provider(self, name: str) -> ProviderPrice | None:
        return self.providers.get(name)


class PricingError(ValueError):
    pass


def parse(raw: dict[str, Any]) -> Pricing:
    try:
        version = str(raw["version"])
        currency = str(raw["currency"])
        providers: dict[str, ProviderPrice] = {}
        for name, p in raw["providers"].items():
            billing = p["billing"]
            if billing not in ("local", "metered"):
                raise PricingError(f"{name}: billing must be local or metered")
            prices = {k: Decimal(str(v)) for k, v in p.get("unit_prices", {}).items()}
            if billing == "metered" and not prices:
                raise PricingError(f"{name}: metered provider needs unit_prices")
            if any(v < 0 for v in prices.values()):
                raise PricingError(f"{name}: negative price")
            providers[name] = ProviderPrice(billing, prices)
    except (KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        raise PricingError(f"invalid pricing file: {type(exc).__name__}") from exc
    if not version or len(version) > 64:
        raise PricingError("version must be 1-64 characters")
    return Pricing(version, currency, providers)


@lru_cache(maxsize=4)
def load(path: str | None = None) -> Pricing:
    file = Path(path) if path else DEFAULT_FILE
    return parse(json.loads(file.read_text()))
