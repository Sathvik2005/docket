"""Synthetic document generator for tests, demos and evaluation.

Builds text-layer PDFs and images with embedded fixture OCR text from lists
of page lines. Everything it produces is fictional.
"""

import io
from collections.abc import Sequence

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from intakeflow.providers.text import OCR_TEXT_KEY

PAGE_W, PAGE_H = 612, 792
FONT_SIZE = 10
LEADING = 14
MARGIN = 54


def _pdf_escape(text: str) -> str:
    ascii_text = text.encode("ascii", "replace").decode("ascii")
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def text_pdf(pages: Sequence[Sequence[str]]) -> bytes:
    """A minimal, valid PDF with one Helvetica text line per entry. Empty pages have no text."""
    objects: list[bytes] = []
    n = len(pages)
    # 1: catalog, 2: pages, 3: font, then (page, content) pairs
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, lines in enumerate(pages):
        ops = []
        y = PAGE_H - MARGIN
        for line in lines:
            ops.append(f"BT /F1 {FONT_SIZE} Tf {MARGIN} {y} Td ({_pdf_escape(line)}) Tj ET")
            y -= LEADING
        stream = "\n".join(ops).encode()
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>"
            ).encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()


def scanned_png(lines: Sequence[str], size: tuple[int, int] = (200, 260)) -> bytes:
    """A blank image carrying fixture OCR text in a PNG tEXt chunk."""
    meta = PngInfo()
    meta.add_text(OCR_TEXT_KEY, "\n".join(lines))
    buf = io.BytesIO()
    Image.new("RGB", size, "white").save(buf, format="PNG", pnginfo=meta)
    return buf.getvalue()


def scanned_tiff(pages: Sequence[Sequence[str]], size: tuple[int, int] = (200, 260)) -> bytes:
    """A multi-page TIFF; each frame's ImageDescription carries its fixture OCR text."""
    frames = []
    for lines in pages:
        img = Image.new("RGB", size, "white")
        # Pillow writes each appended frame with its own encoderinfo.
        img.encoderinfo = {"description": OCR_TEXT_KEY + "\n" + "\n".join(lines)}
        frames.append(img)
    buf = io.BytesIO()
    frames[0].save(
        buf, format="TIFF", save_all=True, append_images=frames[1:], **frames[0].encoderinfo
    )
    return buf.getvalue()


# --------------------------------------------------------------------------- templates


def claim_form_pages(
    claim_reference: str = "CLM-2026-004821",
    policy_reference: str = "POL-NW-123456",
    claimant_name: str = "Sample Claimant",
    incident_date: str = "2026-09-14",
    date_reported: str = "2026-09-16",
    loss_type: str = "auto",
    claim_amount: str = "1,274.40",
    currency: str = "USD",
    police_report_number: str | None = None,
) -> list[list[str]]:
    p1 = [
        "NORTHWIND MUTUAL INSURANCE (synthetic)",
        "PROPERTY AND AUTO CLAIM FORM",
        "Form NWM-CF-100 Rev. 2026-01",
        f"Claim Reference: {claim_reference}",
        f"Policy Number: {policy_reference}",
        "Section 1 - Claimant Information",
        f"Claimant Name: {claimant_name}",
        "Section 2 - Policy Details",
        "Coverage: Auto collision",
        "Page 1 of 2",
    ]
    p2 = [
        "NORTHWIND MUTUAL INSURANCE (synthetic)",
        "Form NWM-CF-100 Rev. 2026-01",
        f"Claim Reference: {claim_reference}",
        "Section 3 - Loss Description",
        f"Date of Loss: {incident_date}",
        f"Date Reported: {date_reported}",
        f"Type of Loss: {loss_type}",
        f"Amount Claimed: {claim_amount}",
        f"Currency: {currency}",
    ]
    if police_report_number:
        p2.append(f"Police Report Number: {police_report_number}")
    p2 += [
        "Section 4 - Declaration and Signature",
        "I declare the information above is true.",
        "Signature: /s/ Sample Claimant",
        "END OF FORM",
        "Page 2 of 2",
    ]
    return [p1, p2]


def repair_invoice_pages(
    invoice_number: str = "INV-10066",
    vendor_name: str = "Sample Auto Body LLC",
    invoice_date: str = "2026-09-20",
    claim_reference: str = "CLM-2026-004821",
    total_due: str = "1,274.40",
    currency: str = "USD",
) -> list[list[str]]:
    return [
        [
            "INVOICE",
            f"Vendor: {vendor_name}",
            f"Invoice Number: {invoice_number}",
            f"Invoice Date: {invoice_date}",
            f"Claim Ref: {claim_reference}",
            "Bill To: Northwind Mutual Insurance (synthetic)",
            "Line Items",
            "Rear bumper replacement 640.00",
            "Paint and refinish 540.00",
            "Subtotal: 1,180.00",
            "Tax: 94.40",
            f"Total Due: {total_due}",
            f"Currency: {currency}",
            "Page 1 of 1",
        ]
    ]
