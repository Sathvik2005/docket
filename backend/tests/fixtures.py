"""Synthetic test files built in memory. No real documents or personal data."""

import io

from PIL import Image
from pypdf import PdfWriter


def pdf(pages: int = 1, encrypt: bool = False) -> bytes:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=612, height=792)
    if encrypt:
        w.encrypt("pw")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def image(fmt: str, size: tuple[int, int] = (40, 30), color: str = "white") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


def png(color: str = "white") -> bytes:
    return image("PNG", color=color)


def jpeg() -> bytes:
    return image("JPEG")


def tiff() -> bytes:
    return image("TIFF")
