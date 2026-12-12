import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from intakeflow import synthetic
from intakeflow import synthetic_mortgage as sm
from intakeflow.core.db import get_sessionmaker
from intakeflow.worker import drain

from .helpers import ADMIN, GLOBEX, INTAKE, REVIEWER, login

API = "/api/v1"


def upload(client: TestClient, pages: list[list[str]]) -> str:
    r = client.post(
        f"{API}/documents",
        files={"file": ("doc.pdf", synthetic.text_pdf(pages), "application/pdf")},
        headers=login(client, INTAKE),
    )
    assert r.status_code == 202, r.text
    drain("processing")
    return str(r.json()["id"])


def task_for(client: TestClient, doc_id: str) -> dict[str, Any]:
    page = client.get(
        f"{API}/reviews", params={"status": "active", "limit": 200}, headers=login(client, REVIEWER)
    ).json()
    return next(t for t in page["items"] if t["document_id"] == doc_id)


def detail(client: TestClient, task_id: str) -> dict[str, Any]:
    return dict(client.get(f"{API}/reviews/{task_id}", headers=login(client, REVIEWER)).json())


def version(client: TestClient, task_id: str) -> int:
    return int(detail(client, task_id)["task"]["version"])


def claim(client: TestClient, task_id: str) -> None:
    r = client.post(
        f"{API}/reviews/{task_id}/claim",
        json={"expected_version": version(client, task_id)},
        headers=login(client, REVIEWER),
    )
    assert r.status_code == 200, r.text


def patch(client: TestClient, task_id: str, name: str, value: str, **kw: str) -> None:
    field = next(f for f in detail(client, task_id)["results"][0]["fields"] if f["name"] == name)
    r = client.patch(
        f"{API}/reviews/{task_id}/fields/{field['field_id']}",
        json={"value": value, "expected_version": version(client, task_id), **kw},
        headers=login(client, REVIEWER),
    )
    assert r.status_code == 200, r.text


def decide(client: TestClient, task_id: str, decision: str, **kw: str) -> None:
    r = client.post(
        f"{API}/reviews/{task_id}/decision",
        json={"decision": decision, "expected_version": version(client, task_id), **kw},
        headers=login(client, REVIEWER),
    )
    assert r.status_code == 200, r.text


def reviewed_pay_stub(client: TestClient) -> str:
    """A pay stub with two confirmed fields and one corrected field, approved."""
    doc = upload(client, sm.pay_stub_pages(employee=f"Person {uuid.uuid4().hex[:6]}"))
    task = task_for(client, doc)["id"]
    claim(client, task)
    patch(client, task, "employer_name", "Example Manufacturing Co")  # same value: confirmation
    patch(client, task, "pay_frequency", "semimonthly")
    patch(client, task, "gross_pay_current", "2200.00", reason="Corrected from the printed stub")
    decide(client, task, "approve")
    return doc


def new_dataset(client: TestClient) -> str:
    r = client.post(
        f"{API}/ai/datasets",
        headers=login(client, ADMIN),
        json={"name": f"ds-{uuid.uuid4().hex[:8]}"},
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def build(client: TestClient, ds: str, **body: Any) -> Any:
    return client.post(
        f"{API}/ai/datasets/{ds}/versions",
        headers=login(client, ADMIN),
        json={"document_types": ["pay_stub"], **body},
    )


def test_only_explicitly_reviewed_approved_fields_become_examples(
    client: TestClient, seeded: None
) -> None:
    approved = reviewed_pay_stub(client)
    # A second pay stub is rejected: nothing from it may enter a dataset.
    rejected_doc = upload(client, sm.pay_stub_pages(employee="Rejected Person"))
    rt = task_for(client, rejected_doc)["id"]
    claim(client, rt)
    decide(client, rt, "reject", reason_code="not_a_pay_stub")

    ds = new_dataset(client)
    r = build(client, ds)
    assert r.status_code == 201, r.text
    report = r.json()["report"]
    assert report["labels"]["corrected"] >= 1 and report["labels"]["confirmed"] >= 2
    assert report["excluded"]["not_explicitly_reviewed"] >= 1  # untouched fields on approved docs
    assert report["excluded"]["task_not_approved"] >= 1
    assert set(report["by_document_type"]) == {"pay_stub"}

    rows = client.get(
        f"{API}/ai/dataset-versions/{r.json()['id']}/export", headers=login(client, ADMIN)
    ).text.splitlines()
    assert rows, "export returned nothing"
    assert all('"Rejected Person"' not in row for row in rows)
    import json

    parsed = [json.loads(x) for x in rows]
    corrected = [
        x for x in parsed if x["field"] == "gross_pay_current" and x["label"] == "corrected"
    ]
    assert corrected and corrected[0]["value"] == "2200.00"
    assert approved  # the reviewed document exists


def test_versions_are_deterministic_immutable_and_documents_never_straddle_splits(
    client: TestClient, seeded: None
) -> None:
    reviewed_pay_stub(client)
    ds = new_dataset(client)
    a = build(client, ds, seed="s1").json()
    b = build(client, ds, seed="s1").json()
    assert (a["version_number"], b["version_number"]) == (1, 2)
    assert a["manifest_hash"] == b["manifest_hash"]  # same data + params => same snapshot
    c = build(client, ds, seed="other-seed").json()
    assert c["params"]["seed"] == "other-seed"
    exp = client.get(
        f"{API}/ai/dataset-versions/{a['id']}/export", headers=login(client, ADMIN)
    ).text.splitlines()
    import json

    by_task: dict[str, set[str]] = {}
    for line in exp:
        x = json.loads(line)
        by_task.setdefault(x["provenance"]["result_id"], set()).add(x["split"])
    assert all(len(splits) == 1 for splits in by_task.values())
    with get_sessionmaker().begin() as s, pytest.raises(DBAPIError):
        s.execute(text("UPDATE ai_dataset_versions SET manifest_hash = 'x'"))
    with get_sessionmaker().begin() as s, pytest.raises(DBAPIError):
        s.execute(text("DELETE FROM ai_dataset_examples"))


def test_empty_selection_is_refused_with_reasons(client: TestClient, seeded: None) -> None:
    ds = new_dataset(client)
    r = build(client, ds, document_types=["w2_wage_statement"])
    assert r.status_code == 422 and r.json()["code"] == "no_eligible_examples"
    bad = build(client, ds, train=0.95, val=0.1)
    assert bad.status_code == 422


def test_permissions_audit_and_tenant_isolation(client: TestClient, seeded: None) -> None:
    reviewed_pay_stub(client)
    ds = new_dataset(client)
    v = build(client, ds).json()
    for who in (REVIEWER, INTAKE):
        assert client.get(f"{API}/ai/datasets", headers=login(client, who)).status_code == 403
        assert (
            client.get(
                f"{API}/ai/dataset-versions/{v['id']}/export", headers=login(client, who)
            ).status_code
            == 403
        )
    counts = client.get(
        f"{API}/ai/dataset-versions/{v['id']}/examples", headers=login(client, ADMIN)
    )
    assert counts.status_code == 200 and sum(counts.json()["counts"].values()) > 0
    client.get(f"{API}/ai/dataset-versions/{v['id']}/export", headers=login(client, ADMIN))
    events = client.get(
        f"{API}/audit-events",
        params={"action": "ai_dataset_version.exported"},
        headers=login(client, ADMIN),
    ).json()["items"]
    assert any(e["entity_id"] == v["id"] for e in events)
    g = login(client, GLOBEX, tenant="globex-claims")
    assert client.get(f"{API}/ai/dataset-versions/{v['id']}", headers=g).status_code in (403, 404)
