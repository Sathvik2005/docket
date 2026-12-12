import copy
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from intakeflow.core.db import get_engine
from intakeflow.schemas.defaults import DEFAULT_SCHEMAS

from .helpers import ADMIN, GLOBEX, INTAKE, REVIEWER, login

pytestmark = pytest.mark.usefixtures("seeded")


def _claim_form() -> dict[str, Any]:
    return copy.deepcopy(next(d for d in DEFAULT_SCHEMAS if d["document_type"] == "claim_form"))


def _schema_id(client: TestClient, headers: dict[str, str], doc_type: str) -> str:
    rows = client.get("/api/v1/schemas", headers=headers).json()
    return str(next(r["id"] for r in rows if r["document_type"] == doc_type))


def test_seeded_defaults_are_active(client: TestClient) -> None:
    h = login(client, REVIEWER)
    rows = client.get("/api/v1/schemas", headers=h).json()
    types = {r["document_type"]: r for r in rows}
    assert {d["document_type"] for d in DEFAULT_SCHEMAS} <= set(types)
    assert all(r["active_version"] is not None for r in types.values())


def test_draft_edit_activate_retires_previous(client: TestClient) -> None:
    h = login(client, ADMIN)
    before = next(
        r
        for r in client.get("/api/v1/schemas", headers=h).json()
        if r["document_type"] == "claim_form"
    )
    spec = _claim_form()
    spec["description"] = "v-next"
    r = client.post("/api/v1/schemas", json={"definition": spec}, headers=h)
    assert r.status_code == 201, r.text
    draft = r.json()
    assert draft["status"] == "draft"
    sid, n = before["id"], draft["version_number"]

    spec["description"] = "v-next edited"
    r = client.put(f"/api/v1/schemas/{sid}/versions/{n}", json={"definition": spec}, headers=h)
    assert r.status_code == 200 and r.json()["config_hash"] != draft["config_hash"]

    r = client.post(f"/api/v1/schemas/{sid}/versions/{n}/activate", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "active"
    old = client.get(f"/api/v1/schemas/{sid}/versions/{before['active_version']}", headers=h)
    assert old.json()["status"] == "retired"

    # active versions are immutable through the API ...
    r = client.put(f"/api/v1/schemas/{sid}/versions/{n}", json={"definition": spec}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "schema_immutable"
    r = client.post(f"/api/v1/schemas/{sid}/versions/{n}/activate", headers=h)
    assert r.status_code == 409

    # ... and in the database itself
    with pytest.raises(DBAPIError), get_engine().begin() as conn:
        conn.execute(
            text("update schema_versions set definition = '{}'::jsonb where id = :id"),
            {"id": draft["id"]},
        )

    events = client.get(
        "/api/v1/audit-events", params={"action": "schema.activated"}, headers=h
    ).json()
    assert any(e["entity_id"] == draft["id"] for e in events["items"])


def test_invalid_configuration_rejected(client: TestClient) -> None:
    h = login(client, ADMIN)
    spec = _claim_form()
    spec["fields"][0]["pattern"] = "("  # not a regex
    r = client.post("/api/v1/schemas", json={"definition": spec}, headers=h)
    assert r.status_code == 422 and r.json()["code"] == "invalid_schema"

    spec = _claim_form()
    spec["cross_field_rules"].append(
        {"id": "bad", "kind": "compare", "left": "nope", "op": "lt", "right": "x"}
    )
    r = client.post("/api/v1/schemas", json={"definition": spec}, headers=h)
    assert r.status_code == 422


@pytest.mark.parametrize("email", [REVIEWER, INTAKE])
def test_only_schema_managers_can_change(client: TestClient, email: str) -> None:
    sid = _schema_id(client, login(client, ADMIN), "claim_form")
    h = login(client, email)
    r = client.post("/api/v1/schemas", json={"definition": _claim_form()}, headers=h)
    assert r.status_code == 403
    r = client.post(f"/api/v1/schemas/{sid}/versions/1/activate", headers=h)
    assert r.status_code == 403


def test_other_tenant_schema_is_404(client: TestClient) -> None:
    sid = _schema_id(client, login(client, ADMIN), "claim_form")
    r = client.get(
        f"/api/v1/schemas/{sid}/versions/1", headers=login(client, GLOBEX, "globex-claims")
    )
    assert r.status_code == 404


def test_dry_run_reports_layers_without_storing(client: TestClient) -> None:
    h = login(client, REVIEWER)
    r = client.post(
        "/api/v1/schemas/dry-run",
        headers=h,
        json={
            "definition": _claim_form(),
            "values": {"claim_reference": "CLM-2026-00012", "incident_date": "2026-03-04"},
            "received_on": "2026-03-10",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_valid"] is False
    assert body["fields"]["claim_reference"]["status"] == "invalid"
    assert body["fields"]["policy_reference"]["status"] == "missing"
