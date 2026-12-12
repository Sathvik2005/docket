"""Real OCR (Tesseract CLI) and a scanned-PDF fallback.

- `TesseractOcr` reads images (every frame of a multi-page TIFF) and returns lines with normalized
  boxes. Word confidences are averaged per page and reported in usage, never per value.
- `PdfWithOcrFallback` uses the embedded text layer first and rasterizes only the pages that have
  none (scanned pages) so a page is OCR'd only when needed. Method is recorded per page.

Both run the engine as a subprocess with a hard timeout. A missing engine is a permanent error
(configuration), a timeout is transient (retry within policy). No document text is logged.
"""

import io
import os
import shutil
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from docket.providers.text import (
    Line,
    PageText,
    PdfTextLayer,
    ProviderError,
    ProviderUnavailable,
    TextResult,
)

_WINDOWS_DEFAULT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
RENDER_DPI = 200


def find_tesseract(configured: str | None = None) -> str | None:
    """An explicitly configured command must resolve; otherwise search PATH, then the default."""
    if configured:
        return configured if Path(configured).exists() else shutil.which(configured)
    return shutil.which("tesseract") or (
        _WINDOWS_DEFAULT if Path(_WINDOWS_DEFAULT).exists() else None
    )


class TesseractOcr:
    name = "tesseract_ocr"

    def __init__(self, cmd: str | None = None, lang: str = "eng", timeout_s: float = 60) -> None:
        resolved = find_tesseract(cmd)
        if resolved is None:
            raise ProviderError("tesseract is not installed or not found")
        self.cmd, self.lang, self.timeout_s = resolved, lang, timeout_s
        self.version = f"tesseract-{self._engine_version()}"

    def _engine_version(self) -> str:
        try:
            out = subprocess.run(  # noqa: S603
                [self.cmd, "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProviderError("tesseract could not be started") from exc
        first = (out.stdout or out.stderr).splitlines()[:1]
        return first[0].split()[-1] if first else "unknown"

    def ocr_image(self, img: Image.Image, page: int) -> tuple[PageText, float | None]:
        """OCR one image. Returns the page and the mean word confidence (0..1)."""
        rgb = img.convert("RGB")
        width, height = rgb.size
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "page.png")
            rgb.save(path)
            try:
                proc = subprocess.run(  # noqa: S603
                    [self.cmd, path, "stdout", "-l", self.lang, "--psm", "6", "tsv"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout_s,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ProviderUnavailable("ocr timed out") from exc
            except OSError as exc:
                raise ProviderError("tesseract could not be started") from exc
        if proc.returncode != 0:
            return PageText(page, [], "unreadable", "ocr_failed", "tesseract"), None
        return _parse_tsv(proc.stdout, page, width, height)

    def read(self, data: bytes) -> TextResult:
        try:
            img = Image.open(io.BytesIO(data))
        except Exception as exc:
            raise ProviderError("image could not be opened") from exc
        pages: list[PageText] = []
        confs: list[float] = []
        for index in range(getattr(img, "n_frames", 1)):
            img.seek(index)
            page, conf = self.ocr_image(img.copy(), index + 1)
            pages.append(page)
            if conf is not None:
                confs.append(conf)
        return TextResult(pages, self.name, self.version, _usage(pages, confs))


def _usage(pages: list[PageText], confs: list[float]) -> dict[str, object]:
    out: dict[str, object] = {"pages": len(pages)}
    if confs:
        out["mean_confidence"] = round(sum(confs) / len(confs), 3)
    return out


def _parse_tsv(tsv: str, page: int, width: int, height: int) -> tuple[PageText, float | None]:
    words: dict[tuple[int, int, int], list[tuple[int, int, int, int, str]]] = defaultdict(list)
    confs: list[float] = []
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or not cols[11].strip():
            continue
        try:
            conf = float(cols[10])
            left, top, w, h = (int(cols[i]) for i in range(6, 10))
            key = (int(cols[2]), int(cols[3]), int(cols[4]))
        except ValueError:
            continue
        if conf < 0:
            continue
        confs.append(conf / 100)
        words[key].append((left, top, left + w, top + h, cols[11].strip()))
    if not words:
        return PageText(page, [], "blank", None, "tesseract"), None
    lines: list[Line] = []
    for key in sorted(words):
        ws = sorted(words[key])
        x0, y0 = min(x[0] for x in ws), min(x[1] for x in ws)
        x1, y1 = max(x[2] for x in ws), max(x[3] for x in ws)
        box = (x0 / width, y0 / height, x1 / width, y1 / height)
        lines.append(Line(" ".join(x[4] for x in ws), tuple(min(1.0, max(0.0, v)) for v in box)))  # type: ignore[arg-type]
    lines.sort(key=lambda ln: (ln.bbox[1] if ln.bbox else 0, ln.bbox[0] if ln.bbox else 0))
    return PageText(page, lines, method="tesseract"), sum(confs) / len(confs)


class PdfWithOcrFallback:
    """Text layer first; OCR only the pages that have no text layer."""

    name = "pdf_text_layer+tesseract"

    def __init__(self, ocr: TesseractOcr) -> None:
        self.ocr = ocr
        self.version = f"pdf-text-layer-1.0+{ocr.version}"
        self._layer = PdfTextLayer()

    def read(self, data: bytes) -> TextResult:
        result = self._layer.read(data)
        needs = [p for p in result.pages if p.state == "unreadable" and p.reason == "no_text_layer"]
        if not needs:
            return TextResult(result.pages, self.name, self.version, result.usage)
        try:
            doc = pdfium.PdfDocument(data)
        except Exception as exc:
            raise ProviderError("pdf could not be rendered") from exc
        confs: list[float] = []
        by_number = {p.page: p for p in result.pages}
        try:
            for p in needs:
                bitmap = doc[p.page - 1].render(scale=RENDER_DPI / 72)
                page, conf = self.ocr.ocr_image(bitmap.to_pil(), p.page)
                by_number[p.page] = page
                if conf is not None:
                    confs.append(conf)
        finally:
            doc.close()
        pages = [by_number[p.page] for p in result.pages]
        usage = {**result.usage, "ocr_pages": len(needs)}
        if confs:
            usage["mean_confidence"] = round(sum(confs) / len(confs), 3)
        return TextResult(pages, self.name, self.version, usage)
