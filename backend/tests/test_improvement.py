import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from intakeflow.core.db import get_sessionmaker
from intakeflow.mortgage.rules_models import RuleEvaluation, WorkflowExecution

from .helpers import ADMIN, INTAKE, REVIEWER, SENIOR, login

API = "/api/v1/mortgage"
IMP = "/api/v1/improvement"


def post(client: TestClient, who: str, path: str, body: dict[str, Any] | None = None) -> Any:
    return client.post(path, headers=login(client, who), json=body or {})


def rule_def(doc: str) -> dict[str, Any]:
    return {
        "when": {
            "all": [
                {"fact": "case.stage", "op": "eq", "value": "processing"},
                {"not": {"fact": "documents.types", "op": "contains", "value": doc}},
            ]
        },
        "then": [{"action": "request_document", "params": {"document_type": doc}}],
    }


def approved_section(client: TestClient) -> str:
    src = post(
        client,
        ADMIN,
        f"{API}/guidelines/sources",
        {"code": f"g_{uuid.uuid4().hex[:8]}", "title": "G", "authority": "A"},
    ).json()
    gv = post(
        client,
        ADMIN,
        f"{API}/guidelines/versions",
        {"source_id": src["id"], "label": "v1", "effective_from": "2026-01-01"},
    ).json()
    sec = post(
        client,
        ADMIN,
        f"{API}/guidelines/versions/{gv['id']}/sections",
        {"section_ref": "1", "title": "t", "summary": "s"},
    ).json()
    assert (
        post(
            client, SENIOR, f"{API}/guidelines/versions/{gv['id']}/status", {"status": "approved"}
        ).status_code
        == 200
    )
    return str(sec["sections"][0]["id"])


def make_version(
    client: TestClient, rule_id: str, doc: str, section: str, submit: bool
) -> dict[str, Any]:
    v = post(
        client,
        ADMIN,
        f"{API}/rules/{rule_id}/versions",
        {
            "definition": rule_def(doc),
            "applicability": [{"lifecycle_stage": "processing"}],
            "guideline_section_id": section,
            "effective_from": "2026-01-01",
        },
    )
    assert v.status_code == 201, v.text
    vid = v.json()["id"]
    ctx = {"case.stage": "processing", "documents.types": []}
    post(
        client,
        ADMIN,
        f"{API}/rule-versions/{vid}/tests",
        {"name": "fires", "context": ctx, "expect_match": True},
    )
    post(
        client,
        ADMIN,
        f"{API}/rule-versions/{vid}/tests",
        {
            "name": "quiet",
            "context": {"case.stage": "processing", "documents.types": [doc]},
            "expect_match": False,
        },
    )
    if submit:
        assert post(client, ADMIN, f"{API}/rule-versions/{vid}/submit").status_code == 200
    return dict(v.json())


def live_baseline(client: TestClient, section: str) -> tuple[str, dict[str, Any]]:
    rule_id = post(
        client,
        ADMIN,
        f"{API}/rules",
        {"code": f"imp_{uuid.uuid4().hex[:8]}", "name": "Docs", "category": "document_requirement"},
    ).json()
    base = make_version(client, rule_id, "pay_stub", section, submit=True)
    assert (
        post(
            client, SENIOR, f"{API}/rule-versions/{base['id']}/decision", {"approve": True}
        ).status_code
        == 200
    )
    return rule_id, base


def test_replay_is_side_effect_free_and_reports_the_difference(
    client: TestClient, seeded: None
) -> None:
    section = approved_section(client)
    rule_id, base = live_baseline(client, section)
    for _ in range(3):
        post(
            client,
            INTAKE,
            f"{API}/cases",
            {"case_number": f"I-{uuid.uuid4().hex[:8]}", "lifecycle_stage": "processing"},
        )
    cand = make_version(client, rule_id, "w2_wage_statement", section, submit=False)
    prop = post(
        client,
        ADMIN,
        f"{IMP}/proposals",
        {
            "title": "Ask for W-2 instead",
            "rationale": "Income proof",
            "candidate_rule_version_id": cand["id"],
            "baseline_rule_version_id": base["id"],
        },
    )
    assert prop.status_code == 201, prop.text
    pid = prop.json()["id"]

    with get_sessionmaker().begin() as s:
        before = (
            s.scalar(select(func.count()).select_from(RuleEvaluation)),
            s.scalar(select(func.count()).select_from(WorkflowExecution)),
        )
    done = post(client, ADMIN, f"{IMP}/proposals/{pid}/replay", {"stage": "processing"})
    assert done.status_code == 200, done.text
    summary = done.json()["replays"][0]["summary"]
    assert (
        summary["cases"] >= 3
        and summary["changed"] >= 3
        and summary["candidate_tests_passing"] is True
    )
    assert done.json()["status"] == "replayed"
    with get_sessionmaker().begin() as s:
        after = (
            s.scalar(select(func.count()).select_from(RuleEvaluation)),
            s.scalar(select(func.count()).select_from(WorkflowExecution)),
        )
    assert before == after  # replay never writes evaluations or actions
    with get_sessionmaker().begin() as s, pytest.raises(DBAPIError):
        s.execute(text("UPDATE replay_case_results SET changed = 0"))


def test_release_gates_then_rollback_restores_the_baseline_as_a_new_version(
    client: TestClient, seeded: None
) -> None:
    section = approved_section(client)
    rule_id, base = live_baseline(client, section)
    post(
        client,
        INTAKE,
        f"{API}/cases",
        {"case_number": f"I-{uuid.uuid4().hex[:8]}", "lifecycle_stage": "processing"},
    )
    cand = make_version(client, rule_id, "w2_wage_statement", section, submit=True)
    pid = post(
        client,
        ADMIN,
        f"{IMP}/proposals",
        {
            "title": "Swap",
            "rationale": "r",
            "candidate_rule_version_id": cand["id"],
            "baseline_rule_version_id": base["id"],
        },
    ).json()["id"]

    # Cannot release without a replay; reviewers cannot approve; the proposer cannot self-approve.
    assert (
        post(client, SENIOR, f"{IMP}/proposals/{pid}/release").json()["code"] == "replay_required"
    )
    post(client, ADMIN, f"{IMP}/proposals/{pid}/replay", {"stage": "processing"})
    assert post(client, REVIEWER, f"{IMP}/proposals/{pid}/release").status_code == 403
    assert post(client, ADMIN, f"{IMP}/proposals/{pid}/release").status_code == 403

    out = post(client, SENIOR, f"{IMP}/proposals/{pid}/release", {"note": "replay looked right"})
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["status"] == "released" and body["candidate_status"] == "approved"
    assert body["releases"][0]["kind"] == "release"
    rules = {r["id"]: r for r in client.get(f"{API}/rules", headers=login(client, ADMIN)).json()}
    assert rules[base["id"]]["status"] == "retired" and rules[cand["id"]]["status"] == "approved"

    back = post(client, SENIOR, f"{IMP}/proposals/{pid}/rollback", {"note": "too noisy"})
    assert back.status_code == 200, back.text
    assert back.json()["status"] == "rolled_back"
    rules = client.get(f"{API}/rules", headers=login(client, ADMIN)).json()
    mine = [r for r in rules if r["rule_id"] == rule_id]
    assert sorted(r["version_number"] for r in mine) == [1, 2, 3]  # history kept, never edited
    by_status = {r["version_number"]: r["status"] for r in mine}
    assert by_status == {1: "retired", 2: "retired", 3: "approved"}
    restored = next(r for r in mine if r["version_number"] == 3)
    assert restored["definition"] == base["definition"]  # the baseline behaviour is back
    assert post(client, SENIOR, f"{IMP}/proposals/{pid}/rollback").status_code == 409

    mon = client.get(f"{IMP}/proposals/{pid}/monitor", headers=login(client, REVIEWER))
    assert mon.status_code == 200 and "candidate" in mon.json() and "baseline" in mon.json()


def test_invalid_proposals_are_refused(client: TestClient, seeded: None) -> None:
    section = approved_section(client)
    rule_id, base = live_baseline(client, section)
    other_rule = post(
        client,
        ADMIN,
        f"{API}/rules",
        {"code": f"o_{uuid.uuid4().hex[:8]}", "name": "O", "category": "validation"},
    ).json()
    other = make_version(client, other_rule, "pay_stub", section, submit=False)
    cross = post(
        client,
        ADMIN,
        f"{IMP}/proposals",
        {
            "title": "x",
            "rationale": "r",
            "candidate_rule_version_id": other["id"],
            "baseline_rule_version_id": base["id"],
        },
    )
    assert cross.status_code == 422 and cross.json()["code"] == "different_rule"
    live = post(
        client,
        ADMIN,
        f"{IMP}/proposals",
        {"title": "x", "rationale": "r", "candidate_rule_version_id": base["id"]},
    )
    assert live.status_code == 422 and live.json()["code"] == "candidate_not_open"
    assert rule_id
    assert client.get(f"{IMP}/proposals", headers=login(client, INTAKE)).status_code == 403
