"""Small synthetic page texts for unit tests (all values fictional)."""

from intakeflow.classification.models import PageInput


def j(*lines: str) -> str:
    return "\n".join(lines) + "\n"


def invoice(
    num: str = "INV-10042",
    page: int = 1,
    total: int = 1,
    *,
    total_due: bool = True,
    vendor: str = "Sample Auto Body LLC (synthetic)",
    extra: tuple[str, ...] = (),
) -> str:
    lines = [
        "INVOICE",
        f"Vendor: {vendor}",
        f"Invoice Number: {num}",
        "Invoice Date: 2026-09-20",
        "Claim Ref: CLM-2026-004821",
        "Bill To: Northwind Mutual (synthetic)",
        "Line Items",
        "Rear bumper 640.00",
        *extra,
    ]
    if total_due:
        lines += ["Subtotal: 640.00", "Total Due: 691.20"]
    lines.append(f"Page {page} of {total}")
    return j(*lines)


def estimate(num: str = "EST-5521", *, extra: tuple[str, ...] = ()) -> str:
    return j(
        "REPAIR ESTIMATE",
        "Vendor: Sample Auto Body LLC (synthetic)",
        f"Estimate Number: {num}",
        "Estimate Date: 2026-09-16",
        "Labor: 2.0 hours",
        "Parts: clip set",
        *extra,
        "Estimate Total: 210.00",
        "This is an estimate, not an invoice.",
        "Page 1 of 1",
    )


def police(report: str = "RPT-2026-118", page: int = 1, total: int = 1, *, end: bool = True) -> str:
    lines = [
        "CITY OF SAMPLETON POLICE DEPARTMENT (synthetic)",
        "INCIDENT REPORT",
        f"Report Number: {report}",
        "Agency: Sampleton PD",
        "Reporting Officer: Officer Sample 0000",
        "Narrative",
        "Vehicles were moved to the shoulder.",
    ]
    if end:
        lines.append("END OF REPORT")
    lines.append(f"Page {page} of {total}")
    return j(*lines)


def look_alike() -> str:
    return j(
        "INVOICE / ESTIMATE",
        "Invoice Number: INV-10063",
        "Estimate Number: EST-5531",
        "Labor: 2.0 hours",
        "Parts: clip set",
        "Subtotal: 210.00",
    )


UNKNOWN_PAGE = j(
    "STATEMENT OF MEDICAL SERVICES",
    "Sampleton Clinic (synthetic)",
    "Patient Account: PA-555-0101",
    "Total Charges: 120.00",
)


def pages_from(*texts: str) -> list[PageInput]:
    return [PageInput(source_page_number=n, text=t) for n, t in enumerate(texts, start=1)]
