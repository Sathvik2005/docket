"""Populate a running local stack with synthetic mortgage demo data through the public API.

    python -m intakeflow.demo_mortgage [--api http://localhost:8000/api/v1]

Needs the API and a worker running, and the demo seed loaded. Everything created is fictional.
Safe to re-run: it creates new, uniquely numbered cases each time.
"""

import argparse
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

from intakeflow import synthetic
from intakeflow import synthetic_mortgage as sm

TENANT = "acme-insurance"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000/api/v1")
    args = ap.parse_args()
    c = httpx.Client(base_url=args.api, timeout=60)

    def token(email: str) -> dict[str, str]:
        r = c.post("/auth/dev-token", json={"tenant": TENANT, "email": email})
        r.raise_for_status()
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    admin, intake = token("admin@acme.example"), token("intake@acme.example")
    reviewer, senior = token("reviewer@acme.example"), token("senior.reviewer@acme.example")
    run = uuid.uuid4().hex[:6]

    def post(h: dict[str, str], path: str, body: dict[str, Any] | None = None) -> Any:
        for attempt in range(4):  # a just-created row may commit a moment after its response
            r = c.post(path, headers=h, json=body or {})
            if r.status_code == 404 and attempt < 3:
                time.sleep(0.4)
                continue
            break
        if r.status_code >= 300:
            raise SystemExit(f"{path} -> {r.status_code}: {r.text[:300]}")
        return r.json()

    now = datetime.now(UTC).isoformat()
    program = {p["code"]: p for p in c.get("/mortgage/programs", headers=admin).json()}
    product = post(
        admin,
        "/mortgage/products",
        {
            "program_code": "conventional",
            "code": f"conv_30yr_{run}",
            "name": "Conventional 30-yr Fixed (synthetic)",
            "investor": "Demo GSE",
            "effective_from": "2026-01-01",
        },
    )
    post(admin, f"/mortgage/products/{product['id']}/status", {"status": "approved"})

    # Guideline source -> approved version -> rule with tests -> approved by a second person.
    src = post(
        admin,
        "/mortgage/guidelines/sources",
        {
            "code": f"demo_guide_{run}",
            "title": "Demo Selling Guide (synthetic)",
            "authority": "Demo",
        },
    )
    gv = post(
        admin,
        "/mortgage/guidelines/versions",
        {"source_id": src["id"], "label": "2026-01", "effective_from": "2026-01-01"},
    )
    sec = post(
        admin,
        f"/mortgage/guidelines/versions/{gv['id']}/sections",
        {
            "section_ref": "B3-3.1",
            "title": "Income documentation",
            "summary": "Verification needs recent income evidence on file (own words).",
        },
    )
    post(senior, f"/mortgage/guidelines/versions/{gv['id']}/status", {"status": "approved"})
    rule_id = post(
        admin,
        "/mortgage/rules",
        {
            "code": f"need_pay_stub_{run}",
            "name": "Pay stub required at verification",
            "category": "document_requirement",
        },
    )
    definition = {
        "when": {
            "all": [
                {"fact": "case.stage", "op": "eq", "value": "verification"},
                {"not": {"fact": "documents.types", "op": "contains", "value": "pay_stub"}},
            ]
        },
        "then": [{"action": "request_document", "params": {"document_type": "pay_stub"}}],
    }
    rv = post(
        admin,
        f"/mortgage/rules/{rule_id}/versions",
        {
            "definition": definition,
            "applicability": [{"lifecycle_stage": "verification"}],
            "guideline_section_id": sec["sections"][0]["id"],
            "effective_from": "2026-01-01",
        },
    )
    for name, ctx, expect in (
        ("fires without a pay stub", {"case.stage": "verification", "documents.types": []}, True),
        (
            "quiet with a pay stub",
            {"case.stage": "verification", "documents.types": ["pay_stub"]},
            False,
        ),
    ):
        post(
            admin,
            f"/mortgage/rule-versions/{rv['id']}/tests",
            {"name": name, "context": ctx, "expect_match": expect},
        )
    post(admin, f"/mortgage/rule-versions/{rv['id']}/submit")
    post(senior, f"/mortgage/rule-versions/{rv['id']}/decision", {"approve": True, "note": "demo"})

    def upload(pages: list[list[str]], name: str) -> str:
        r = c.post(
            "/documents",
            headers={**intake, "Idempotency-Key": uuid.uuid4().hex},
            files={"file": (name, synthetic.text_pdf(pages), "application/pdf")},
        )
        r.raise_for_status()
        return str(r.json()["id"])

    # Three loans at different stages, with participants, documents, events and facts.
    specs = [
        ("application", "TX", sm.urla_pages(loan_number=f"LN-{run}-1"), "urla_1003"),
        ("verification", "CA", sm.pay_stub_pages(), "pay_stub"),
        (
            "clear_to_close",
            "FL",
            sm.closing_disclosure_pages(loan_number=f"LN-{run}-3"),
            "closing_disclosure",
        ),
    ]
    first_case = None
    for i, (stage, state, pages, dtype) in enumerate(specs, start=1):
        case = post(
            intake,
            "/mortgage/cases",
            {
                "case_number": f"LN-{run}-{i}",
                "lifecycle_stage": stage,
                "loan_purpose": "purchase",
                "property_state": state,
                "product_id": product["id"],
            },
        )
        detail = post(
            intake,
            f"/mortgage/cases/{case['id']}/participants",
            {
                "role": "borrower",
                "display_name": f"Demo Borrower {i} (synthetic)",
                "identifier_scheme": "external_customer_id",
                "identifier_value": f"{run}-cust-{i}",
            },
        )
        entity = detail["participants"][0]["entity_id"]
        doc = upload(pages, f"{dtype}.pdf")
        post(
            intake,
            f"/mortgage/cases/{case['id']}/documents",
            {"document_id": doc, "declared_type": dtype},
        )
        ev = post(
            intake,
            f"/mortgage/cases/{case['id']}/events",
            {
                "event_type": "loan.application_received",
                "valid_time": now,
                "evidence": [{"document_id": doc, "page": 1}],
            },
        )
        post(reviewer, f"/mortgage/events/{ev['id']}/verify", {"status": "verified"})
        post(
            intake,
            "/mortgage/facts",
            {
                "entity_id": entity,
                "fact_type": "employment.employer",
                "value": {"value": "Example Manufacturing Co"},
                "valid_from": "2024-03-01T00:00:00+00:00",
            },
        )
        fact = post(
            intake,
            "/mortgage/facts",
            {
                "entity_id": entity,
                "fact_type": "income.monthly_gross",
                "value": {"value": "4250.00"},
                "valid_from": "2025-01-01T00:00:00+00:00",
            },
        )
        post(
            intake,
            f"/mortgage/facts/{fact['id']}/correct",
            {"reason": "Corrected from pay stub", "value": {"value": "4300.00"}},
        )
        first_case = first_case or case["id"]
        if stage == "verification":
            post(intake, f"/mortgage/cases/{case['id']}/evaluate")  # proposes an action

    # Two reviewed pay stubs so the dataset builder has governed examples.
    for k in range(2):
        d = upload(sm.pay_stub_pages(employee=f"Demo Person {run}{k}"), "pay-stub.pdf")
        task = None
        for _ in range(60):
            items = c.get(
                "/reviews", headers=reviewer, params={"status": "active", "limit": 200}
            ).json()["items"]
            task = next((t for t in items if t["document_id"] == d), None)
            if task:
                break
            time.sleep(0.5)
        if task is None:
            print("  (worker not running: skipped review demo)")
            break
        tid = task["id"]

        def ver(task_id: str = tid) -> int:
            return int(c.get(f"/reviews/{task_id}", headers=reviewer).json()["task"]["version"])

        post(reviewer, f"/reviews/{tid}/claim", {"expected_version": ver()})
        fields = c.get(f"/reviews/{tid}", headers=reviewer).json()["results"][0]["fields"]
        for f in fields:
            if f["name"] in ("employer_name", "pay_frequency"):
                value = f["extracted_value"]
                r = c.patch(
                    f"/reviews/{tid}/fields/{f['field_id']}",
                    headers=reviewer,
                    json={"value": value, "expected_version": ver()},
                )
                r.raise_for_status()
        post(
            reviewer, f"/reviews/{tid}/decision", {"decision": "approve", "expected_version": ver()}
        )

    ds = post(admin, "/ai/datasets", {"name": f"Pay stubs {run}", "description": "Demo dataset"})
    r = c.post(
        f"/ai/datasets/{ds['id']}/versions", headers=admin, json={"document_types": ["pay_stub"]}
    )
    print("dataset version:", "built" if r.status_code == 201 else f"skipped ({r.status_code})")
    print(f"Demo data created (run {run}). Cases: LN-{run}-1..3. Open http://localhost:5173")
    _ = program, first_case


if __name__ == "__main__":
    main()
