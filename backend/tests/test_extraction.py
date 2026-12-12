import copy
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from intakeflow import synthetic
from intakeflow.core.db import get_engine, get_sessionmaker
from intakeflow.documents.models import Document, ProcessingAttempt
from intakeflow.extraction.extractor import LabelExtractor
from intakeflow.extraction.models import ExtractionResult
from intakeflow.processing import pipeline
from intakeflow.providers.text import FixtureImageOcr, Line, PageText, PdfTextLayer
from intakeflow.schemas.defaults import DEFAULT_SCHEMAS
from intakeflow.schemas.spec import SchemaSpec
from intakeflow.worker import drain

from . import fixtures
from .helpers import ADMIN, GLOBEX, INTAKE, REVIEWER, login


def _spec(doc_type: str) -> SchemaSpec:
    return SchemaSpec.model_validate(
        next(d for d in DEFAULT_SCHEMAS if d["document_type"] == doc_type)
    )


def _ref() -> str:
    return f"CLM-2026-{uuid.uuid4().int % 1_000_000:06d}"


# --- providers ------------------------------------------------------------------------


def test_pdf_text_layer_reads_lines_with_boxes_and_flags_pages_without_text() -> None:
    result = PdfTextLayer().read(synthetic.text_pdf([["Claim Reference: CLM-2026-000001"], []]))
    first, blank = result.pages
    assert first.state == "ok" and first.lines[0].text == "Claim Reference: CLM-2026-000001"
    bbox = first.lines[0].bbox
    assert bbox is not None and all(0 <= v <= 1 for v in bbox) and bbox[1] < 0.2  # top of page
    assert blank.state == "unreadable" and blank.reason == "no_text_layer"


def test_fixture_ocr_reads_each_tiff_frame_and_never_guesses() -> None:
    pages = synthetic.claim_form_pages() + synthetic.repair_invoice_pages()
    result = FixtureImageOcr().read(synthetic.scanned_tiff(pages))
    assert [len(p.lines) for p in result.pages] == [len(p) for p in pages]
    assert result.usage["confidence"] == "synthetic"
    plain = FixtureImageOcr().read(fixtures.png()).pages[0]
    assert plain.state == "unreadable" and plain.lines == []


# --- extractor ------------------------------------------------------------------------


def _page(lines: list[str], method: str = "text_layer", number: int = 1) -> PageText:
    return PageText(number, [Line(t, (0.1, 0.1, 0.5, 0.12)) for t in lines], method=method)


def test_label_extraction_with_provenance() -> None:
    pages = [_page(p, number=i) for i, p in enumerate(synthetic.claim_form_pages(), start=1)]
    ex = LabelExtractor().extract(_spec("claim_form"), pages)
    v = ex.values["incident_date"]
    assert (v.raw_value, v.page, v.confidence) == ("2026-09-14", 2, 0.97)
    assert v.source_text == "Date of Loss: 2026-09-14" and v.bbox is not None
    assert ex.values["police_report_number"].raw_value is None
    assert ex.confidence_source == "synthetic"


def test_longest_label_wins_and_short_labels_need_a_delimiter() -> None:
    page = _page(["Invoice Date: 2026-09-20", "Date of Loss 2026-01-01", "Total Due: 10.00"])
    ex = LabelExtractor().extract(_spec("repair_invoice"), [page])
    assert ex.values["invoice_date"].raw_value == "2026-09-20"
    assert ex.values["total_due"].raw_value == "10.00"


def test_conflicting_values_lower_confidence_and_are_reported() -> None:
    page = _page(["Claim Reference: CLM-2026-000001", "Claim Ref: CLM-2026-000002"])
    v = LabelExtractor().extract(_spec("claim_form"), [page]).values["claim_reference"]
    assert v.confidence == 0.55 and v.uncertainty == ("conflicting_values",)


def test_ocr_text_gets_lower_synthetic_confidence() -> None:
    page = _page(["Claim Reference: CLM-2026-000001"], method="fixture_ocr")
    v = LabelExtractor().extract(_spec("claim_form"), [page]).values["claim_reference"]
    assert v.confidence == pytest.approx(0.873)


# --- end to end through the worker ----------------------------------------------------


def _upload(
    client: TestClient, data: bytes, name: str = "pkg.pdf", mime: str = "application/pdf"
) -> str:
    r = client.post(
        "/api/v1/documents",
        files={"file": (name, data, mime)},
        headers=login(client, INTAKE),
    )
    assert r.status_code == 202, r.text
    drain("processing")
    return str(r.json()["id"])


def _results(
    client: TestClient, doc_id: str, who: str = REVIEWER, **params: str
) -> list[dict[str, Any]]:
    r = client.get(f"/api/v1/documents/{doc_id}/results", params=params, headers=login(client, who))
    assert r.status_code == 200, r.text
    return list(r.json())


def _doc(client: TestClient, doc_id: str) -> dict[str, Any]:
    return dict(client.get(f"/api/v1/documents/{doc_id}", headers=login(client, REVIEWER)).json())


def _fields(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["name"]: f for f in result["fields"]}


def test_claim_package_is_classified_extracted_validated_and_pinned(
    client: TestClient, seeded: None
) -> None:
    ref = _ref()
    pages = synthetic.claim_form_pages(claim_reference=ref) + synthetic.repair_invoice_pages(
        claim_reference=ref
    )
    doc_id = _upload(client, synthetic.text_pdf(pages))
    results = _results(client, doc_id)
    assert [(r["document_type"], r["pages"]) for r in results] == [
        ("claim_form", [1, 2]),
        ("repair_invoice", [3]),
    ]
    claim, invoice = results
    assert claim["schema_version_id"] and claim["schema_version_number"] == 1
    assert claim["confidence_source"] == "synthetic"
    assert "pipeline-0.5.0" in claim["processing_version"]
    f = _fields(claim)
    assert f["claim_reference"]["raw_value"] == ref and f["claim_reference"]["page"] == 1
    assert f["claim_amount"]["normalized_value"] == "1274.40"
    assert all(x["validation_status"] in ("valid", "not_checked") for x in f.values())
    # every field valid and confident, but claim forms need a human by policy
    assert claim["review_reasons"] == ["policy_requires_approval"]
    assert not any(x["review_required"] for x in f.values())
    assert invoice["review_required"] is False
    assert _doc(client, doc_id)["review_state"] == "review_required"


def test_clean_invoice_alone_is_auto_approvable(client: TestClient, seeded: None) -> None:
    doc_id = _upload(
        client, synthetic.text_pdf(synthetic.repair_invoice_pages(claim_reference=_ref()))
    )
    (invoice,) = _results(client, doc_id)
    assert invoice["review_required"] is False
    assert _doc(client, doc_id)["review_state"] == "auto_approvable"


def test_invalid_and_contradictory_fields_are_flagged_individually(
    client: TestClient, seeded: None
) -> None:
    pages = synthetic.claim_form_pages(
        claim_reference="CLM-26-1",  # bad format
        incident_date="2026-09-20",
        date_reported="2026-09-16",  # before the incident
        loss_type="theft",  # theft without a police report number
    )
    doc_id = _upload(client, synthetic.text_pdf(pages))
    (claim,) = _results(client, doc_id)
    f = _fields(claim)
    assert f["claim_reference"]["validation_status"] == "invalid"
    assert "validation_failed" in f["claim_reference"]["review_reasons"]
    assert "cross_field_contradiction" in f["incident_date"]["review_reasons"]
    assert "cross_field_contradiction" in f["police_report_number"]["review_reasons"]
    assert f["claimant_name"]["review_required"] is False  # only what needs attention
    assert {"fields_need_review", "cross_field_contradiction"} <= set(claim["review_reasons"])


def test_high_confidence_never_bypasses_validation(client: TestClient, seeded: None) -> None:
    doc_id = _upload(
        client,
        synthetic.text_pdf(synthetic.claim_form_pages(claim_amount="-5", claim_reference=_ref())),
    )
    amount = _fields(_results(client, doc_id)[0])["claim_amount"]
    assert amount["confidence"] == 0.97 and amount["validation_status"] == "invalid"
    assert amount["review_required"] is True


def test_ambiguous_dates_are_flagged_not_guessed(client: TestClient, seeded: None) -> None:
    doc_id = _upload(
        client,
        synthetic.text_pdf(
            synthetic.claim_form_pages(
                claim_reference=_ref(), incident_date="03/04/2026", date_reported="2026-04-10"
            )
        ),
    )
    f = _fields(_results(client, doc_id)[0])["incident_date"]
    assert f["normalized_value"] is None and "ambiguous_value" in f["review_reasons"]


def test_scanned_tiff_uses_fixture_ocr(client: TestClient, seeded: None) -> None:
    pages = synthetic.repair_invoice_pages(claim_reference=_ref())
    doc_id = _upload(client, synthetic.scanned_tiff(pages), "scan.tiff", "image/tiff")
    (invoice,) = _results(client, doc_id)
    f = _fields(invoice)["invoice_number"]
    assert f["method"] == "label_match:fixture_ocr" and f["confidence"] == pytest.approx(0.873)


def test_unreadable_document_is_held_for_review(client: TestClient, seeded: None) -> None:
    doc_id = _upload(client, fixtures.png("gray"), "photo.png", "image/png")
    doc = _doc(client, doc_id)
    assert doc["review_state"] == "review_required"
    r = client.get(f"/api/v1/documents/{doc_id}/classification", headers=login(client, REVIEWER))
    assert r.status_code == 200
    assert r.json()["inventory"]["conservation"]["ok"] is True


def test_unknown_document_type_is_held(client: TestClient, seeded: None) -> None:
    lines = ["MINUTES OF THE GARDEN CLUB (synthetic)", "Attendees: twelve", "Next meeting: soon"]
    doc_id = _upload(client, synthetic.text_pdf([lines]))
    (r,) = _results(client, doc_id)
    assert r["document_type"] == "UNKNOWN" and r["schema_version_id"] is None
    assert "unknown_document_type" in r["review_reasons"] and r["fields"] == []


# --- reprocessing, pinning, failures --------------------------------------------------


def _reprocess(client: TestClient, doc_id: str) -> None:
    r = client.post(
        f"/api/v1/documents/{doc_id}/process",
        json={"reason": "test"},
        headers=login(client, INTAKE),
    )
    assert r.status_code == 202, r.text
    drain("processing")


def test_reprocess_moves_current_and_old_results_keep_their_schema_version(
    client: TestClient, seeded: None
) -> None:
    doc_id = _upload(
        client, synthetic.text_pdf(synthetic.repair_invoice_pages(claim_reference=_ref()))
    )
    (first,) = _results(client, doc_id)

    admin = login(client, ADMIN)
    sid = next(
        x["id"]
        for x in client.get("/api/v1/schemas", headers=admin).json()
        if x["document_type"] == "repair_invoice"
    )
    spec = copy.deepcopy(next(d for d in DEFAULT_SCHEMAS if d["document_type"] == "repair_invoice"))
    spec["description"] = "v2"
    n = client.post("/api/v1/schemas", json={"definition": spec}, headers=admin).json()[
        "version_number"
    ]
    assert (
        client.post(f"/api/v1/schemas/{sid}/versions/{n}/activate", headers=admin).status_code
        == 200
    )

    _reprocess(client, doc_id)
    (second,) = _results(client, doc_id)
    assert second["id"] != first["id"] and second["schema_version_number"] == n
    (old,) = _results(client, doc_id, attempt_id=first["attempt_id"])
    assert old["is_current"] is False and old["schema_version_id"] == first["schema_version_id"]


def test_failed_reprocessing_keeps_last_good_result(
    client: TestClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc_id = _upload(
        client, synthetic.text_pdf(synthetic.repair_invoice_pages(claim_reference=_ref()))
    )
    (good,) = _results(client, doc_id)

    def broken(ctx: pipeline.PipelineContext) -> None:
        raise pipeline.PermanentError("extractor_bug", "simulated")

    stages = [(n, broken if n == "extract" else f) for n, f in pipeline.STAGES]
    monkeypatch.setattr(pipeline, "STAGES", stages)
    _reprocess(client, doc_id)

    (still,) = _results(client, doc_id)
    assert still["id"] == good["id"] and still["is_current"] is True
    with get_sessionmaker()() as s:
        doc = s.get(Document, doc_id)
        assert doc is not None
        attempts = s.scalars(
            select(ProcessingAttempt.status)
            .where(ProcessingAttempt.document_version_id == doc.current_version_id)
            .order_by(ProcessingAttempt.attempt_number)
        ).all()
        assert attempts == ["succeeded", "failed"]
        n = s.scalar(
            select(func.count())
            .select_from(ExtractionResult)
            .where(ExtractionResult.document_id == doc.id)
        )
        assert n == 1


def test_results_and_fields_are_append_only(client: TestClient, seeded: None) -> None:
    doc_id = _upload(
        client, synthetic.text_pdf(synthetic.repair_invoice_pages(claim_reference=_ref()))
    )
    (r,) = _results(client, doc_id)
    for sql in (
        "update extraction_results set document_type = 'x' where id = :id",
        "delete from extraction_results where id = :id",
        "update extracted_fields set raw_value = 'x' where result_id = :id",
    ):
        with pytest.raises(DBAPIError), get_engine().begin() as conn:
            conn.execute(text(sql), {"id": r["id"]})


# --- access ---------------------------------------------------------------------------


def test_source_text_needs_download_permission_and_tenants_are_isolated(
    client: TestClient, seeded: None
) -> None:
    doc_id = _upload(
        client, synthetic.text_pdf(synthetic.repair_invoice_pages(claim_reference=_ref()))
    )
    reviewer = _fields(_results(client, doc_id)[0])["invoice_number"]
    assert reviewer["source_text"] == "Invoice Number: INV-10066"
    admin = _fields(_results(client, doc_id, who=ADMIN)[0])["invoice_number"]  # read, no download
    assert admin["source_text"] is None and admin["raw_value"] == "INV-10066"
    other = login(client, GLOBEX, "globex-claims")
    assert client.get(f"/api/v1/documents/{doc_id}/results", headers=other).status_code == 404
    assert (
        client.get(f"/api/v1/documents/{doc_id}/classification", headers=other).status_code == 404
    )
