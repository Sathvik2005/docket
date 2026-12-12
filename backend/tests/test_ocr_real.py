from __future__ import annotations

import io
import random

import pytest
from PIL import Image

from docket.providers.ocr import TesseractOcr, find_tesseract

pytestmark = pytest.mark.skipif(find_tesseract() is None, reason="tesseract is not installed")


def test_noise_that_decodes_to_garbage_does_not_crash_the_reader() -> None:
    rnd = random.Random(1)  # noqa: S311
    img = Image.new("L", (600, 300), 255)
    px = img.load()
    assert px is not None
    for _ in range(40_000):
        px[rnd.randrange(600), rnd.randrange(300)] = rnd.choice((0, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    result = TesseractOcr().read(buf.getvalue())
    assert len(result.pages) == 1  # any state is fine; it must return, not raise
