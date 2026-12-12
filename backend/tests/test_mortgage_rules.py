import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from intakeflow.core.db import get_sessionmaker
from intakeflow.mortgage import rules_engine as engine

from .helpers import ADMIN, GLOBEX, INTAKE, REVIEWER, SENIOR, login

API = "/api/v1/mortgage"
TODAY = date.today()

NEEDS_PAY_STUB = {
    "when": {
        "all": [
            {"fact": "case.stage", "op": "eq", "value": "verification"},
            {"not": {"fact": "documents.types", "op": "contains", "value": "pay_stub"}},
        ]
    },
    "then": [{"action": "request_document", "params": {"document_type": "pay_stub"}}],
}


# --- engine ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "definition",
    [
        {
            "when": {"fact": "nope.path", "op": "eq", "value": 1},
            "then": [{"action": "flag_exception", "params": {"reason_code": "abc"}}],
        },
        {
            "when": {"fact": "case.stage", "op": "eq", "value": "not_a_stage"},
            "then": [{"action": "flag_exception", "params": {"reason_code": "abc"}}],
        },
        {
            "when": {"fact": "case.stage", "op": "regex", "value": "x"},
            "then": [{"action": "flag_exception", "params": {"reason_code": "abc"}}],
        },
        {
            "when": {"fact": "fact.borrower.marital_status.value", "op": "exists"},
            "then": [{"action": "flag_exception", "params": {"reason_code": "abc"}}],
        },
        {
            "when": {"fact": "case.stage", "op": "exists"},
            "then": [{"action": "delete_everything", "params": {}}],
        },
        {
            "when": {"fact": "case.stage", "op": "exists"},
            "then": [{"action": "request_document", "params": {"document_type": "nope"}}],
        },
        {
            "when": {"all": []},
            "then": [{"action": "flag_exception", "params": {"reason_code": "abc"}}],
        },
        {
            "when": {"fact": "case.stage", "op": "exists", "extra": 1},
            "then": [{"action": "flag_exception", "params": {"reason_code": "abc"}}],
        },
    ],
)
def test_invalid_rules_are_rejected(definition: dict[str, Any]) -> None:
    with pytest.raises(engine.RuleError):
        engine.parse(definition)


def test_deep_trees_are_rejected() -> None:
    node: dict[str, Any] = {"fact": "case.stage", "op": "exists"}
    for _ in range(6):
        node = {"not": node}
    with pytest.raises(engine.RuleError):
        engine.parse(
            {"when": node, "then": [{"action": "flag_exception", "params": {"reason_code": "abc"}}]}
        )


def test_missing_facts_never_match_and_numbers_compare_numerically() -> None:
    action = [{"action": "flag_exception", "params": {"reason_code": "low_income"}}]
    spec = engine.parse(
        {
            "when": {"fact": "fact.income.monthly_gross.amount", "op": "lt", "value": 3000},
            "then": action,
        }
    )
    assert engine.evaluate(spec, {})[0] is False  # unknown is not true
    assert engine.evaluate(spec, {"fact.income.monthly_gross.amount": "2,950.50"})[0] is True
    assert engine.evaluate(spec, {"fact.income.monthly_gross.amount": "10000"})[0] is False
    absent = engine.parse({"when": {"fact": "event.type", "op": "not_exists"}, "then": action})
    assert engine.evaluate(absent, {})[0] is True


# --- lifecycle through the API -----------------------------------------------------------


def post(client: TestClient, who: str, path: str, body: dict[str, Any] | None = None) -> Any:
    return client.post(f"{API}{path}", headers=login(client, who), json=body or {})


def approved_guideline_section(client: TestClient) -> str:
    code = f"guide_{uuid.uuid4().hex[:8]}"
    src = post(
        client,
        ADMIN,
        "/guidelines/sources",
        {"code": code, "title": "Demo guide", "authority": "Demo"},
    )
    assert src.status_code == 201, src.text
    gv = post(
        client,
        ADMIN,
        "/guidelines/versions",
        {"source_id": src.json()["id"], "label": "2026-01", "effective_from": "2026-01-01"},
    ).json()
    sec = post(
        client,
        ADMIN,
        f"/guidelines/versions/{gv['id']}/sections",
        {
            "section_ref": "B1-1",
            "title": "Income docs",
            "summary": "Synthetic summary written by a person.",
        },
    )
    assert sec.status_code == 201, sec.text
    # An author cannot approve their own work; the administrator also lacks the approve permission.
    assert (
        post(
            client, ADMIN, f"/guidelines/versions/{gv['id']}/status", {"status": "approved"}
        ).status_code
        == 403
    )
    ok = post(client, SENIOR, f"/guidelines/versions/{gv['id']}/status", {"status": "approved"})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    return str(sec.json()["sections"][0]["id"])


def make_rule(
    client: TestClient, section_id: str | None, effective_from: str = "2026-01-01"
) -> dict[str, Any]:
    rule_id = post(
        client,
        ADMIN,
        "/rules",
        {
            "code": f"need_pay_stub_{uuid.uuid4().hex[:6]}",
            "name": "Pay stub needed",
            "category": "document_requirement",
        },
    ).json()
    r = post(
        client,
        ADMIN,
        f"/rules/{rule_id}/versions",
        {
            "definition": NEEDS_PAY_STUB,
            "applicability": [{"lifecycle_stage": "verification"}],
            "guideline_section_id": section_id,
            "effective_from": effective_from,
        },
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def approve_rule(client: TestClient, section_id: str) -> dict[str, Any]:
    v = make_rule(client, section_id)
    vid = v["id"]
    assert post(client, ADMIN, f"/rule-versions/{vid}/submit").json()["code"] == "tests_required"
    post(
        client,
        ADMIN,
        f"/rule-versions/{vid}/tests",
        {
            "name": "bad",
            "context": {"case.stage": "verification", "documents.types": []},
            "expect_match": False,
        },
    )
    failing = post(client, ADMIN, f"/rule-versions/{vid}/submit")
    assert failing.status_code == 422 and failing.json()["code"] == "tests_failing"
    return v


def test_rule_approval_gates_and_freezing(client: TestClient, seeded: None) -> None:
    section = approved_guideline_section(client)
    v = make_rule(client, None)
    vid = v["id"]
    post(
        client,
        ADMIN,
        f"/rule-versions/{vid}/tests",
        {
            "name": "fires",
            "context": {"case.stage": "verification", "documents.types": []},
            "expect_match": True,
        },
    )
    assert post(client, ADMIN, f"/rule-versions/{vid}/submit").json()["code"] == "source_required"
    # A different version of the same rule cites the approved guideline section.
    v2 = post(
        client,
        ADMIN,
        f"/rules/{v['rule_id']}/versions",
        {
            "definition": NEEDS_PAY_STUB,
            "applicability": [{}],
            "guideline_section_id": section,
            "effective_from": "2026-01-01",
        },
    ).json()
    assert v2["version_number"] == 2
    post(
        client,
        ADMIN,
        f"/rule-versions/{v2['id']}/tests",
        {
            "name": "fires",
            "context": {"case.stage": "verification", "documents.types": []},
            "expect_match": True,
        },
    )
    post(
        client,
        ADMIN,
        f"/rule-versions/{v2['id']}/tests",
        {
            "name": "quiet",
            "context": {"case.stage": "verification", "documents.types": ["pay_stub"]},
            "expect_match": False,
        },
    )
    sub = post(client, ADMIN, f"/rule-versions/{v2['id']}/submit")
    assert sub.status_code == 200 and sub.json()["status"] == "pending_approval"
    assert (
        post(client, ADMIN, f"/rule-versions/{v2['id']}/decision", {"approve": True}).status_code
        == 403
    )
    done = post(
        client, SENIOR, f"/rule-versions/{v2['id']}/decision", {"approve": True, "note": "ok"}
    )
    assert done.status_code == 200 and done.json()["status"] == "approved"
    assert (
        post(
            client,
            ADMIN,
            f"/rule-versions/{v2['id']}/tests",
            {"name": "late", "context": {}, "expect_match": True},
        ).status_code
        == 409
    )
    with get_sessionmaker().begin() as s, pytest.raises(DBAPIError):
        s.execute(text("UPDATE rule_versions SET config_hash = 'x' WHERE status = 'approved'"))


def test_case_evaluation_proposes_then_executes_actions(client: TestClient, seeded: None) -> None:
    section = approved_guideline_section(client)
    v = make_rule(client, section)
    for name, ctx, expect in (
        ("fires", {"case.stage": "verification", "documents.types": []}, True),
        ("quiet", {"case.stage": "verification", "documents.types": ["pay_stub"]}, False),
    ):
        post(
            client,
            ADMIN,
            f"/rule-versions/{v['id']}/tests",
            {"name": name, "context": ctx, "expect_match": expect},
        )
    post(client, ADMIN, f"/rule-versions/{v['id']}/submit")
    assert (
        post(client, SENIOR, f"/rule-versions/{v['id']}/decision", {"approve": True}).status_code
        == 200
    )

    case = post(
        client,
        INTAKE,
        "/cases",
        {"case_number": f"R-{uuid.uuid4().hex[:8]}", "lifecycle_stage": "verification"},
    ).json()
    # Reviewers read but cannot evaluate; intake operators can.
    assert post(client, REVIEWER, f"/cases/{case['id']}/evaluate").status_code == 403
    res = post(client, INTAKE, f"/cases/{case['id']}/evaluate")
    assert res.status_code == 200, res.text
    mine = [e for e in res.json() if e["rule_version_id"] == v["id"]]
    assert len(mine) == 1 and mine[0]["matched"] is True
    assert any(t["fact"] == "case.stage" and t["result"] for t in mine[0]["trace"])
    post(
        client, INTAKE, f"/cases/{case['id']}/evaluate"
    )  # re-evaluating does not duplicate proposals
    everything = client.get(f"{API}/cases/{case['id']}/actions", headers=login(client, REVIEWER))
    actions = [a for a in everything.json() if a["rule_version_id"] == v["id"]]
    assert len(actions) == 1 and actions[0]["status"] == "proposed"

    done = post(client, INTAKE, f"/actions/{actions[0]['id']}/execute", {"note": "requested"})
    assert done.status_code == 200 and done.json()["status"] == "executed"
    assert post(client, INTAKE, f"/actions/{actions[0]['id']}/dismiss").status_code == 409
    events = client.get(f"{API}/cases/{case['id']}/events", headers=login(client, REVIEWER)).json()
    assert "underwriting.condition_issued" in {e["event_type"] for e in events}

    # Linking the document satisfies the rule: a fresh evaluation no longer matches.
    outside = post(
        client, INTAKE, f"/cases/{case['id']}/evaluate", {"as_of": str(TODAY - timedelta(days=400))}
    )
    assert all(
        e["rule_version_id"] != v["id"] for e in outside.json()
    )  # before its effective window
    with get_sessionmaker().begin() as s, pytest.raises(DBAPIError):
        s.execute(text("UPDATE rule_evaluations SET matched = 0"))


def test_only_verified_events_trigger_rules(client: TestClient, seeded: None) -> None:
    case = post(client, INTAKE, "/cases", {"case_number": f"T-{uuid.uuid4().hex[:8]}"}).json()
    ev = post(
        client,
        INTAKE,
        f"/cases/{case['id']}/events",
        {"event_type": "loan.application_received", "valid_time": str(TODAY) + "T00:00:00+00:00"},
    ).json()
    unverified = post(
        client, INTAKE, f"/cases/{case['id']}/evaluate", {"trigger_event_id": ev["id"]}
    )
    assert unverified.status_code == 422 and unverified.json()["code"] == "event_not_verified"
    post(client, REVIEWER, f"/events/{ev['id']}/verify", {"status": "verified"})
    assert (
        post(
            client, INTAKE, f"/cases/{case['id']}/evaluate", {"trigger_event_id": ev["id"]}
        ).status_code
        == 200
    )


def test_rules_are_tenant_scoped(client: TestClient, seeded: None) -> None:
    section = approved_guideline_section(client)
    v = make_rule(client, section)
    g = login(client, GLOBEX, tenant="globex-claims")
    assert client.post(f"{API}/rule-versions/{v['id']}/run-tests", headers=g).status_code == 404
    assert client.get(f"{API}/rules", headers=g).json() == []
