import json
import logging

from intakeflow.core.correlation import _current
from intakeflow.core.logging import MAX_FIELD_CHARS, JsonFormatter, redact


def _format(msg: str, **extra: object) -> dict[str, object]:
    record = logging.makeLogRecord({"name": "t", "levelname": "INFO", "msg": msg, **extra})
    return dict(json.loads(JsonFormatter().format(record)))


def test_sensitive_keys_are_redacted_recursively() -> None:
    out = redact(
        {
            "authorization": "Bearer abc",
            "nested": {"api_key": "k", "ok": 1},
            "Source_Text": "John Doe SSN",
        }
    )
    assert out == {
        "authorization": "[REDACTED]",
        "nested": {"api_key": "[REDACTED]", "ok": 1},
        "Source_Text": "[REDACTED]",
    }


def test_bearer_tokens_in_messages_are_redacted() -> None:
    line = _format("calling partner with Bearer eyJhbGciOi.secret.sig")
    assert "eyJhbGciOi" not in json.dumps(line)


def test_extras_and_correlation_id_are_included() -> None:
    token = _current.set("corr-12345678")
    try:
        line = _format("x", document_id="doc-1", password="hunter2")
    finally:
        _current.reset(token)
    assert line["correlation_id"] == "corr-12345678"
    assert line["document_id"] == "doc-1"
    assert line["password"] == "[REDACTED]"


def test_long_values_are_bounded() -> None:
    line = _format("y" * (MAX_FIELD_CHARS * 3))
    assert len(str(line["msg"])) < MAX_FIELD_CHARS + 50
