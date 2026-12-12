"""End-to-end evaluation with a real OCR engine (Tesseract).

Claim forms are rendered as page images (a scalable font, 150 dpi-like size), degraded the way
scans are (blur, noise, skew, low resolution), read by Tesseract, and run through the label
extractor. Ground truth is the generator's input. Unlike the fixture datasets, nothing here is
shortcut by a fixture reader, so this measures how real OCR errors reach the extracted fields.

It is still synthetic: the forms use the template the extractor was written for, and the
degradations are ones we chose. It says how much OCR noise the pipeline tolerates, not how it
would do on a customer's real scans. Run: ``python -m docket.evaluation ocr``.
"""

from __future__ import annotations

import io
import random
from datetime import date, timedelta
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from docket import synthetic
from docket.evaluation.fields import _AMOUNTS, _NAMES, FIELDS, _ratio
from docket.extraction.extractor import LabelExtractor
from docket.providers.ocr import TesseractOcr
from docket.schemas.defaults import DEFAULT_SCHEMAS
from docket.schemas.spec import SchemaSpec

SEED = 20261212
PER_KIND = 6
FONT_PX = 30
PAGE = (1240, 1000)  # about A4 width at 150 dpi, enough height for the form


def render(lines: list[str]) -> Image.Image:
    img = Image.new("L", PAGE, 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=FONT_PX)
    y = 40
    for line in lines:
        draw.text((60, y), line, fill=0, font=font)
        y += FONT_PX + 16
    return img


def _blur(img: Image.Image, rnd: random.Random) -> Image.Image:
    return img.filter(ImageFilter.GaussianBlur(1.6))


def _noise(img: Image.Image, rnd: random.Random) -> Image.Image:
    px = img.load()
    assert px is not None
    for _ in range(img.width * img.height // 25):
        x, y = rnd.randrange(img.width), rnd.randrange(img.height)
        px[x, y] = rnd.choice((0, 255))
    return img


def _skew(img: Image.Image, rnd: random.Random) -> Image.Image:
    return img.rotate(rnd.uniform(-2.5, 2.5), fillcolor=255, resample=Image.Resampling.BICUBIC)


def _low_res(img: Image.Image, rnd: random.Random) -> Image.Image:
    small = img.resize((img.width // 3, img.height // 3), Image.Resampling.BILINEAR)
    return small.resize(img.size, Image.Resampling.BILINEAR)


KINDS = {
    "clean": lambda img, rnd: img,
    "blur": _blur,
    "noise": _noise,
    "skew": _skew,
    "low_resolution": _low_res,
}


def _values(rnd: random.Random, today: date) -> dict[str, str]:
    incident = today - timedelta(days=rnd.randint(2, 200))
    return {
        "claim_reference": f"CLM-2026-{rnd.randint(0, 999999):06d}",
        "policy_reference": f"POL-NW-{rnd.randint(100000, 999999)}",
        "claimant_name": rnd.choice(_NAMES),
        "incident_date": incident.isoformat(),
        "date_reported": (incident + timedelta(days=rnd.randint(0, 5))).isoformat(),
        "loss_type": rnd.choice(("auto", "property", "liability")),
        "claim_amount": rnd.choice([a for a in _AMOUNTS if a not in ("0.00", "-45.10")]),
        "currency": rnd.choice(("USD", "EUR", "GBP")),
    }


def evaluate(today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    spec = SchemaSpec.model_validate(
        next(d for d in DEFAULT_SCHEMAS if d["document_type"] == "claim_form")
    )
    ocr, extractor = TesseractOcr(), LabelExtractor()
    rnd = random.Random(SEED)  # noqa: S311  (synthetic fixtures, not security)
    kinds: dict[str, dict[str, int]] = {}
    per_field = {f: {"ok": 0, "n": 0} for f in FIELDS}
    for kind, degrade in KINDS.items():
        ok = n = silent = 0
        for _ in range(PER_KIND):
            truth = _values(rnd, today)
            pages = [degrade(render(list(p)), rnd) for p in synthetic.claim_form_pages(**truth)]
            buf = io.BytesIO()
            pages[0].save(buf, format="TIFF", save_all=True, append_images=pages[1:])
            text = ocr.read(buf.getvalue())
            got = extractor.extract(spec, [p for p in text.pages if p.state == "ok"])
            raw = {name: v.raw_value for name, v in got.values.items()}
            for f in FIELDS:
                n += 1
                per_field[f]["n"] += 1
                if raw.get(f) == truth[f]:
                    ok += 1
                    per_field[f]["ok"] += 1
                elif raw.get(f):
                    silent += 1  # a wrong value was produced (not merely missing)
        kinds[kind] = {"fields": n, "exact": ok, "wrong_value": silent}
    total_n = sum(k["fields"] for k in kinds.values())
    total_ok = sum(k["exact"] for k in kinds.values())
    return {
        "dataset": "claim-form-ocr-tesseract",
        "engine": ocr.version,
        "forms_per_kind": PER_KIND,
        "overall_exact": _ratio(total_ok, total_n),
        "by_degradation": {
            k: {**v, "exact_rate": round(v["exact"] / v["fields"], 3)} for k, v in kinds.items()
        },
        "by_field": {f: _ratio(v["ok"], v["n"]) for f, v in per_field.items()},
        "disclaimer": __doc__,
    }
