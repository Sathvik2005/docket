from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from intakeflow.core.db import get_engine
from intakeflow.identity.deps import Principal, require
from intakeflow.identity.permissions import BUILTIN_ROLES
from intakeflow.identity.permissions import Permission as P

from .helpers import ADMIN, GLOBEX, INTAKE, INTEGRATIONS, REVIEWER, SENIOR, login

# --- the role/permission matrix itself -------------------------------------------------

SEPARATIONS = [
    ("reviewer", P.DELIVERIES_REPLAY, False),
    ("reviewer", P.EVENTS_REPLAY, False),
    ("reviewer", P.REVIEWS_DECIDE, True),
    ("reviewer", P.REVIEWS_OVERRIDE_VALIDATION, False),
    ("senior_reviewer", P.REVIEWS_OVERRIDE_VALIDATION, True),
    ("integration_operator", P.REVIEWS_DECIDE, False),
    ("integration_operator", P.DELIVERIES_REPLAY, True),
    ("administrator", P.REVIEWS_DECIDE, False),
    ("administrator", P.DELIVERIES_REPLAY, False),
    ("administrator", P.SCHEMAS_MANAGE, True),
    ("intake_operator", P.DOCUMENTS_UPLOAD, True),
    ("intake_operator", P.REVIEWS_DECIDE, False),
    ("intake_operator", P.SCHEMAS_MANAGE, False),
]


@pytest.mark.parametrize(("role", "perm", "expected"), SEPARATIONS)
def test_role_matrix(role: str, perm: P, expected: bool) -> None:
    assert (perm in BUILTIN_ROLES[role][1]) is expected


# --- enforcement through the real authentication dependency ---------------------------


@pytest.fixture
def guarded(client: TestClient, seeded: None) -> TestClient:
    """Mount probe routes guarded by permissions whose real endpoints arrive later."""
    app: FastAPI = client.app  # type: ignore[assignment]

    @app.post("/api/v1/_probe/deliveries/replay")
    def _replay(_: Annotated[Principal, Depends(require(P.DELIVERIES_REPLAY))]) -> dict[str, str]:
        return {"ok": "replayed"}

    @app.post("/api/v1/_probe/reviews/approve")
    def _approve(_: Annotated[Principal, Depends(require(P.REVIEWS_DECIDE))]) -> dict[str, str]:
        return {"ok": "approved"}

    return client


@pytest.mark.parametrize(
    ("email", "path", "status"),
    [
        (REVIEWER, "/api/v1/_probe/deliveries/replay", 403),
        (INTEGRATIONS, "/api/v1/_probe/deliveries/replay", 200),
        (INTEGRATIONS, "/api/v1/_probe/reviews/approve", 403),
        (REVIEWER, "/api/v1/_probe/reviews/approve", 200),
        (ADMIN, "/api/v1/_probe/reviews/approve", 403),
        (INTAKE, "/api/v1/_probe/deliveries/replay", 403),
    ],
)
def test_permission_enforcement(guarded: TestClient, email: str, path: str, status: int) -> None:
    assert guarded.post(path, headers=login(guarded, email)).status_code == status


def test_unauthenticated_is_401_not_403(guarded: TestClient) -> None:
    assert guarded.post("/api/v1/_probe/reviews/approve").status_code == 401


def test_users_endpoint_authorization(client: TestClient, seeded: None) -> None:
    assert client.get("/api/v1/users", headers=login(client, ADMIN)).status_code == 200
    for email in (REVIEWER, INTAKE, INTEGRATIONS):
        assert client.get("/api/v1/users", headers=login(client, email)).status_code == 403


def test_me_lists_roles_and_permissions(client: TestClient, seeded: None) -> None:
    body = client.get("/api/v1/me", headers=login(client, SENIOR)).json()
    assert body["roles"] == ["senior_reviewer"]
    assert "reviews:override_validation" in body["permissions"]
    assert "deliveries:replay" not in body["permissions"]


# --- denials are audited without leaking information ----------------------------------


def test_denial_is_audited_and_response_is_generic(client: TestClient, seeded: None) -> None:
    headers = {**login(client, REVIEWER), "X-Correlation-ID": "deny-test-0001"}
    r = client.get("/api/v1/users", headers=headers)
    assert r.status_code == 403
    assert r.json()["detail"] is None
    assert "users:read" not in r.text

    events = client.get(
        "/api/v1/audit-events",
        params={"correlation_id": "deny-test-0001"},
        headers=login(client, ADMIN),
    ).json()["items"]
    assert len(events) == 1
    ev = events[0]
    assert ev["action"] == "authz.denied" and ev["outcome"] == "denied"
    assert ev["details"] == {"permission": "users:read", "method": "GET", "route": "/api/v1/users"}
    assert "Bearer" not in str(ev)


# --- request bodies cannot escalate privileges -----------------------------------------


def test_non_admin_cannot_change_roles(client: TestClient, seeded: None) -> None:
    me = client.get("/api/v1/me", headers=login(client, REVIEWER)).json()
    r = client.put(
        f"/api/v1/users/{me['user_id']}/roles",
        json={"roles": ["administrator"], "reason": "please"},
        headers={**login(client, REVIEWER), "X-Correlation-ID": "escalate-try-01"},
    )
    assert r.status_code == 403
    ev = client.get(
        "/api/v1/audit-events",
        params={"correlation_id": "escalate-try-01"},
        headers=login(client, ADMIN),
    ).json()["items"][0]
    # The audit row names the endpoint template, not the concrete user ID.
    assert ev["details"]["route"] == "/api/v1/users/{user_id}/roles"
    assert me["user_id"] not in str(ev["details"])


def test_body_fields_do_not_change_identity(client: TestClient, seeded: None) -> None:
    # Extra identity-looking fields are ignored; the token decides who you are.
    r = client.post(
        "/api/v1/auth/dev-token",
        json={"tenant": "acme-insurance", "email": REVIEWER, "roles": ["administrator"]},
    )
    token = r.json()["access_token"]
    me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["roles"] == ["reviewer"]


def test_role_change_is_audited_with_transition(client: TestClient, seeded: None) -> None:
    admin = login(client, ADMIN)
    users = {u["email"]: u for u in client.get("/api/v1/users", headers=admin).json()}
    target = users[INTAKE]
    r = client.put(
        f"/api/v1/users/{target['id']}/roles",
        json={"roles": ["intake_operator", "reviewer"], "reason": "cover for leave"},
        headers=admin,
    )
    assert r.status_code == 200 and r.json()["roles"] == ["intake_operator", "reviewer"]
    ev = client.get(
        "/api/v1/audit-events",
        params={"entity_id": target["id"], "action": "user.roles_changed"},
        headers=admin,
    ).json()["items"][0]
    assert (ev["from_state"], ev["to_state"]) == ("intake_operator", "intake_operator,reviewer")
    assert ev["details"]["reason"] == "cover for leave"
    # restore for other tests
    client.put(
        f"/api/v1/users/{target['id']}/roles",
        json={"roles": ["intake_operator"], "reason": "restore"},
        headers=admin,
    )


def test_role_change_validation(client: TestClient, seeded: None) -> None:
    admin = login(client, ADMIN)
    me = client.get("/api/v1/me", headers=admin).json()
    r = client.put(
        f"/api/v1/users/{me['user_id']}/roles",
        json={"roles": ["reviewer"], "reason": "oops"},
        headers=admin,
    )
    assert r.status_code == 422 and r.json()["code"] == "self_lockout"
    r = client.put(
        f"/api/v1/users/{me['user_id']}/roles",
        json={"roles": ["administrator", "superuser"], "reason": "x" * 5},
        headers=admin,
    )
    assert r.status_code == 422 and r.json()["code"] == "unknown_role"


# --- tenant isolation ------------------------------------------------------------------


def test_cross_tenant_user_is_not_found(client: TestClient, seeded: None) -> None:
    globex_me = client.get("/api/v1/me", headers=login(client, GLOBEX, "globex-claims")).json()
    r = client.put(
        f"/api/v1/users/{globex_me['user_id']}/roles",
        json={"roles": ["administrator"], "reason": "takeover"},
        headers=login(client, ADMIN),
    )
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


def test_user_listing_is_tenant_scoped(client: TestClient, seeded: None) -> None:
    emails = {u["email"] for u in client.get("/api/v1/users", headers=login(client, ADMIN)).json()}
    assert GLOBEX not in emails and ADMIN in emails


def test_audit_log_is_tenant_scoped(client: TestClient, seeded: None) -> None:
    globex = {**login(client, GLOBEX, "globex-claims"), "X-Correlation-ID": "globex-deny-01"}
    assert client.get("/api/v1/users", headers=globex).status_code == 403
    items = client.get(
        "/api/v1/audit-events",
        params={"correlation_id": "globex-deny-01"},
        headers=login(client, ADMIN),
    ).json()["items"]
    assert items == []


# --- audit storage guarantees ----------------------------------------------------------


def test_audit_events_are_append_only(client: TestClient, seeded: None) -> None:
    client.get("/api/v1/users", headers=login(client, REVIEWER))  # ensure at least one row
    with get_engine().connect() as conn:
        for stmt in ("UPDATE audit_events SET action = 'x'", "DELETE FROM audit_events"):
            with pytest.raises(DBAPIError, match="append-only"):
                conn.execute(text(stmt))
            conn.rollback()


def test_audit_pagination(client: TestClient, seeded: None) -> None:
    reviewer = login(client, REVIEWER)
    for i in range(3):
        client.get("/api/v1/users", headers={**reviewer, "X-Correlation-ID": f"page-test-{i:04d}"})
    admin = login(client, ADMIN)
    page1 = client.get(
        "/api/v1/audit-events", params={"limit": 2, "outcome": "denied"}, headers=admin
    ).json()
    assert len(page1["items"]) == 2 and page1["next_cursor"]
    page2 = client.get(
        "/api/v1/audit-events",
        params={"limit": 2, "outcome": "denied", "cursor": page1["next_cursor"]},
        headers=admin,
    ).json()
    ids1 = {e["id"] for e in page1["items"]}
    assert ids1.isdisjoint({e["id"] for e in page2["items"]})
    bad = client.get("/api/v1/audit-events", params={"cursor": "%%%"}, headers=admin)
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_cursor"
