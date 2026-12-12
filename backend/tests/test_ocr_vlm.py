import io
import json

import httpx
import pytest
from PIL import Image, ImageDraw, ImageFont

from intakeflow.providers import ocr
from intakeflow.providers.text import ProviderError, ProviderUnavailable
from intakeflow.providers.vlm import OllamaVlm

needs_tesseract = pytest.mark.skipif(
    ocr.find_tesseract() is None, reason="tesseract is not installed"
)
LINES = ["PAY STUB", "Employee Name: Jordan Sample", "Gross Pay Current: 4,250.00"]


def page_image() -> Image.Image:
    img = Image.new("RGB", (1100, 500), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=34)
    for i, line in enumerate(LINES):
        draw.text((40, 40 + i * 90), line, fill="black", font=font)
    return img


def png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


@needs_tesseract
def test_tesseract_reads_an_image_with_boxes_and_confidence() -> None:
    result = ocr.TesseractOcr().read(png(page_image()))
    page = result.pages[0]
    text = page.text
    assert page.method == "tesseract" and page.state == "ok"
    assert "Jordan Sample" in text and "4,250.00" in text
    assert all(ln.bbox and 0 <= ln.bbox[0] < ln.bbox[2] <= 1 for ln in page.lines)
    assert 0 < result.usage["mean_confidence"] <= 1
    assert result.provider_version.startswith("tesseract-")


@needs_tesseract
def test_scanned_pdf_pages_fall_back_to_ocr_and_text_pages_do_not() -> None:
    from intakeflow import synthetic

    buf = io.BytesIO()
    page_image().save(buf, "PDF")  # image-only PDF: no text layer
    provider = ocr.PdfWithOcrFallback(ocr.TesseractOcr())
    scanned = provider.read(buf.getvalue())
    assert scanned.pages[0].method == "tesseract" and "Jordan Sample" in scanned.pages[0].text
    assert scanned.usage["ocr_pages"] == 1
    digital = provider.read(synthetic.text_pdf([LINES]))
    assert digital.pages[0].method == "text_layer" and "ocr_pages" not in digital.usage


@needs_tesseract
def test_blank_image_is_blank_not_guessed() -> None:
    result = ocr.TesseractOcr().read(png(Image.new("RGB", (400, 300), "white")))
    assert result.pages[0].state == "blank" and result.pages[0].lines == []


def test_missing_engine_is_a_configuration_error() -> None:
    with pytest.raises(ProviderError):
        ocr.TesseractOcr(cmd="definitely-not-installed-ocr")


def _vlm(handler: httpx.MockTransport) -> OllamaVlm:
    return OllamaVlm("test-vlm", transport=handler)


def test_vlm_returns_only_requested_fields_and_never_guesses() -> None:
    seen: dict[str, object] = {}

    def handle(req: httpx.Request) -> httpx.Response:
        seen.update(json.loads(req.content))
        content = json.dumps({"employee_name": "Jordan Sample", "extra": "x", "pay_date": None})
        return httpx.Response(200, json={"message": {"content": content}, "eval_count": 7})

    out = _vlm(httpx.MockTransport(handle)).extract(b"png", ["employee_name", "pay_date", "ytd"])
    assert out.values == {"employee_name": "Jordan Sample", "pay_date": None, "ytd": None}
    assert out.usage["output_tokens"] == 7
    assert seen["options"] == {"temperature": 0} and seen["stream"] is False


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(503), ProviderUnavailable),
        (httpx.Response(400), ProviderError),
        (httpx.Response(200, json={"message": {"content": "not json"}}), ProviderError),
        (httpx.Response(200, json={"message": {"content": "[1]"}}), ProviderError),
    ],
)
def test_vlm_failures_are_classified(response: httpx.Response, error: type[Exception]) -> None:
    with pytest.raises(error):
        _vlm(httpx.MockTransport(lambda _: response)).extract(b"png", ["a"])


def test_vlm_timeout_is_transient() -> None:
    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ProviderUnavailable):
        _vlm(httpx.MockTransport(boom)).extract(b"png", ["a"])
