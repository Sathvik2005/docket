"""JSON logging with correlation IDs, key-based redaction and bounded line size."""

import json
import logging
import re
import sys
from typing import Any

from intakeflow.core.clock import utcnow
from intakeflow.core.correlation import get_correlation_id

MAX_FIELD_CHARS = 2000
REDACTED = "[REDACTED]"
_SENSITIVE_KEY = re.compile(
    r"(authorization|password|passwd|secret|token|api[_-]?key|signature|cookie|"
    r"source_text|raw_payload|ssn|date_of_birth|claimant|approved_record|raw_value|"
    r"normalized_value)",
    re.IGNORECASE,
)
_BEARER = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")
_STD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


def redact(value: Any, depth: int = 0) -> Any:
    if depth > 5:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            k: REDACTED if _SENSITIVE_KEY.search(str(k)) else redact(v, depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(v, depth + 1) for v in value[:50]]
    if isinstance(value, str):
        value = _BEARER.sub("Bearer " + REDACTED, value)
        if len(value) > MAX_FIELD_CHARS:
            return value[:MAX_FIELD_CHARS] + "...[TRUNCATED]"
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": utcnow().isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "correlation_id": get_correlation_id(),
        }
        extras = {k: v for k, v in vars(record).items() if k not in _STD_ATTRS}
        payload.update(extras)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(redact(payload), default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
