import pytest

from intakeflow.core.errors import AppError
from intakeflow.documents.validation import sanitize_filename, validate_upload

from . import fixtures

LIMITS = {"max_bytes": 1_000_000, "max_pdf_pages": 5, "max_image_pixels": 10_000_000}


def _err(data: bytes, name: str, mime: str | None = None, **limits: int) -> AppError:
    with pytest.raises(AppError) as exc:
        validate_upload(data, name, mime, **{**LIMITS, **limits})
    return exc.value


@pytest.mark.parametrize(
    ("data", "name", "mime", "expected_mime", "pages"),
    [
        (fixtures.pdf(2), "claim.pdf", "application/pdf", "application/pdf", 2),
        (fixtures.png(), "photo.PNG", "image/png", "image/png", 1),
        (fixtures.jpeg(), "photo.jpg", "image/jpeg", "image/jpeg", 1),
        (fixtures.tiff(), "scan.tiff", "image/tiff", "image/tiff", 1),
        (fixtures.pdf(), "claim.pdf", "application/octet-stream", "application/pdf", 1),
        (fixtures.pdf(), "claim.pdf", None, "application/pdf", 1),
    ],
)
def test_valid_uploads(
    data: bytes, name: str, mime: str | None, expected_mime: str, pages: int
) -> None:
    v = validate_upload(data, name, mime, **LIMITS)
    assert v.mime_type == expected_mime and v.page_count == pages
    assert len(v.sha256) == 64 and v.size_bytes == len(data)


def test_empty_file() -> None:
    assert _err(b"", "a.pdf").code == "empty_file"


def test_oversized_file() -> None:
    e = _err(fixtures.pdf(), "a.pdf", max_bytes=100)
    assert (e.status, e.code) == (413, "payload_too_large")


@pytest.mark.parametrize("name", ["a.docx", "a.exe", "a.html", "noextension", "a.pdf.exe"])
def test_unsupported_extensions(name: str) -> None:
    assert _err(fixtures.pdf(), name).status == 415


def test_signature_must_match_extension() -> None:
    e = _err(fixtures.png(), "looks-like.pdf", "application/pdf")
    assert (e.status, e.code) == (415, "content_mismatch")


def test_declared_mime_must_match() -> None:
    assert _err(fixtures.pdf(), "a.pdf", "text/html").status == 415


def test_unknown_signature() -> None:
    assert _err(b"<html><script>alert(1)</script>", "a.pdf").code == "unsupported_media_type"


@pytest.mark.parametrize(
    "data",
    [b"%PDF-1.7\n%garbage without objects", b"%PDF-" + b"\x00" * 50],
)
def test_corrupt_pdf(data: bytes) -> None:
    e = _err(data, "broken.pdf")
    assert (e.status, e.code) == (422, "corrupt_document")


def test_truncated_png() -> None:
    data = fixtures.png()
    assert _err(data[: len(data) // 2], "cut.png").code == "corrupt_document"


def test_encrypted_pdf() -> None:
    assert _err(fixtures.pdf(encrypt=True), "locked.pdf").code == "encrypted_document"


def test_too_many_pages() -> None:
    e = _err(fixtures.pdf(6), "long.pdf")
    assert (e.status, e.code) == (413, "too_many_pages")


def test_image_pixel_limit() -> None:
    e = _err(fixtures.image("PNG", size=(200, 200)), "big.png", max_image_pixels=1000)
    assert (e.status, e.code) == (413, "image_too_large")


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("../../etc/passwd.pdf", "passwd.pdf"),
        ("C:\\Users\\x\\claim form.pdf", "claim form.pdf"),
        ('evil"; rm -rf.pdf', "evil_ rm -rf.pdf"),
        ("", "upload"),
        (None, "upload"),
    ],
)
def test_filename_sanitization(raw: str | None, clean: str) -> None:
    assert sanitize_filename(raw) == clean
