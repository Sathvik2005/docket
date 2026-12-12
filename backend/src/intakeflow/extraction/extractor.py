"""Field extraction behind a provider interface.

`LabelExtractor` is the local deterministic adapter: it finds `Label: value`
lines using each schema field's `labels`. Its confidence values are synthetic
(derived from how the value was found, never from whether it is valid):

- 0.97  one colon-delimited match
- 0.80  one match delimited only by whitespace
- 0.55  several different values found for the same field (also flagged)
- x0.90 when the page text came from (fixture) OCR rather than a text layer

Validation is a separate, later step and never reads these numbers.
"""

import re
from dataclasses import dataclass, field
from typing import Protocol

from intakeflow.providers.text import PageText
from intakeflow.schemas.spec import FieldSpec, SchemaSpec

SOURCE_TEXT_MAX = 300


@dataclass(frozen=True)
class ExtractedValue:
    name: str
    raw_value: str | None
    confidence: float | None
    page: int | None
    bbox: tuple[float, float, float, float] | None
    source_text: str | None
    method: str
    uncertainty: tuple[str, ...] = ()  # provider-reported, e.g. conflicting_values


@dataclass
class Extraction:
    values: dict[str, ExtractedValue]
    extractor: str
    extractor_version: str
    confidence_source: str  # synthetic | provider_reported
    usage: dict[str, int] = field(default_factory=dict)


class Extractor(Protocol):
    name: str
    version: str

    def extract(self, schema: SchemaSpec, pages: list[PageText]) -> Extraction: ...


@dataclass(frozen=True)
class _Hit:
    value: str
    page: PageText
    line_index: int
    colon: bool


def _patterns(spec: FieldSpec) -> list[re.Pattern[str]]:
    labels = sorted({spec.label, *spec.labels}, key=len, reverse=True)
    return [
        re.compile(rf"^\s*{re.escape(lbl)}\s*(?:(?P<colon>[:#])\s*|\s{{2,}})(?P<value>\S.*)$", re.I)
        for lbl in labels
    ]


class LabelExtractor:
    name = "label_extractor"
    version = "label-extractor-1.0"

    def extract(self, schema: SchemaSpec, pages: list[PageText]) -> Extraction:
        values: dict[str, ExtractedValue] = {}
        lines_scanned = 0
        for spec in schema.fields:
            patterns = _patterns(spec)
            hits: list[_Hit] = []
            for page in pages:
                for i, line in enumerate(page.lines):
                    lines_scanned += 1
                    for pat in patterns:
                        m = pat.match(line.text)
                        if m:
                            hits.append(_Hit(m["value"].strip(), page, i, bool(m["colon"])))
                            break
            values[spec.name] = self._decide(spec, hits)
        return Extraction(
            values,
            self.name,
            self.version,
            "synthetic",
            {"fields": len(schema.fields), "lines_scanned": lines_scanned},
        )

    def _decide(self, spec: FieldSpec, hits: list[_Hit]) -> ExtractedValue:
        if not hits:
            return ExtractedValue(spec.name, None, None, None, None, None, "label_match")
        first = hits[0]
        distinct = {h.value.casefold() for h in hits}
        uncertainty: tuple[str, ...] = ()
        if len(distinct) > 1:
            confidence = 0.55
            uncertainty = ("conflicting_values",)
        else:
            confidence = 0.97 if first.colon else 0.80
        if first.page.method != "text_layer":
            confidence = round(confidence * 0.90, 4)
        line = first.page.lines[first.line_index]
        return ExtractedValue(
            name=spec.name,
            raw_value=first.value,
            confidence=confidence,
            page=first.page.page,
            bbox=line.bbox,
            source_text=line.text[:SOURCE_TEXT_MAX],
            method=f"label_match:{first.page.method}",
            uncertainty=uncertainty,
        )
