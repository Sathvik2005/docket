"""Upload validation at the system boundary.

Order matters: cheap checks (size, extension, signature) run before any
parser touches the bytes, and parsers run with explicit limits.
"""

import hashlib
import io
import re
import unicodedata
import warnings
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from intakeflow.core.errors import AppError

# extension -> (canonical MIME, accepted declared MIME types)
FORMATS: dict[str, tuple[str, frozenset[str]]] = {
    "pdf": ("application/pdf", frozenset({"application/pdf"})),
    "png": ("image/png", frozenset({"image/png"})),
    "jpg": ("image/jpeg", frozenset({"image/jpeg", "image/jpg", "image/pjpeg"})),
    "jpeg": ("image/jpeg", frozenset({"image/jpeg", "image/jpg", "image/pjpeg"})),
    "tif": ("image/tiff", frozenset({"image/tiff"})),
    "tiff": ("image/tiff", frozenset({"image/tiff"})),
}
# Browsers often send this when they don't know; the signature decides then.
GENERIC_MIME = frozenset({"application/octet-stream", ""})

SIGNATURES: list[tuple[bytes, str]] = [
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
]


@dataclass(frozen=True)
class ValidatedUpload:
    data: bytes
    sha256: str
    size_bytes: int
    mime_type: str
    declared_mime_type: str | None
    filename: str
    page_count: int


def _reject(status: int, code: str, title: str, detail: str | None = None) -> AppError:
    return AppError(status, code, title, detail)


def sanitize_filename(name: str | None) -> str:
    name = unicodedata.normalize("NFKC", (name or "").replace("\\", "/").split("/")[-1])
    name = re.sub(r"[^\w.\- ()]+", "_", name).strip(" .")
    return (name or "upload")[:200]


def sniff(data: bytes) -> str | None:
    for magic, mime in SIGNATURES:
        if data.startswith(magic):
            return mime
    return None


def _pdf_pages(data: bytes, max_pages: int) -> int:
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise _reject(422, "encrypted_document", "Encrypted PDFs are not supported")
        pages = len(reader.pages)
    except AppError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as exc:
        raise _reject(422, "corrupt_document", "The PDF could not be read") from exc
    except RecursionError as exc:
        raise _reject(422, "corrupt_document", "The PDF could not be read") from exc
    if pages == 0:
        raise _reject(422, "corrupt_document", "The PDF has no pages")
    if pages > max_pages:
        raise _reject(413, "too_many_pages", "Document has too many pages", f"limit {max_pages}")
    return pages


def _image_frames(data: bytes, max_pixels: int) -> int:
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(io.BytesIO(data)) as img:
                if img.width * img.height > max_pixels:
                    raise _reject(413, "image_too_large", "Image dimensions are too large")
                frames = getattr(img, "n_frames", 1)
                img.verify()
        except AppError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise _reject(413, "image_too_large", "Image dimensions are too large") from exc
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
            raise _reject(422, "corrupt_document", "The image could not be read") from exc
    return int(frames)


def validate_upload(
    data: bytes,
    filename: str | None,
    declared_mime: str | None,
    *,
    max_bytes: int,
    max_pdf_pages: int,
    max_image_pixels: int,
) -> ValidatedUpload:
    if len(data) == 0:
        raise _reject(422, "empty_file", "The uploaded file is empty")
    if len(data) > max_bytes:
        raise _reject(413, "payload_too_large", "File is too large", f"limit {max_bytes} bytes")

    clean_name = sanitize_filename(filename)
    ext = clean_name.rsplit(".", 1)[-1].lower() if "." in clean_name else ""
    if ext not in FORMATS:
        raise _reject(
            415, "unsupported_media_type", "Unsupported file type", "accepted: PDF, PNG, JPEG, TIFF"
        )
    canonical, accepted_declared = FORMATS[ext]
    declared = (declared_mime or "").split(";")[0].strip().lower()
    if declared not in accepted_declared and declared not in GENERIC_MIME:
        raise _reject(415, "unsupported_media_type", "Declared content type does not match file")

    detected = sniff(data)
    if detected is None:
        raise _reject(415, "unsupported_media_type", "File content is not a supported format")
    if detected != canonical:
        raise _reject(415, "content_mismatch", "File content does not match its extension")

    pages = (
        _pdf_pages(data, max_pdf_pages)
        if detected == "application/pdf"
        else _image_frames(data, max_image_pixels)
    )
    return ValidatedUpload(
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        mime_type=detected,
        declared_mime_type=declared or None,
        filename=clean_name,
        page_count=pages,
    )
