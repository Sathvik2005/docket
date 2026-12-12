"""Text providers: turn stored bytes into per-page lines with positions.

Both local adapters are deterministic and offline:

- `PdfTextLayer` reads the embedded text layer with pypdf. Line boxes are
  approximated from text positions and font size (good enough to point a
  reviewer at a region, not for pixel-exact overlays). A page without a text
  layer is reported `unreadable` with reason `no_text_layer`: there is no OCR
  engine offline, and the page is never guessed.
- `FixtureImageOcr` stands in for OCR on images. It reads text the fixture
  generator embedded in the image metadata (PNG `tEXt`, JPEG comment, TIFF
  ImageDescription). Its confidences are synthetic. Images without that
  metadata are `unreadable`.

A real OCR provider would implement the same `TextProvider` protocol.
"""

import io
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from PIL import Image
from pypdf import PdfReader
from pypdf.errors import PdfReadError

OCR_TEXT_KEY = "intakeflow:ocr"


@dataclass(frozen=True)
class Line:
    text: str
    # normalized (0..1, origin top-left): x0, y0, x1, y1; None when unknown
    bbox: tuple[float, float, float, float] | None


@dataclass
class PageText:
    page: int  # 1-based source page number
    lines: list[Line]
    state: str = "ok"  # ok | blank | unreadable
    reason: str | None = None
    method: str = "text_layer"  # text_layer | fixture_ocr

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


@dataclass
class TextResult:
    pages: list[PageText]
    provider: str
    provider_version: str
    usage: dict[str, Any] = field(default_factory=dict)


class TextProvider(Protocol):
    name: str
    version: str

    def read(self, data: bytes) -> TextResult: ...


class ProviderError(Exception):
    """The input cannot be read at all (as opposed to one unreadable page)."""


class ProviderUnavailable(Exception):
    """A timeout or outage of a (hosted) provider: worth retrying within policy."""


def _clamp(v: float) -> float:
    return min(1.0, max(0.0, v))


class PdfTextLayer:
    name = "pdf_text_layer"
    version = "pdf-text-layer-1.0"

    def read(self, data: bytes) -> TextResult:
        try:
            reader = PdfReader(io.BytesIO(data))
        except (PdfReadError, ValueError) as exc:
            raise ProviderError("pdf could not be parsed") from exc
        pages: list[PageText] = []
        for number, page in enumerate(reader.pages, start=1):
            width = float(page.mediabox.width) or 1.0
            height = float(page.mediabox.height) or 1.0
            fragments: list[tuple[float, float, float, str]] = []

            def visit(
                text: str,
                cm: Sequence[float],
                tm: Sequence[float],
                font_dict: Any,
                font_size: float,
                fragments: list[tuple[float, float, float, str]] = fragments,
            ) -> None:
                if text.strip():
                    scale = abs(float(tm[3])) or 1.0
                    x = float(tm[4]) * float(cm[0]) + float(cm[4])
                    y = float(tm[5]) * float(cm[3]) + float(cm[5])
                    fragments.append((y, x, float(font_size) * scale, text.strip()))

            try:
                page.extract_text(visitor_text=visit)
            except Exception:  # a broken content stream affects this page only
                pages.append(PageText(number, [], "unreadable", "content_stream_error"))
                continue
            if not fragments:
                pages.append(PageText(number, [], "unreadable", "no_text_layer"))
                continue
            lines: list[Line] = []
            for y, x, size, text in sorted(fragments, key=lambda f: (-round(f[0], 1), f[1])):
                if lines and lines[-1].bbox and abs((1 - lines[-1].bbox[3]) * height - y) < 1:
                    prev = lines[-1]
                    assert prev.bbox is not None
                    x1 = _clamp((x + 0.5 * size * len(text)) / width)
                    lines[-1] = Line(
                        f"{prev.text} {text}", (prev.bbox[0], prev.bbox[1], x1, prev.bbox[3])
                    )
                    continue
                bbox = (
                    _clamp(x / width),
                    _clamp(1 - (y + size) / height),
                    _clamp((x + 0.5 * size * len(text)) / width),
                    _clamp(1 - y / height),
                )
                lines.append(Line(text, bbox))
            pages.append(PageText(number, lines))
        return TextResult(pages, self.name, self.version, {"pages": len(pages)})


class FixtureImageOcr:
    name = "fixture_image_ocr"
    version = "fixture-ocr-1.0"

    def read(self, data: bytes) -> TextResult:
        try:
            img = Image.open(io.BytesIO(data))
        except Exception as exc:
            raise ProviderError("image could not be opened") from exc
        pages: list[PageText] = []
        frames = getattr(img, "n_frames", 1)
        for index in range(frames):
            img.seek(index)
            text = _embedded_text(img)
            if text is None:
                pages.append(PageText(index + 1, [], "unreadable", "no_ocr_text", "fixture_ocr"))
                continue
            raw_lines = [ln for ln in text.splitlines() if ln.strip()]
            if not raw_lines:
                pages.append(PageText(index + 1, [], "blank", None, "fixture_ocr"))
                continue
            n = len(raw_lines)
            lines = [
                Line(ln.strip(), (0.05, i / n, 0.95, (i + 1) / n)) for i, ln in enumerate(raw_lines)
            ]
            pages.append(PageText(index + 1, lines, method="fixture_ocr"))
        return TextResult(
            pages, self.name, self.version, {"pages": len(pages), "confidence": "synthetic"}
        )


def _embedded_text(img: Image.Image) -> str | None:
    info: dict[Any, Any] = dict(img.info)
    value = info.get(OCR_TEXT_KEY) or info.get("comment")
    if value is None and img.format == "TIFF":
        value = getattr(img, "tag_v2", {}).get(270)  # ImageDescription of the current frame
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str) and value.startswith(OCR_TEXT_KEY + "\n"):
        value = value[len(OCR_TEXT_KEY) + 1 :]
    elif isinstance(value, str) and img.format != "PNG":
        return None  # a comment that the fixture generator did not write
    return value if isinstance(value, str) else None


def provider_for(mime_type: str) -> TextProvider:
    from intakeflow.core.config import get_settings
    from intakeflow.providers import ocr

    s = get_settings()
    engine = s.ocr_engine
    if engine == "auto":
        engine = "tesseract" if ocr.find_tesseract(s.tesseract_cmd) else "fixture"
    if engine == "tesseract":
        engine_ocr = ocr.TesseractOcr(s.tesseract_cmd, timeout_s=s.ocr_timeout_s)
        if mime_type == "application/pdf":
            return ocr.PdfWithOcrFallback(engine_ocr)
        return engine_ocr
    if mime_type == "application/pdf":
        return PdfTextLayer()
    return FixtureImageOcr()
