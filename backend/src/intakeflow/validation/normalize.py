"""Deterministic normalization of raw extracted strings into typed values.

Each function returns (normalized_json_value, error_code_or_None). Values are
JSON-serializable so they can be stored as-is: dates as ISO strings, money as
a string with exactly two decimals.
"""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from intakeflow.schemas.spec import FieldSpec, FieldType

DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%Y/%m/%d",
)
# Ambiguous day/month order (e.g. 03/04/2026) is not guessed: both readings are valid dates
# with different meanings, so the value is flagged instead of silently picking one.
_SLASHED = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$")
_MONEY = re.compile(
    r"^(?P<cur>[A-Z]{3}|[$€£])?\s*(?P<num>-?[\d,]+(?:\.\d{1,2})?)\s*(?P<cur2>[A-Z]{3})?$"
)
SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP"}

Result = tuple[Any, str | None]


def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def parse_date(raw: str) -> Result:
    s = _collapse(raw)
    m = _SLASHED.match(s)
    if m and int(m.group(1)) <= 12 and int(m.group(2)) <= 12 and m.group(1) != m.group(2):
        return None, "ambiguous_date"
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat(), None
        except ValueError:
            continue
    return None, "invalid_date"


def parse_money(raw: str) -> tuple[Any, str | None, str | None]:
    """Returns (amount_str, currency_hint, error)."""
    s = _collapse(raw).replace(" ", "")
    m = _MONEY.match(s)
    if not m:
        return None, None, "invalid_money"
    num = m.group("num")
    if "," in num and not re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d{1,2})?", num):
        return None, None, "invalid_money"
    try:
        amount = Decimal(num.replace(",", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None, None, "invalid_money"
    cur = m.group("cur") or m.group("cur2")
    return str(amount), SYMBOLS.get(cur or "", cur), None


def normalize(spec: FieldSpec, raw: str) -> Result:
    s = _collapse(raw)
    if not s:
        return None, "empty"
    match spec.type:
        case FieldType.STRING:
            return s, None
        case FieldType.NAME:
            return s, None
        case FieldType.REFERENCE:
            return s.upper().replace(" ", ""), None
        case FieldType.DATE:
            return parse_date(s)
        case FieldType.MONEY:
            amount, _, err = parse_money(s)
            return amount, err
        case FieldType.CURRENCY:
            code = SYMBOLS.get(s, s.upper())
            return (code, None) if re.fullmatch(r"[A-Z]{3}", code) else (None, "invalid_currency")
        case FieldType.INTEGER:
            try:
                return int(s.replace(",", "")), None
            except ValueError:
                return None, "invalid_integer"
        case FieldType.ENUM:
            for allowed in spec.allowed_values or []:
                if allowed.lower() == s.lower():
                    return allowed, None
            return None, "not_allowed"
    return None, "unsupported_type"  # pragma: no cover


def typed(spec: FieldSpec, value: Any) -> Any:
    """Convert a stored normalized JSON value back into a comparable Python value."""
    if value is None:
        return None
    if spec.type == FieldType.DATE:
        return date.fromisoformat(value)
    if spec.type == FieldType.MONEY:
        return Decimal(value)
    return value
