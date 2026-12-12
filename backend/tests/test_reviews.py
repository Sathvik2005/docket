import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from intakeflow import synthetic
from intakeflow.core.db import get_engine, get_sessionmaker
from intakeflow.extraction.models import ExtractedField
from intakeflow.reviews.models import ReviewTask
from intakeflow.worker import drain

from .helpers import ADMIN, GLOBEX, INTAKE, INTEGRATIONS, REVIEWER, SENIOR, login

pytestmark = pytest.mark.usefixtures("seeded")


def _ref() -> str:
    return f"CLM-2026-{uuid.uuid4().int % 1_000_000:06d}"


def _upload(client: TestClient, pages: list[list[str]]) -> str:
    r = client.post(
        "/api/v1/documents",
        files={"file": ("pkg.pdf", synthetic.text_pdf(pages), "application/pdf")},
        headers=login(client, INTAKE),
    )
    assert r.status_code == 202, r.text
    drain("processing")
    return str(r.json()["id"])


def _claim_doc(client: TestClient, **kw: str) -> str:
    kw.setdefault("claim_reference", _ref())
    return _upload(client, synthetic.claim_form_pages(**kw))


def _task_for(client: TestClient, doc_id: str, status: str = "active") -> dict[str, Any]:
    page = client.get(
        "/api/v1/reviews", params={"status": status, "limit": 200}, headers=login(client, REVIEWER)
    ).json()
    return next(t for t in page["items"] if t["document_id"] == doc_id)


def _get(client: TestClient, task_id: str, who: str = REVIEWER) -> dict[str, Any]:
    r = client.get(f"/api/v1/reviews/{task_id}", headers=login(client, who))
    assert r.status_code == 200, r.text
    return dict(r.json())


def _claim(client: TestClient, task_id: str, who: str = REVIEWER) -> dict[str, Any]:
    v = _get(client, task_id, who)["task"]["version"]
    r = client.post(
        f"/api/v1/reviews/{task_id}/claim", json={"expected_version": v}, headers=login(client, who)
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


def _field(detail: dict[str, Any], name: str, result: int = 0) -> dict[str, Any]:
    return next(f for f in detail["results"][result]["fields"] if f["name"] == name)


def _patch(
    client: TestClient,
    task_id: str,
    field_id: str,
    value: str | None,
    who: str = REVIEWER,
    **kw: Any,
) -> Any:
    v = _get(client, task_id, who)["task"]["version"]
    return client.patch(
        f"/api/v1/reviews/{task_id}/fields/{field_id}",
        json={"value": value, "expected_version": v, **kw},
        headers=login(client, who),
    )


def _decide(client: TestClient, task_id: str, decision: str, who: str = REVIEWER, **kw: Any) -> Any:
    v = _get(client, task_id, who)["task"]["version"]
    return client.post(
        f"/api/v1/reviews/{task_id}/decision",
        json={"decision": decision, "expected_version": v, **kw},
        headers=login(client, who),
    )


def _doc(client: TestClient, doc_id: str) -> dict[str, Any]:
    return dict(client.get(f"/api/v1/documents/{doc_id}", headers=login(client, REVIEWER)).json())


# --- happy path -----------------------------------------------------------------------


def test_clean_claim_is_queued_claimed_and_approved(client: TestClient) -> None:
    doc_id = _claim_doc(client)
    task = _task_for(client, doc_id)
    assert task["status"] == "open" and task["reasons"] == ["policy_requires_approval"]
    detail = _get(client, task["id"])
    assert detail["eligible"] is True and detail["blockers"] == []

    claimed = _claim(client, task["id"])
    assert claimed["task"]["status"] == "claimed"
    assert _doc(client, doc_id)["review_state"] == "in_review"

    r = _decide(client, task["id"], "approve")
    assert r.status_code == 200, r.text
    record = r.json()["decision"]["approved_record"]["instances"][0]
    assert record["document_type"] == "claim_form"
    assert record["values"]["claim_amount"] == "1274.40" and record["schema_version_id"]
    doc = _doc(client, doc_id)
    assert doc["review_state"] == "approved" and doc["status"] == "ready_for_delivery"
    events = client.get(
        "/api/v1/audit-events", params={"action": "review.approve"}, headers=login(client, ADMIN)
    ).json()["items"]
    assert any(e["entity_id"] == doc_id for e in events)


def test_auto_approvable_document_gets_no_task(client: TestClient) -> None:
    doc_id = _upload(client, synthetic.repair_invoice_pages(claim_reference=_ref()))
    page = client.get(
        "/api/v1/reviews", params={"limit": 200}, headers=login(client, REVIEWER)
    ).json()
    assert doc_id not in {t["document_id"] for t in page["items"]}


# --- approval gates -------------------------------------------------------------------


def test_invalid_field_blocks_approval_until_corrected_and_original_is_kept(
    client: TestClient,
) -> None:
    doc_id = _claim_doc(client, claim_reference="CLM-26-1")
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id)
    r = _decide(client, task_id, "approve")
    assert r.status_code == 422 and r.json()["code"] == "not_eligible"
    assert [b["code"] for b in r.json()["blockers"]] == ["validation_failed"]

    field = _field(_get(client, task_id), "claim_reference")
    r = _patch(client, task_id, field["field_id"], "CLM-2026-123456")
    assert r.status_code == 200, r.text
    after = _field(r.json(), "claim_reference")
    assert after["status"] == "valid" and after["corrected"] is True
    assert after["extracted_value"] == "CLM-26-1"  # original kept beside the correction
    assert r.json()["history"]["corrections"][0]["original_value"] == "CLM-26-1"
    with get_sessionmaker()() as s:
        stored = s.get(ExtractedField, uuid.UUID(field["field_id"]))
        assert stored is not None and stored.raw_value == "CLM-26-1"

    r = _decide(client, task_id, "approve")
    assert r.status_code == 200, r.text
    values = r.json()["decision"]["approved_record"]["instances"][0]["values"]
    assert values["claim_reference"] == "CLM-2026-123456"


def test_blocked_approval_is_audited(client: TestClient) -> None:
    doc_id = _claim_doc(client, claim_reference="bad")
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id)
    assert _decide(client, task_id, "approve").status_code == 422
    events = client.get(
        "/api/v1/audit-events",
        params={"action": "review.approval_blocked"},
        headers=login(client, ADMIN),
    ).json()["items"]
    assert any(e["entity_id"] == task_id and e["outcome"] == "denied" for e in events)


def test_validation_override_needs_permission_and_reason(client: TestClient) -> None:
    doc_id = _claim_doc(client, incident_date="2026-09-20", date_reported="2026-09-16")
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id)
    key = next(b["key"] for b in _get(client, task_id)["blockers"])
    assert key.endswith(":rule:incident_before_report")

    overrides = [{"key": key, "reason": "broker confirmed the dates were swapped on the form"}]
    r = _decide(client, task_id, "approve", overrides=overrides)
    assert r.status_code == 422 and r.json()["blockers"][0]["override_denied"] is True

    v = _get(client, task_id)["task"]["version"]
    release = client.post(
        f"/api/v1/reviews/{task_id}/release",
        json={"expected_version": v},
        headers=login(client, REVIEWER),
    )
    assert release.status_code == 200
    _claim(client, task_id, SENIOR)
    r = _decide(client, task_id, "approve", who=SENIOR, overrides=overrides)
    assert r.status_code == 200, r.text
    assert r.json()["history"]["decisions"][0]["overrides"][0]["key"] == key


def test_missing_required_field_cannot_be_overridden(client: TestClient) -> None:
    pages = synthetic.claim_form_pages(claim_reference=_ref())
    pages[0] = [ln for ln in pages[0] if not ln.startswith("Policy Number")]
    doc_id = _upload(client, pages)
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id, SENIOR)
    blocker = next(b for b in _get(client, task_id, SENIOR)["blockers"])
    assert blocker["code"] == "missing_required" and blocker["overridable"] is False
    r = _decide(
        client,
        task_id,
        "approve",
        who=SENIOR,
        overrides=[{"key": blocker["key"], "reason": "trust me"}],
    )
    assert r.status_code == 422


def test_uncertain_field_must_be_confirmed(client: TestClient) -> None:
    pages = synthetic.claim_form_pages(claim_reference=_ref())
    pages[0].insert(7, "Insured Name: Another Person")  # a conflicting value for the claimant
    doc_id = _upload(client, pages)
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id)
    detail = _get(client, task_id)
    assert [b["code"] for b in detail["blockers"]] == ["unconfirmed_field"]
    field = _field(detail, "claimant_name")
    assert field["confidence"] == 0.55
    r = _patch(client, task_id, field["field_id"], field["extracted_value"])
    assert r.status_code == 200 and r.json()["eligible"] is True
    assert r.json()["history"]["corrections"][0]["kind"] == "confirmation"
    assert _decide(client, task_id, "approve").status_code == 200


def test_reason_required_for_configured_fields(client: TestClient) -> None:
    doc_id = _claim_doc(client)
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id)
    field = _field(_get(client, task_id), "claim_amount")
    r = _patch(client, task_id, field["field_id"], "1300.00")
    assert r.status_code == 422 and r.json()["code"] == "reason_required"
    r = _patch(client, task_id, field["field_id"], "1300.00", reason="invoice total updated")
    assert r.status_code == 200


def test_reject_and_request_correction_need_a_reason(client: TestClient) -> None:
    doc_id = _claim_doc(client)
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id)
    assert _decide(client, task_id, "reject").status_code == 422
    r = _decide(client, task_id, "reject", reason_code="not_covered", comment="policy lapsed")
    assert r.status_code == 200
    assert _doc(client, doc_id)["status"] == "rejected"

    doc_id = _claim_doc(client)
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id)
    r = _decide(client, task_id, "request_correction", reason_code="illegible_page")
    assert r.status_code == 200 and r.json()["task"]["status"] == "completed"
    assert _doc(client, doc_id)["review_state"] == "review_required"


def test_unknown_document_cannot_be_approved_but_can_be_rejected(client: TestClient) -> None:
    doc_id = _upload(client, [["MINUTES OF THE GARDEN CLUB (synthetic)", "Attendees: twelve"]])
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id, SENIOR)
    codes = {b["code"] for b in _get(client, task_id, SENIOR)["blockers"]}
    assert "no_schema" in codes
    blockers = _get(client, task_id, SENIOR)["blockers"]
    overrides = [{"key": b["key"], "reason": "looked at it"} for b in blockers]
    assert _decide(client, task_id, "approve", who=SENIOR, overrides=overrides).status_code == 422
    assert (
        _decide(client, task_id, "reject", who=SENIOR, reason_code="not_a_claim").status_code == 200
    )


# --- concurrency ----------------------------------------------------------------------


def test_stale_versions_and_double_claims_are_rejected(client: TestClient) -> None:
    doc_id = _claim_doc(client)
    task_id = _task_for(client, doc_id)["id"]
    v = _get(client, task_id)["task"]["version"]
    first = client.post(
        f"/api/v1/reviews/{task_id}/claim",
        json={"expected_version": v},
        headers=login(client, REVIEWER),
    )
    assert first.status_code == 200
    stale = client.post(
        f"/api/v1/reviews/{task_id}/claim",
        json={"expected_version": v},
        headers=login(client, SENIOR),
    )
    assert stale.status_code == 409 and stale.json()["code"] == "conflict_stale_version"
    v2 = first.json()["task"]["version"]
    second = client.post(
        f"/api/v1/reviews/{task_id}/claim",
        json={"expected_version": v2},
        headers=login(client, SENIOR),
    )
    assert second.status_code == 409 and second.json()["code"] == "already_claimed"
    field = _field(first.json(), "claimant_name")
    r = _patch(client, task_id, field["field_id"], "Someone Else", who=SENIOR)
    assert r.status_code == 409 and r.json()["code"] == "not_assignee"
    r = client.post(
        f"/api/v1/reviews/{task_id}/decision",
        json={"decision": "approve", "expected_version": v},
        headers=login(client, REVIEWER),
    )
    assert r.status_code == 409 and r.json()["code"] == "conflict_stale_version"


def test_reprocessing_supersedes_the_open_task(client: TestClient) -> None:
    doc_id = _claim_doc(client)
    old = _task_for(client, doc_id)["id"]
    _claim(client, old)
    r = client.post(
        f"/api/v1/documents/{doc_id}/process",
        json={"reason": "rerun"},
        headers=login(client, INTAKE),
    )
    assert r.status_code == 202
    drain("processing")
    old_detail = _get(client, old)
    assert (
        old_detail["task"]["status"] == "cancelled"
        and old_detail["task"]["outcome"] == "superseded"
    )
    new = _task_for(client, doc_id)
    assert new["id"] != old and new["status"] == "open"
    assert _decide(client, old, "approve").json()["code"] == "task_not_active"
    with get_sessionmaker()() as s:
        active = s.scalars(
            select(ReviewTask).where(
                ReviewTask.document_id == uuid.UUID(doc_id),
                ReviewTask.status.in_(("open", "claimed")),
            )
        ).all()
        assert len(active) == 1


def test_decisions_and_corrections_are_append_only(client: TestClient) -> None:
    doc_id = _claim_doc(client)
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id)
    field = _field(_get(client, task_id), "claimant_name")
    assert _patch(client, task_id, field["field_id"], "Sample Claimant Jr").status_code == 200
    assert _decide(client, task_id, "approve").status_code == 200
    for sql in (
        "update review_decisions set decision = 'reject' where task_id = :id",
        "delete from review_decisions where task_id = :id",
        "update field_corrections set corrected_value = 'x' where task_id = :id",
    ):
        with pytest.raises(DBAPIError), get_engine().begin() as conn:
            conn.execute(text(sql), {"id": task_id})


# --- access ---------------------------------------------------------------------------


@pytest.mark.parametrize("who", [INTAKE, INTEGRATIONS, ADMIN])
def test_only_reviewers_can_decide(client: TestClient, who: str) -> None:
    doc_id = _claim_doc(client)
    task_id = _task_for(client, doc_id)["id"]
    r = client.post(
        f"/api/v1/reviews/{task_id}/claim", json={"expected_version": 1}, headers=login(client, who)
    )
    assert r.status_code == 403


def test_other_tenant_cannot_see_tasks(client: TestClient) -> None:
    doc_id = _claim_doc(client)
    task_id = _task_for(client, doc_id)["id"]
    other = login(client, GLOBEX, "globex-claims")
    assert client.get(f"/api/v1/reviews/{task_id}", headers=other).status_code == 404
    page = client.get("/api/v1/reviews", headers=other).json()
    assert task_id not in {t["id"] for t in page["items"]}


def test_classification_hold_can_be_confirmed_by_a_reviewer_with_a_reason(
    client: TestClient,
) -> None:
    # One weak boundary signal between two photo pages: the engine holds both (CLS-0016).
    ref = _ref()
    p1 = [
        "PHOTO SHEET",
        f"Claim Ref: {ref}",
        "Photo 1: damage view 1, caption recorded",
        "Taken By: Adjuster Sample A (synthetic)",
        "Photo Date: 2026-09-15",
        "Photo 2: damage view 2, caption recorded",
    ]
    p2 = [
        f"Claim Ref: {ref}",
        "Photo 3: damage view 3, caption recorded",
        "Photo Date: 2026-09-18",
        "Photo 4: damage view 4, caption recorded",
    ]
    doc_id = _upload(client, [p1, p2])
    task_id = _task_for(client, doc_id)["id"]
    _claim(client, task_id)
    blockers = _get(client, task_id)["blockers"]
    holds = [b for b in blockers if b["code"] == "classification_hold"]
    assert holds and all(b["override_permission"] == "reviews:decide" for b in holds)
    assert _decide(client, task_id, "approve").status_code == 422
    overrides = [
        {"key": b["key"], "reason": "pages checked, two separate photo sheets"} for b in blockers
    ]
    r = _decide(client, task_id, "approve", overrides=overrides)
    assert r.status_code == 200, r.text
