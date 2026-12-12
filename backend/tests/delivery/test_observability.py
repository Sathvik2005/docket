"""Prompt 12: end-to-end correlation, workflow metrics, usage and cost labelling, alerts,
offline evaluation results and redaction."""

import io
import json
import logging
import math
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from intakeflow import synthetic
from intakeflow.core.config import get_settings
from intakeflow.core.db import get_sessionmaker
from intakeflow.core.logging import REDACTED, JsonFormatter, redact
from intakeflow.delivery.models import DeliveryOperation
from intakeflow.documents.models import DocumentVersion, ProcessingAttempt
from intakeflow.integrations.models import InboundEvent
from intakeflow.usage import pricing
from intakeflow.usage.models import ProviderUsageRecord
from intakeflow.worker import drain

from ..helpers import GLOBEX, INTAKE, INTEGRATIONS, REVIEWER, login
from ..integrations.conftest import SECRET, SECRET_ENV, event, send
from ..partner_sim.conftest import status
from .test_delivery import _granted, approve_claim, deliver, op_for

pytestmark = pytest.mark.usefixtures("delivery_env")
CLAIMANT = "Avery Quinn"


def _ref() -> str:
    return f"CLM-2026-{uuid.uuid4().int % 1_000_000:06d}"


def metrics(client: TestClient, window: str = "1h") -> dict[str, Any]:
    r = client.get(
        "/api/v1/operations/metrics", params={"window": window}, headers=login(client, INTEGRATIONS)
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


def approve(client: TestClient, doc_id: str) -> None:
    h = login(client, REVIEWER)
    task = next(
        t
        for t in client.get("/api/v1/reviews", params={"limit": 200}, headers=h).json()["items"]
        if t["document_id"] == doc_id
    )
    claimed = client.post(
        f"/api/v1/reviews/{task['id']}/claim", json={"expected_version": task["version"]}, headers=h
    ).json()
    r = client.post(
        f"/api/v1/reviews/{task['id']}/decision",
        json={"decision": "approve", "expected_version": claimed["task"]["version"]},
        headers=h,
    )
    assert r.status_code == 200, r.text


@pytest.fixture
def webhook_secret(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from intakeflow.integrations.settings import get_webhook_settings

    monkeypatch.setenv(SECRET_ENV, SECRET)
    get_webhook_settings.cache_clear()
    yield
    get_webhook_settings.cache_clear()


# --- correlation ----------------------------------------------------------------------


def test_trace_follows_one_claim_from_webhook_to_partner_receipt(
    client: TestClient, webhook_secret: None, sim_client: TestClient
) -> None:
    ref = _ref()
    pdf = synthetic.text_pdf(synthetic.claim_form_pages(claim_reference=ref))
    body = event(claim_reference=ref, content=pdf)
    r = send(client, body)
    assert r.status_code == 202, r.text
    webhook_cid = r.headers["X-Correlation-ID"]
    assert drain("inbound") == 1
    with get_sessionmaker()() as s:
        ev = s.scalar(select(InboundEvent).where(InboundEvent.partner_event_id == body["event_id"]))
        assert ev is not None and ev.document_id is not None
        doc_id = str(ev.document_id)
    drain("processing")
    approve(client, doc_id)
    op = deliver(doc_id)
    assert op.state == "delivered"

    t = client.get(f"/api/v1/documents/{doc_id}/trace", headers=login(client, INTEGRATIONS))
    assert t.status_code == 200, t.text
    trace = t.json()
    stages = [st["stage"] for st in trace["steps"]]
    expected = [
        "inbound_webhook",
        "document",
        "document_version",
        "processing_job",
        "processing_attempt",
        "review_task",
        "approval",
        "outbox_event",
        "delivery_operation",
        "delivery_attempt",
        "downstream_receipt",
    ]
    assert [s for s in stages if s in expected] == expected
    assert trace["gaps"] == []
    by = {st["stage"]: st for st in trace["steps"]}
    # the webhook request's correlation ID is carried into the event and its job
    assert by["inbound_webhook"]["correlation_id"] == webhook_cid
    assert by["inbound_webhook"]["links"]["job_id"]
    # the approval request's ID is carried through outbox, operation, attempt and receipt
    approval_cid = by["approval"]["correlation_id"]
    assert approval_cid
    for stage in ("outbox_event", "delivery_operation", "delivery_attempt", "downstream_receipt"):
        assert by[stage]["correlation_id"] == approval_cid, stage
    attempt = by["processing_attempt"]["links"]
    assert attempt["classification_run_id"] and attempt["extraction_result_ids"]
    assert len(attempt["usage_record_ids"]) == 3
    assert by["document_version"]["links"]["inbound_event_id"] == by["inbound_webhook"]["entity_id"]
    assert by["downstream_receipt"]["entity_id"] == op.receipt_reference
    # the partner stored the same correlation ID with the claim
    st = status(sim_client, idempotency_key=op.idempotency_key)
    assert st["receipts"][0]["correlation_id"] == approval_cid
    assert set(trace["correlation_ids"]) >= {webhook_cid, approval_cid}
    # no values in the trace: the claim reference never appears
    assert ref not in t.text

    with _granted(GLOBEX, "globex-claims", "integration_operator"):
        other = login(client, GLOBEX, "globex-claims")
        assert client.get(f"/api/v1/documents/{doc_id}/trace", headers=other).status_code == 404


def test_trace_reports_a_missing_link(client: TestClient) -> None:
    from sqlalchemy import delete

    from intakeflow.delivery.models import OutboxMessage

    doc_id = approve_claim(client)
    with get_sessionmaker().begin() as s:
        s.execute(delete(OutboxMessage).where(OutboxMessage.aggregate_id == uuid.UUID(doc_id)))
    trace = client.get(f"/api/v1/documents/{doc_id}/trace", headers=login(client, INTAKE)).json()
    assert trace["gaps"] == ["approved but no outbox event"]


# --- usage and cost -------------------------------------------------------------------


def _usage(doc_id: str) -> list[ProviderUsageRecord]:
    with get_sessionmaker()() as s:
        v = s.scalar(
            select(DocumentVersion).where(DocumentVersion.document_id == uuid.UUID(doc_id))
        )
        assert v is not None
        return list(
            s.scalars(
                select(ProviderUsageRecord)
                .where(ProviderUsageRecord.document_version_id == v.id)
                .order_by(ProviderUsageRecord.stage)
            )
        )


def _upload(
    client: TestClient, data: bytes, name: str = "c.pdf", mime: str = "application/pdf"
) -> Any:
    return client.post(
        "/api/v1/documents", files={"file": (name, data, mime)}, headers=login(client, INTAKE)
    )


def test_local_providers_record_synthetic_usage_with_no_charge(client: TestClient) -> None:
    pages = synthetic.claim_form_pages(claim_reference=_ref())
    doc_id = _upload(client, synthetic.text_pdf(pages)).json()["id"]
    drain("processing")
    rows = {r.stage: r for r in _usage(doc_id)}
    assert set(rows) == {"text", "classification", "extraction"}
    for r in rows.values():
        assert r.usage_kind == "synthetic"
        assert r.cost_basis == "local_no_charge" and r.estimated_cost == Decimal(0)
        assert r.pricing_version == "local-2026-10-26" and r.currency == "USD"
    chars = sum(len(line) for page in pages for line in page) + sum(len(p) - 1 for p in pages)
    text = rows["text"]
    assert text.provider == "pdf_text_layer" and text.units["pages"] == 2
    assert abs(text.units["characters"] - chars) <= 4  # line joins, not a value check
    assert text.estimated_input_tokens == math.ceil(text.units["characters"] / 4)
    assert rows["classification"].units["model_calls"] == 0  # escalation tiers disabled
    assert rows["extraction"].provider == "label_extractor"

    usage = metrics(client)["usage"]
    assert "never a provider invoice" in usage["definition"]
    synthetic_rows = {u["provider"]: u for u in usage["by_kind"]["synthetic"]}
    assert synthetic_rows["pdf_text_layer"]["estimated_cost"] == "0.000000"
    assert {"actual", "estimated", "synthetic"} <= set(usage["by_kind"])


class _HostedOcr:
    """A stand-in hosted provider: reads the text layer and reports usage like an API would."""

    def __init__(self, name: str, report: bool) -> None:
        from intakeflow.providers.text import PdfTextLayer

        self._inner = PdfTextLayer()
        self.name, self.version, self._report = name, f"{name}-2026-10", report

    def read(self, data: bytes) -> Any:
        from intakeflow.providers.text import TextResult

        res = self._inner.read(data)
        usage: dict[str, Any] = {"pages": len(res.pages)}
        if self._report:
            usage["reported"] = {"pages": len(res.pages), "input_tokens": 1000}
        return TextResult(res.pages, self.name, self.version, usage)


def test_provider_reported_usage_is_actual_and_priced_from_the_versioned_file(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from intakeflow.processing import pipeline

    table = json.loads(pricing.DEFAULT_FILE.read_text())
    table["version"] = "test-hosted-1"
    table["providers"]["hosted_ocr"] = {
        "billing": "metered",
        "unit_prices": {"pages": "0.0015", "input_tokens": "0.000002"},
    }
    file = tmp_path / "pricing.json"
    file.write_text(json.dumps(table))
    monkeypatch.setenv("INTAKEFLOW_PRICING_FILE", str(file))
    get_settings.cache_clear()

    monkeypatch.setattr(pipeline, "provider_for", lambda mime: _HostedOcr("hosted_ocr", True))
    doc_id = _upload(
        client, synthetic.text_pdf(synthetic.claim_form_pages(claim_reference=_ref()))
    ).json()["id"]
    drain("processing")
    text = {r.stage: r for r in _usage(doc_id)}["text"]
    assert (text.usage_kind, text.cost_basis, text.pricing_version) == (
        "actual",
        "priced",
        "test-hosted-1",
    )
    assert text.units == {"pages": 2, "input_tokens": 1000}
    assert text.estimated_input_tokens is None  # provider reported its own tokens
    assert text.estimated_cost == Decimal("0.005000")  # 2 x 0.0015 + 1000 x 0.000002

    # a hosted provider that reports nothing and has no price: estimated units, no cost guess
    monkeypatch.setattr(pipeline, "provider_for", lambda mime: _HostedOcr("unpriced_ocr", False))
    doc2 = _upload(
        client, synthetic.text_pdf(synthetic.claim_form_pages(claim_reference=_ref()))
    ).json()["id"]
    drain("processing")
    text2 = {r.stage: r for r in _usage(doc2)}["text"]
    assert (text2.usage_kind, text2.cost_basis, text2.estimated_cost) == (
        "estimated",
        "no_pricing",
        None,
    )
    by_kind = metrics(client)["usage"]["by_kind"]
    assert any(u["provider"] == "hosted_ocr" for u in by_kind["actual"])
    assert any(u["provider"] == "unpriced_ocr" for u in by_kind["estimated"])
    assert all(u["provider"] != "hosted_ocr" for u in by_kind["synthetic"])


def test_usage_is_recorded_for_failed_attempts_too(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hosted provider bills a call even when a later stage fails the attempt."""
    from intakeflow.processing import pipeline

    def broken_extract(ctx: Any) -> None:
        raise pipeline.PermanentError("invalid_model_output", "simulated")

    monkeypatch.setattr(
        pipeline,
        "STAGES",
        [(n, broken_extract if n == "extract" else f) for n, f in pipeline.STAGES],
    )
    doc_id = _upload(
        client, synthetic.text_pdf(synthetic.claim_form_pages(claim_reference=_ref()))
    ).json()["id"]
    drain("processing")
    with get_sessionmaker()() as s:
        (attempt,) = s.scalars(
            select(ProcessingAttempt)
            .join(DocumentVersion, DocumentVersion.id == ProcessingAttempt.document_version_id)
            .where(DocumentVersion.document_id == uuid.UUID(doc_id))
        )
    assert (attempt.status, attempt.error_code) == ("failed", "invalid_model_output")
    rows = _usage(doc_id)
    assert {r.stage for r in rows} == {"text", "classification"}
    assert {r.attempt_id for r in rows} == {attempt.id}


@pytest.mark.parametrize(
    "raw,error",
    [
        ({"currency": "USD", "providers": {}}, "invalid pricing file"),
        ({"version": "x", "currency": "USD", "providers": {"p": {"billing": "free"}}}, "billing"),
        (
            {"version": "x", "currency": "USD", "providers": {"p": {"billing": "metered"}}},
            "unit_prices",
        ),
        (
            {
                "version": "x",
                "currency": "USD",
                "providers": {"p": {"billing": "metered", "unit_prices": {"pages": -1}}},
            },
            "negative",
        ),
    ],
)
def test_invalid_pricing_files_are_rejected(raw: dict[str, Any], error: str) -> None:
    with pytest.raises(pricing.PricingError, match=error):
        pricing.parse(raw)


# --- workflow metrics and alerts ------------------------------------------------------


def test_workflow_metrics_have_definitions_and_move_with_real_events(client: TestClient) -> None:
    before = metrics(client)["workflow"]
    assert _upload(client, b"not a pdf at all", "x.pdf").status_code in (415, 422)
    doc_id = approve_claim(client)
    assert deliver(doc_id).state == "delivered"
    after = metrics(client)["workflow"]
    for name, m in after.items():
        assert m["definition"], name
    up_b, up_a = before["upload_acceptance_rate"], after["upload_acceptance_rate"]
    assert up_a["denominator"] == up_b["denominator"] + 2
    assert up_a["numerator"] == up_b["numerator"] + 1
    assert (
        after["processing_completion_rate"]["numerator"]
        > before["processing_completion_rate"]["numerator"]
    )
    assert after["human_review_rate"]["numerator"] > before["human_review_rate"]["numerator"]
    assert after["review_turnaround_s"]["samples"] > before["review_turnaround_s"]["samples"]
    assert after["queue_wait_ms"]["samples"] > before["queue_wait_ms"]["samples"]
    assert (
        after["delivery_success_rate"]["numerator"]
        == before["delivery_success_rate"]["numerator"] + 1
    )
    assert after["partner_response_latency_ms"]["p50"] is not None
    assert after["open_review_tasks"]["value"] >= 0


def test_upload_rejection_is_audited_without_the_file_name(client: TestClient) -> None:
    name = f"secret-{uuid.uuid4().hex}.pdf"
    r = _upload(client, b"", name)
    assert r.status_code in (400, 422)
    entries = client.get(
        "/api/v1/audit-events",
        params={"action": "document.upload_rejected", "limit": 5},
        headers=login(client, "admin@acme.example"),
    )
    assert entries.status_code == 200
    latest = entries.json()["items"][0]
    assert latest["outcome"] == "failed" and latest["reason_code"]
    assert name not in entries.text


def test_alerts_use_configurable_thresholds(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INTAKEFLOW_ALERT_REVIEW_BACKLOG_MAX", "100000")
    get_settings.cache_clear()
    alerts = {a["name"]: a for a in metrics(client)["alerts"]}
    assert set(alerts) == {
        "dead_letters",
        "oldest_due_job_age_s",
        "failed_webhooks",
        "partner_availability",
        "processing_completion_rate",
        "review_backlog",
    }
    assert (
        alerts["review_backlog"]["threshold"] == 100000 and not alerts["review_backlog"]["firing"]
    )
    for a in alerts.values():
        assert a["definition"] and "threshold" in a
    # one more document waiting for review
    _upload(client, synthetic.text_pdf(synthetic.claim_form_pages(claim_reference=_ref())))
    drain("processing")
    monkeypatch.setenv("INTAKEFLOW_ALERT_REVIEW_BACKLOG_MAX", "0")
    get_settings.cache_clear()
    alerts = {a["name"]: a for a in metrics(client)["alerts"]}
    assert alerts["review_backlog"]["firing"] and alerts["review_backlog"]["value"] >= 1


# --- offline evaluation -----------------------------------------------------------------


def test_evaluation_results_are_stored_and_shown_with_their_disclaimer(client: TestClient) -> None:
    from intakeflow.evaluation.__main__ import main

    assert main(["run", "--suite", "all"]) == 0
    ev = metrics(client)["evaluation"]
    assert "Not production accuracy" in ev["definition"]
    fields = ev["fields"]
    assert fields["dataset"] == "claim-form-fields" and fields["dataset_version"] == "v1"
    assert fields["metrics"]["size"] == {"cases": 40, "fields": 320}
    for k in ("field_exact_match", "field_normalized_match", "required_field_completion"):
        m = fields["metrics"][k]
        assert m["denominator"] > 0 and 0 <= m["value"] <= 1
    assert fields["metrics"]["validation_recall"]["denominator"] > 0
    assert "do not establish production accuracy" in fields["disclaimer"]
    cls = ev["classification"]
    assert cls["metrics"]["size"]["scenarios"] >= 12
    assert "1_page_identity_accuracy" in cls["metrics"]
    assert "production accuracy" in cls["disclaimer"]


def test_field_evaluation_is_deterministic() -> None:
    from datetime import date

    from intakeflow.evaluation import fields

    a = fields.evaluate(date(2026, 10, 26))
    b = fields.evaluate(date(2026, 10, 26))
    assert a["metrics"] == b["metrics"] and a["per_case"] == b["per_case"]
    invalid = [c for c in fields.cases(date(2026, 10, 26)) if c.invalid]
    assert invalid, "the dataset must contain deliberately invalid fields"


# --- redaction --------------------------------------------------------------------------


def test_redact_masks_sensitive_keys_bearer_tokens_and_bounds_sizes() -> None:
    out = redact(
        {
            "Authorization": "Bearer abc.def",
            "headers": {"x-api-key": "k", "Cookie": "c"},
            "note": "sent with bearer sk-123 to partner",
            "claimant_name": CLAIMANT,
            "fields": [{"raw_value": "1,274.40", "normalized_value": "1274.40", "name": "amount"}],
            "approved_record": {"instances": []},
            "source_text": "Claimant Name: Avery Quinn",
            "big": "x" * 5000,
            "many": list(range(100)),
        }
    )
    assert out["Authorization"] == REDACTED
    assert out["headers"] == {"x-api-key": REDACTED, "Cookie": REDACTED}
    assert "sk-123" not in out["note"] and REDACTED in out["note"]
    assert out["claimant_name"] == REDACTED and out["source_text"] == REDACTED
    assert out["fields"][0]["raw_value"] == REDACTED and out["fields"][0]["name"] == "amount"
    assert out["approved_record"] == REDACTED
    assert len(out["big"]) < 2100 and out["big"].endswith("[TRUNCATED]")
    assert len(out["many"]) == 50


def test_full_workflow_logs_carry_no_secrets_or_claim_values(
    client: TestClient, sim_client: TestClient
) -> None:
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    old_level = root.level
    root.setLevel(logging.DEBUG)
    try:
        ref = _ref()
        doc_id = approve_claim(client, claim_reference=ref, claimant_name=CLAIMANT)
        op = deliver(doc_id)
        r = client.post("/api/v1/operations/reconciliation", headers=login(client, INTEGRATIONS))
        assert r.status_code == 202
        drain("reconciliation")
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
    out = buf.getvalue()
    assert out, "expected log lines"
    for line in out.splitlines():
        json.loads(line)  # every line is structured JSON
    token = __import__("os").environ["INTAKEFLOW_PARTNER_SIM_API_TOKEN"]
    for secret in (CLAIMANT, ref, token, "1,274.40", "POL-NW-123456"):
        assert secret not in out, secret
    assert op.idempotency_key in out or op.correlation_id in out  # IDs are what logs carry


def test_delivery_detail_masks_personal_fields_and_shows_history(client: TestClient) -> None:
    doc_id = approve_claim(client, claimant_name=CLAIMANT)
    op = deliver(doc_id)
    with get_sessionmaker()() as s:
        sent = s.get(DeliveryOperation, op.id)
        assert sent is not None and sent.payload["claimant_name"] == CLAIMANT  # partner got it
    r = client.get(f"/api/v1/deliveries/{op.id}", headers=login(client, INTEGRATIONS))
    assert r.status_code == 200
    d = r.json()
    assert CLAIMANT not in r.text
    assert d["payload"]["claimant_name"] == REDACTED and d["redacted_fields"] == ["claimant_name"]
    assert "Authorization" not in r.text and "Bearer" not in r.text
    transitions = [
        (h["from_state"], h["to_state"]) for h in d["history"] if h["kind"] == "transition"
    ]
    assert transitions == [(None, "ready"), ("ready", "in_flight"), ("in_flight", "delivered")]
    assert op_for(doc_id).correlation_id == d["operation"]["correlation_id"]


def test_validation_errors_do_not_echo_submitted_values(client: TestClient) -> None:
    secret = f"sk-live-{uuid.uuid4().hex}"
    r = client.post(
        "/api/v1/deliveries/00000000-0000-0000-0000-000000000000/replay",
        json={"reason": secret * 20},
        headers=login(client, INTEGRATIONS),
    )
    assert r.status_code == 422
    assert secret not in r.text and r.json()["code"] == "validation_failed"
