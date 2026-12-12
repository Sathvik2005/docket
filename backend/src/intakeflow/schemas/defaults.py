"""Default extraction schemas for the synthetic insurance-claims scenario.

Seeded as active version 1 per demo tenant. All formats are fictional.
"""

from typing import Any

CLAIM_REF = r"CLM-\d{4}-\d{6}"
POLICY_REF = r"POL-[A-Z]{2}-\d{6}"
CURRENCIES = ["USD", "EUR", "GBP", "CAD"]

DEFAULT_SCHEMAS: list[dict[str, Any]] = [
    {
        "document_type": "claim_form",
        "description": "First notice of loss / claim form submitted by a broker",
        "fields": [
            {
                "name": "claim_reference",
                "label": "Claim Reference",
                "type": "reference",
                "required": True,
                "critical": True,
                "pattern": CLAIM_REF,
                "labels": ["Claim Reference", "Claim Ref", "Claim No", "Claim Number"],
            },
            {
                "name": "policy_reference",
                "label": "Policy Number",
                "type": "reference",
                "required": True,
                "critical": True,
                "pattern": POLICY_REF,
                "labels": ["Policy Number", "Policy No", "Policy Reference"],
            },
            {
                "name": "claimant_name",
                "label": "Claimant Name",
                "type": "name",
                "required": True,
                "min_length": 2,
                "max_length": 200,
                "labels": ["Claimant Name", "Name of Claimant", "Insured Name"],
            },
            {
                "name": "incident_date",
                "label": "Date of Incident",
                "type": "date",
                "required": True,
                "critical": True,
                "labels": ["Date of Incident", "Incident Date", "Date of Loss"],
            },
            {
                "name": "date_reported",
                "label": "Date Reported",
                "type": "date",
                "labels": ["Date Reported", "Report Date"],
            },
            {
                "name": "loss_type",
                "label": "Type of Loss",
                "type": "enum",
                "required": True,
                "allowed_values": ["auto", "property", "theft", "liability"],
                "labels": ["Type of Loss", "Loss Type"],
            },
            {
                "name": "claim_amount",
                "label": "Amount Claimed",
                "type": "money",
                "required": True,
                "critical": True,
                "min_value": "0.01",
                "max_value": "10000000",
                "labels": ["Amount Claimed", "Claim Amount", "Total Claimed"],
            },
            {
                "name": "currency",
                "label": "Currency",
                "type": "currency",
                "required": True,
                "allowed_values": CURRENCIES,
                "labels": ["Currency"],
            },
            {
                "name": "police_report_number",
                "label": "Police Report Number",
                "type": "reference",
                "labels": ["Police Report Number", "Police Report No"],
            },
        ],
        "cross_field_rules": [
            {
                "id": "incident_before_report",
                "kind": "compare",
                "left": "incident_date",
                "op": "le",
                "right": "date_reported",
                "message": "Date of incident is after the date it was reported",
            },
            {
                "id": "theft_needs_police_report",
                "kind": "required_if",
                "field": "police_report_number",
                "when_field": "loss_type",
                "when_values": ["theft"],
                "message": "Theft claims need a police report number",
            },
        ],
        "business_rules": [
            {
                "id": "claim_amount_limit",
                "kind": "max_amount",
                "field": "claim_amount",
                "currency_field": "currency",
                "limits": {"USD": "250000", "EUR": "230000", "GBP": "200000", "*": "250000"},
                "message": "Amount claimed exceeds the straight-through limit for this workflow",
            },
            {
                "id": "incident_recent",
                "kind": "date_window",
                "field": "incident_date",
                "max_age_days": 365,
                "max_future_days": 0,
                "message": "Date of incident must be within the last 365 days, not in the future",
            },
        ],
        "review_policy": {
            "default_threshold": 0.85,
            "require_human_approval": True,
            "reason_required_fields": ["claim_amount", "policy_reference"],
        },
    },
    {
        "document_type": "repair_invoice",
        "description": "Invoice from a repair vendor",
        "fields": [
            {
                "name": "invoice_number",
                "label": "Invoice Number",
                "type": "reference",
                "required": True,
                "labels": ["Invoice Number", "Invoice No", "Invoice #"],
            },
            {
                "name": "vendor_name",
                "label": "Vendor",
                "type": "name",
                "required": True,
                "labels": ["Vendor", "From", "Supplier"],
            },
            {
                "name": "invoice_date",
                "label": "Invoice Date",
                "type": "date",
                "required": True,
                "labels": ["Invoice Date", "Date"],
            },
            {
                "name": "claim_reference",
                "label": "Claim Reference",
                "type": "reference",
                "pattern": CLAIM_REF,
                "labels": ["Claim Reference", "Claim Ref", "Your Ref"],
            },
            {
                "name": "total_due",
                "label": "Total Due",
                "type": "money",
                "required": True,
                "min_value": "0.01",
                "labels": ["Total Due", "Amount Due", "Total"],
            },
            {
                "name": "currency",
                "label": "Currency",
                "type": "currency",
                "allowed_values": CURRENCIES,
                "labels": ["Currency"],
            },
        ],
        "business_rules": [
            {
                "id": "invoice_recent",
                "kind": "date_window",
                "field": "invoice_date",
                "max_age_days": 400,
                "max_future_days": 0,
                "message": "Invoice date must be within the last 400 days and not in the future",
            },
        ],
        "review_policy": {"default_threshold": 0.8, "require_human_approval": False},
    },
    {
        "document_type": "repair_estimate",
        "description": "Estimate from a repair vendor (not a bill)",
        "fields": [
            {
                "name": "estimate_number",
                "label": "Estimate Number",
                "type": "reference",
                "required": True,
                "labels": ["Estimate Number", "Estimate No", "Quote Number"],
            },
            {
                "name": "vendor_name",
                "label": "Vendor",
                "type": "name",
                "required": True,
                "labels": ["Vendor", "From"],
            },
            {
                "name": "estimate_date",
                "label": "Estimate Date",
                "type": "date",
                "labels": ["Estimate Date", "Date"],
            },
            {
                "name": "estimated_total",
                "label": "Estimated Total",
                "type": "money",
                "required": True,
                "min_value": "0.01",
                "labels": ["Estimated Total", "Estimate Total"],
            },
        ],
        "review_policy": {"default_threshold": 0.8, "require_human_approval": False},
    },
    {
        "document_type": "police_report",
        "description": "Police incident report (synthetic)",
        "fields": [
            {
                "name": "report_number",
                "label": "Report Number",
                "type": "reference",
                "required": True,
                "labels": ["Report Number", "Report No", "Case Number"],
            },
            {
                "name": "report_date",
                "label": "Report Date",
                "type": "date",
                "required": True,
                "labels": ["Report Date", "Date of Report"],
            },
            {
                "name": "agency",
                "label": "Agency",
                "type": "name",
                "labels": ["Agency", "Department"],
            },
        ],
        "review_policy": {"default_threshold": 0.85, "require_human_approval": False},
    },
    {
        "document_type": "supporting_evidence",
        "description": "Photo sheets and other supporting evidence",
        "fields": [
            {
                "name": "claim_reference",
                "label": "Claim Reference",
                "type": "reference",
                "pattern": CLAIM_REF,
                "labels": ["Claim Reference", "Claim Ref"],
            },
            {
                "name": "description",
                "label": "Description",
                "type": "string",
                "max_length": 2000,
                "labels": ["Description", "Caption"],
            },
        ],
        "review_policy": {"default_threshold": 0.7, "require_human_approval": False},
    },
    {
        "document_type": "identity_placeholder",
        "description": "Placeholder identity document with synthetic data only",
        "fields": [
            {
                "name": "full_name",
                "label": "Full Name",
                "type": "name",
                "required": True,
                "labels": ["Full Name", "Name"],
            },
            {
                "name": "document_number",
                "label": "Document Number",
                "type": "reference",
                "required": True,
                "pattern": r"SYN-[A-Z0-9]{8}",
                "labels": ["Document Number", "ID Number"],
            },
            {
                "name": "expiry_date",
                "label": "Expiry Date",
                "type": "date",
                "labels": ["Expiry Date", "Expires"],
            },
        ],
        "review_policy": {"default_threshold": 0.9, "require_human_approval": True},
    },
]
