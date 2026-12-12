"""Synthetic demo inputs for the walkthrough and curl examples.

    python -m intakeflow.demo samples DIR
        Writes fictional sample documents and a webhook body to DIR.
    python -m intakeflow.demo sign BODY_FILE --event-id ID [--format curl|json]
        Prints the HMAC headers for a webhook body, signed now with
        INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET (the secret stays in the environment).

Everything written here is fictional; see docs/guides/demo-walkthrough.md.
"""

import argparse
import base64
import json
import os
import sys
from pathlib import Path

from intakeflow import synthetic
from intakeflow import synthetic_mortgage as sm
from intakeflow.integrations import signing

SECRET_VAR = "INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET"  # noqa: S105 (a variable name)


def samples() -> dict[str, bytes]:
    clean = synthetic.claim_form_pages()
    return {
        # Complete and valid: still routed to review, because policy requires approval.
        "claim-clean.pdf": synthetic.text_pdf(clean),
        # Date of loss after the date reported: a cross-field contradiction to correct.
        "claim-date-conflict.pdf": synthetic.text_pdf(
            synthetic.claim_form_pages(
                claim_reference="CLM-2026-004822",
                incident_date="2026-09-20",
                date_reported="2026-09-16",
            )
        ),
        # Two different claimant names: the extractor lowers its confidence and reports the
        # conflict, so a reviewer must confirm the value before approval.
        "claim-low-confidence.pdf": synthetic.text_pdf(_conflicting_claimant()),
        # A scanned claim form: text comes from the fixture OCR adapter.
        "claim-scanned.png": synthetic.scanned_png(
            [line for page in synthetic.claim_form_pages("CLM-2026-004823") for line in page]
        ),
        # A package: claim form plus a repair invoice in one PDF.
        "claim-package.pdf": synthetic.text_pdf(
            synthetic.claim_form_pages("CLM-2026-004824")
            + synthetic.repair_invoice_pages(claim_reference="CLM-2026-004824")
        ),
        # Mortgage documents (synthetic).
        "mortgage-urla-1003.pdf": synthetic.text_pdf(sm.urla_pages()),
        "mortgage-pay-stub.pdf": synthetic.text_pdf(sm.pay_stub_pages()),
        "mortgage-w2.pdf": synthetic.text_pdf(sm.w2_pages()),
        "mortgage-bank-statement.pdf": synthetic.text_pdf(sm.bank_statement_pages()),
        "mortgage-closing-disclosure.pdf": synthetic.text_pdf(sm.closing_disclosure_pages()),
        "webhook-claim.json": webhook_body(
            "evt_demo_0001",
            synthetic.text_pdf(synthetic.claim_form_pages("CLM-2026-004825")),
            "CLM-2026-004825",
        ),
    }


def _conflicting_claimant() -> list[list[str]]:
    pages = synthetic.claim_form_pages("CLM-2026-004826")
    pages[0].insert(7, "Insured Name: Another Person")
    return pages


def webhook_body(event_id: str, pdf: bytes, claim_reference: str) -> bytes:
    return json.dumps(
        {
            "event_id": event_id,
            "event_type": "claim.document_submitted",
            "occurred_at": "2026-10-26T12:00:00Z",
            "data": {
                "claim_reference": claim_reference,
                "document": {
                    "filename": f"{claim_reference}.pdf",
                    "content_type": "application/pdf",
                    "content_base64": base64.b64encode(pdf).decode(),
                },
            },
        }
    ).encode()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m intakeflow.demo")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_samples = sub.add_parser("samples", help="write synthetic sample files")
    p_samples.add_argument("dir", type=Path)
    p_sign = sub.add_parser("sign", help="print webhook signature headers for a body file")
    p_sign.add_argument("body", type=Path)
    p_sign.add_argument("--event-id", required=True)
    p_sign.add_argument("--format", choices=["curl", "json"], default="curl")
    args = parser.parse_args(argv)

    if args.cmd == "samples":
        args.dir.mkdir(parents=True, exist_ok=True)
        for name, content in samples().items():
            (args.dir / name).write_bytes(content)
            print(args.dir / name)
        return 0

    secret = os.environ.get(SECRET_VAR)
    if not secret:
        print(f"{SECRET_VAR} is not set", file=sys.stderr)
        return 2
    headers = signing.headers(secret, args.body.read_bytes(), args.event_id)
    if args.format == "json":
        print(json.dumps(headers))
    else:
        print(" ".join(f"-H '{k}: {v}'" for k, v in headers.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
