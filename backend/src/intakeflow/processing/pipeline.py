"""Processing pipeline stages.

load → read_text (text layer or fixture OCR) → classify (six decisions) →
extract (per instance, with the schema version snapshotted at attempt start)
→ validate → decide review. Stages compute in memory only; the handler
persists everything in the fenced transaction that records success, so a
failed attempt never changes stored results.

Each stage raises `TransientError` (retry within policy) or `PermanentError`
(do not retry unchanged input).
"""

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Any

from intakeflow.classification import (
    DEFAULT_POLICY,
    ENGINE_VERSION,
    ClassifiedInventory,
    ConservationError,
    InputError,
    PageInput,
    ProfileSet,
    classify_package,
    load_default_profiles,
)
from intakeflow.classification.models import IngestState
from intakeflow.documents.models import DocumentVersion, StoredFile
from intakeflow.extraction.decision import InstanceOutcome, decide
from intakeflow.extraction.extractor import ExtractedValue, Extraction, LabelExtractor
from intakeflow.providers.text import (
    PageText,
    ProviderError,
    ProviderUnavailable,
    TextResult,
    provider_for,
)
from intakeflow.schemas.spec import SchemaSpec
from intakeflow.storage.base import Storage, StorageError
from intakeflow.validation.engine import ValidationResult, validate

PIPELINE_VERSION = "pipeline-0.5.0"


class StageError(Exception):
    def __init__(self, code: str, safe_detail: str) -> None:
        super().__init__(code)
        self.code = code
        self.safe_detail = safe_detail


class TransientError(StageError):
    pass


class PermanentError(StageError):
    pass


@dataclass
class PipelineContext:
    version: DocumentVersion
    stored_file: StoredFile
    storage: Storage
    # Active schema per document type, snapshotted when the attempt started.
    schemas: dict[str, tuple[uuid.UUID, SchemaSpec]] = field(default_factory=dict)
    received_on: date | None = None
    data: bytes | None = None
    text: TextResult | None = None
    inventory: ClassifiedInventory | None = None
    extractions: dict[str, tuple[Extraction, ValidationResult]] = field(default_factory=dict)
    outcomes: list[InstanceOutcome] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)

    @property
    def processing_version(self) -> str:
        parts = [PIPELINE_VERSION, ENGINE_VERSION, LabelExtractor.version]
        if self.text is not None:
            parts.insert(1, self.text.provider_version)
        return "+".join(parts)


@lru_cache(maxsize=1)
def profiles() -> ProfileSet:
    return load_default_profiles()


Stage = Callable[[PipelineContext], None]


def load_and_verify(ctx: PipelineContext) -> None:
    try:
        data = ctx.storage.read(ctx.stored_file.storage_key)
    except StorageError as exc:
        raise TransientError("storage_read_failed", "Stored file could not be read") from exc
    if hashlib.sha256(data).hexdigest() != ctx.stored_file.sha256:
        raise PermanentError("integrity_mismatch", "Stored file does not match its recorded hash")
    ctx.data = data


def read_text(ctx: PipelineContext) -> None:
    assert ctx.data is not None
    provider = provider_for(ctx.stored_file.mime_type)
    try:
        ctx.text = provider.read(ctx.data)
    except ProviderUnavailable as exc:
        raise TransientError(
            "provider_timeout", "The text provider did not answer in time"
        ) from exc
    except ProviderError as exc:
        raise PermanentError("unreadable_document", str(exc)) from exc
    _check_text_output(ctx.text)
    ctx.usage["text"] = {
        "provider": ctx.text.provider,
        "version": ctx.text.provider_version,
        "characters": sum(len(p.text) for p in ctx.text.pages),
        **ctx.text.usage,
    }


_INGEST = {"ok": IngestState.OK, "blank": IngestState.BLANK, "unreadable": IngestState.UNREADABLE}


def classify(ctx: PipelineContext) -> None:
    assert ctx.text is not None
    pages = [
        PageInput(source_page_number=p.page, text=p.text, ingest_state=_INGEST[p.state])
        for p in ctx.text.pages
    ]
    try:
        ctx.inventory = classify_package(pages, profiles(), DEFAULT_POLICY)
    except (ConservationError, InputError) as exc:
        raise PermanentError("classification_failed", type(exc).__name__) from exc
    ctx.usage["classification"] = {
        "provider": "six_decision_engine",
        "engine_version": ctx.inventory.engine_version,
        "pages": len(pages),
        "characters": sum(len(p.text) for p in pages),
        # calls to model voters (tiers 2 and 3); 0 while escalation is disabled
        "model_calls": sum(u.calls for u in ctx.inventory.voter_usage if u.tier >= 2),
        "config_hash": ctx.inventory.config_hash,
        "instances": len(ctx.inventory.instances),
        "holds": len(ctx.inventory.holds),
    }


def _pages_for(ctx: PipelineContext, numbers: tuple[int, ...]) -> list[PageText]:
    assert ctx.text is not None
    wanted = set(numbers)
    return [p for p in ctx.text.pages if p.page in wanted and p.state == "ok"]


def _check_text_output(text: Any) -> None:
    """Provider output is untrusted: reject anything that is not the documented shape."""
    if not isinstance(text, TextResult) or not isinstance(text.pages, list | tuple):
        raise PermanentError("invalid_provider_output", "Text provider returned an unknown shape")
    for p in text.pages:
        if (
            not isinstance(p, PageText)
            or not isinstance(p.page, int)
            or p.page < 1
            or p.state not in ("ok", "blank", "unreadable")
        ):
            raise PermanentError("invalid_provider_output", "Text provider returned a bad page")


def _check_extraction_output(schema: SchemaSpec, extraction: Any) -> None:
    """Reject malformed extractor output and values for fields the schema does not define.

    A model may return extra "fields" (unsupported claims), non-string values or
    confidences outside [0, 1]; none of it is stored, and the attempt fails visibly
    instead of passing invented data on to validation and review.
    """
    if not isinstance(extraction, Extraction) or not isinstance(extraction.values, dict):
        raise PermanentError("invalid_model_output", "Extractor returned an unknown shape")
    known = {f.name for f in schema.fields}
    unknown = sorted(set(extraction.values) - known)
    if unknown:
        raise PermanentError(
            "unsupported_extracted_fields",
            f"Extractor returned {len(unknown)} field(s) the schema does not define",
        )
    for name, v in extraction.values.items():
        if not isinstance(v, ExtractedValue) or v.name != name:
            raise PermanentError("invalid_model_output", "Extractor returned a malformed value")
        if v.raw_value is not None and not isinstance(v.raw_value, str):
            raise PermanentError("invalid_model_output", "Extractor returned a non-text value")
        if v.confidence is not None and not (
            isinstance(v.confidence, int | float) and 0.0 <= float(v.confidence) <= 1.0
        ):
            raise PermanentError("invalid_model_output", "Extractor confidence is outside [0, 1]")


def extract_and_validate(ctx: PipelineContext) -> None:
    assert ctx.inventory is not None
    extractor = LabelExtractor()
    received_on = ctx.received_on or date.today()
    chars = 0
    for inst in ctx.inventory.instances:
        schema = ctx.schemas.get(inst.document_type)
        if schema is None:
            continue
        inst_pages = _pages_for(ctx, inst.pages)
        chars += sum(len(p.text) for p in inst_pages)
        try:
            extraction = extractor.extract(schema[1], inst_pages)
        except ProviderUnavailable as exc:
            raise TransientError(
                "provider_timeout", "The extractor did not answer in time"
            ) from exc
        _check_extraction_output(schema[1], extraction)
        raw = {name: v.raw_value for name, v in extraction.values.items()}
        ctx.extractions[inst.instance_id] = (extraction, validate(schema[1], raw, received_on))
    ctx.usage["extraction"] = {
        "provider": extractor.name,
        "extractor": extractor.version,
        "characters": chars,
        "instances": len(ctx.extractions),
        "confidence": "synthetic",
        "instances_extracted": len(ctx.extractions),
    }


def decide_review(ctx: PipelineContext) -> None:
    assert ctx.inventory is not None
    ctx.outcomes = []
    for inst in ctx.inventory.instances:
        schema = ctx.schemas.get(inst.document_type)
        pair = ctx.extractions.get(inst.instance_id)
        ctx.outcomes.append(
            decide(
                inst,
                schema[0] if schema else None,
                schema[1] if schema else None,
                pair[0] if pair else None,
                pair[1] if pair else None,
            )
        )


STAGES: list[tuple[str, Stage]] = [
    ("load", load_and_verify),
    ("read_text", read_text),
    ("classify", classify),
    ("extract", extract_and_validate),
    ("decide", decide_review),
]


def run(ctx: PipelineContext, on_stage: Callable[[str], None]) -> str:
    """Run all stages; returns the last stage reached."""
    reached = "start"
    for name, stage in STAGES:
        on_stage(name)
        stage(ctx)
        reached = name
    return reached
