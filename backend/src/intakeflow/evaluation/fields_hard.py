"""Field evaluation on a harder, perturbed synthetic claim-form dataset.

`claim-form-fields` (fields.py) renders every form from the template whose
labels the extractor matches, so it mostly measures that the pipeline is
wired correctly. This dataset perturbs the forms the way real ones differ:

- `clean`: control cases, no perturbation;
- `label_synonym_known`: a label variant the schema lists (`Claim Number`);
- `label_synonym_unknown`: a label the schema does not list (`Loss Date`);
- `ocr_noise_benign`: case, spacing and thousands-separator noise that a
  careful reader would still read correctly;
- `ocr_noise_breaking`: character confusions (O for 0, l for 1, a dropped
  digit) that change the value;
- `conflicting_values`: the amount appears twice with different values;
- `ambiguous_date`: a slashed date whose day and month can be swapped;
- `unambiguous_slashed_date`: a slashed date with day > 12.

Each perturbation states what a safe system must do with the affected field:
`value` (read it correctly) or `flag` (send it to a reviewer). The pipeline
under test is the production path from text to review decision: text-layer
or fixture-OCR reading, the label extractor, the four validation layers and
`extraction.decision.decide` (the function that sets each field's
`review_required`). Classification is evaluated separately.

Metrics (each with numerator and denominator):
- exact match and normalized match against the true values, all fields;
- required-field completion;
- expectation met: per field with an expectation, `value` fields read
  correctly or `flag` fields sent to review;
- hazard review recall: `flag` fields that were sent to review;
- silent error rate: fields whose normalized value is wrong, or missing
  while the truth has a value, and that were NOT sent to review. This is the
  safety metric: a wrong value a reviewer is shown is a cost, a wrong value
  nobody is shown is a defect;
- unnecessary review rate: fields on clean cases sent to review for a
  field-level reason (the policy approval that every claim gets is excluded).
"""

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any, cast

from intakeflow import synthetic
from intakeflow.classification.models import InstanceResult, Routing
from intakeflow.evaluation.fields import FIELDS, _ratio
from intakeflow.extraction.decision import decide
from intakeflow.extraction.extractor import LabelExtractor
from intakeflow.providers.text import FixtureImageOcr, PdfTextLayer
from intakeflow.schemas.defaults import DEFAULT_SCHEMAS
from intakeflow.schemas.spec import SchemaSpec
from intakeflow.validation.engine import validate

DATASET = "claim-form-fields-hard"
DATASET_VERSION = "v1"
SEED = 20261027
PER_KIND = 8
DISCLAIMER = (
    "Synthetic, perturbed claim forms written by the same team that built the extractor. "
    "The perturbations are ones we chose; real documents differ in ways not modelled here. "
    "The scores describe this dataset only and do not establish production accuracy."
)

# Template label of each field as claim_form_pages renders it.
TEMPLATE_LABELS = {
    "claim_reference": "Claim Reference",
    "policy_reference": "Policy Number",
    "claimant_name": "Claimant Name",
    "incident_date": "Date of Loss",
    "date_reported": "Date Reported",
    "loss_type": "Type of Loss",
    "claim_amount": "Amount Claimed",
    "currency": "Currency",
}
KNOWN_SYNONYMS = {
    "claim_reference": "Claim Number",
    "policy_reference": "Policy No",
    "claimant_name": "Name of Claimant",
    "incident_date": "Incident Date",
    "date_reported": "Report Date",
    "loss_type": "Loss Type",
    "claim_amount": "Total Claimed",
}
UNKNOWN_SYNONYMS = {
    "claim_reference": "Claim ID",
    "policy_reference": "Policy #",
    "claimant_name": "Insured Party",
    "incident_date": "Loss Date",
    "date_reported": "Notified On",
    "loss_type": "Nature of Loss",
    "claim_amount": "Claim Amt",
}
KINDS = (
    "clean",
    "label_synonym_known",
    "label_synonym_unknown",
    "ocr_noise_benign",
    "ocr_noise_breaking",
    "conflicting_values",
    "ambiguous_date",
    "unambiguous_slashed_date",
)
_NAMES = ("Avery Quinn", "Jordan Blake", "Riley Morgan", "Casey Rivera", "Taylor Brooks")
_AMOUNTS = ("1274.40", "980.00", "12500.00", "3050.75", "455.10")


@dataclass
class Case:
    case_id: str
    kind: str
    channel: str
    values: dict[str, str]  # truth, as a clean form would print it
    pages: list[list[str]]  # what is rendered
    expect: dict[str, str] = field(default_factory=dict)  # field -> value | flag
    note: str = ""


def _money(amount: str) -> str:
    whole, cents = amount.split(".")
    return f"{int(whole):,}.{cents}"


def _replace_line(pages: list[list[str]], label: str, new_line: str) -> None:
    for page in pages:
        for i, line in enumerate(page):
            if line.startswith(f"{label}:"):
                page[i] = new_line
                return
    raise ValueError(f"label not rendered: {label}")


def _value_of(pages: list[list[str]], label: str) -> str:
    for page in pages:
        for line in page:
            if line.startswith(f"{label}:"):
                return line.split(":", 1)[1].strip()
    raise ValueError(f"label not rendered: {label}")


def _breaking_noise(value: str, rnd: random.Random) -> str:
    """Confuse one character so the value changes (O for 0, l for 1), or drop a digit."""
    digits = [i for i, c in enumerate(value) if c.isdigit()]
    i = rnd.choice(digits)
    swap = {"0": "O", "1": "l", "5": "S", "8": "B"}.get(value[i])
    if swap:
        return value[:i] + swap + value[i + 1 :]
    return value[:i] + value[i + 1 :]


def _relabel(pages: list[list[str]], f: str, new_label: str) -> None:
    label = TEMPLATE_LABELS[f]
    _replace_line(pages, label, f"{new_label}: {_value_of(pages, label)}")


def _perturb(
    kind: str, pages: list[list[str]], values: dict[str, str], rnd: random.Random
) -> tuple[dict[str, str], str]:
    """Apply one perturbation in place; returns (field expectations, description)."""
    if kind == "clean":
        return {f: "value" for f in FIELDS}, ""
    if kind == "label_synonym_known":
        f = rnd.choice(sorted(KNOWN_SYNONYMS))
        _relabel(pages, f, KNOWN_SYNONYMS[f])
        return {f: "value"}, f"{TEMPLATE_LABELS[f]} -> {KNOWN_SYNONYMS[f]}"
    if kind == "label_synonym_unknown":
        f = rnd.choice(sorted(UNKNOWN_SYNONYMS))
        _relabel(pages, f, UNKNOWN_SYNONYMS[f])
        # The extractor cannot know the label; the safe outcome is a reviewer seeing a gap.
        return {f: "flag"}, f"{TEMPLATE_LABELS[f]} -> {UNKNOWN_SYNONYMS[f]}"
    if kind == "ocr_noise_benign":
        f = rnd.choice(("claim_amount", "claimant_name", "loss_type", "currency"))
        label, value = TEMPLATE_LABELS[f], _value_of(pages, TEMPLATE_LABELS[f])
        noisy = {
            "claim_amount": value.replace(",", " "),
            "claimant_name": "  ".join(value.split()),
            "loss_type": value.upper(),
            "currency": value.lower(),
        }[f]
        _replace_line(pages, label, f"{label.upper()} :  {noisy}")
        return {f: "value"}, f"{label}: {value!r} -> {noisy!r}"
    if kind == "ocr_noise_breaking":
        f = rnd.choice(("claim_reference", "policy_reference", "claim_amount", "incident_date"))
        label, value = TEMPLATE_LABELS[f], _value_of(pages, TEMPLATE_LABELS[f])
        noisy = _breaking_noise(value, rnd)
        _replace_line(pages, label, f"{label}: {noisy}")
        return {f: "flag"}, f"{label}: {value!r} -> {noisy!r}"
    if kind == "conflicting_values":
        other = _money(rnd.choice([a for a in _AMOUNTS if a != values["claim_amount"]]))
        pages[1].insert(pages[1].index("END OF FORM"), f"Total Claimed: {other}")
        return {"claim_amount": "flag"}, f"second amount {other!r}"
    if kind == "ambiguous_date":
        d = date.fromisoformat(values["incident_date"])
        slashed = f"{d.month:02d}/{d.day:02d}/{d.year}"
        _replace_line(pages, "Date of Loss", f"Date of Loss: {slashed}")
        return {"incident_date": "flag"}, f"incident date {slashed!r}"
    if kind == "unambiguous_slashed_date":
        d = date.fromisoformat(values["incident_date"])
        slashed = f"{d.day:02d}/{d.month:02d}/{d.year}"
        _replace_line(pages, "Date of Loss", f"Date of Loss: {slashed}")
        return {"incident_date": "value"}, f"incident date {slashed!r}"
    raise ValueError(kind)


def cases(today: date) -> list[Case]:
    rnd = random.Random(SEED)  # noqa: S311  (synthetic fixtures, not security)
    out: list[Case] = []
    n = 0
    for kind in KINDS:
        for _ in range(PER_KIND):
            n += 1
            incident = today - timedelta(days=rnd.randint(10, 200))
            if kind == "ambiguous_date":
                while incident.day > 12 or incident.day == incident.month:
                    incident -= timedelta(days=1)
            if kind == "unambiguous_slashed_date":
                while incident.day <= 12:
                    incident -= timedelta(days=1)
            reported = incident + timedelta(days=rnd.randint(0, 5))
            amount = rnd.choice(_AMOUNTS)
            values = {
                "claim_reference": f"CLM-2026-{rnd.randint(100000, 999999):06d}",
                "policy_reference": f"POL-NW-{rnd.randint(100000, 999999)}",
                "claimant_name": rnd.choice(_NAMES),
                "incident_date": incident.isoformat(),
                "date_reported": reported.isoformat(),
                "loss_type": rnd.choice(("auto", "property", "liability")),
                "claim_amount": _money(amount),
                "currency": rnd.choice(("USD", "EUR", "GBP")),
            }
            pages = synthetic.claim_form_pages(**values)
            expect, note = _perturb(kind, pages, values, rnd)
            out.append(
                Case(
                    f"CFH-{n:03d}",
                    kind,
                    "fixture_image_ocr" if n % 3 == 0 else "pdf_text_layer",
                    values,
                    pages,
                    expect,
                    note,
                )
            )
    return out


def _instance() -> InstanceResult:
    # decide() reads only the routing and type of the classified instance.
    return cast(
        InstanceResult, SimpleNamespace(routing=Routing.PROCEED, document_type="claim_form")
    )


def evaluate(today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    spec = SchemaSpec.model_validate(
        next(d for d in DEFAULT_SCHEMAS if d["document_type"] == "claim_form")
    )
    required = {f.name for f in spec.fields if f.required and f.name in FIELDS}
    extractor = LabelExtractor()
    c: dict[str, int] = dict.fromkeys(
        (
            "exact",
            "norm",
            "completed",
            "met",
            "expected",
            "hazard",
            "hazard_flagged",
            "silent",
            "clean_fields",
            "clean_flagged",
        ),
        0,
    )
    per_kind: dict[str, dict[str, int]] = {k: {"met": 0, "expected": 0, "silent": 0} for k in KINDS}
    per_case = []
    all_cases = cases(today)
    for case in all_cases:
        if case.channel == "pdf_text_layer":
            text = PdfTextLayer().read(synthetic.text_pdf(case.pages))
        else:
            text = FixtureImageOcr().read(synthetic.scanned_tiff(case.pages))
        got = extractor.extract(spec, [p for p in text.pages if p.state == "ok"])
        raw = {n: v.raw_value for n, v in got.values.items()}
        predicted = validate(spec, raw, today)
        truth = validate(spec, dict(case.values), today)
        outcome = {f.name: f for f in decide(_instance(), None, spec, got, predicted).fields}
        failures: list[dict[str, Any]] = []
        for f in FIELDS:
            t_norm = truth.fields[f].normalized_value
            p_norm = predicted.fields[f].normalized_value
            flagged = outcome[f].review_required
            correct = p_norm is not None and p_norm == t_norm
            c["exact"] += raw.get(f) == case.values[f]
            c["norm"] += correct
            c["completed"] += f in required and bool(raw.get(f))
            if not correct and not flagged:
                c["silent"] += 1
                per_kind[case.kind]["silent"] += 1
                failures.append({"field": f, "issue": "silent_error", "got": raw.get(f)})
            if case.kind == "clean":
                c["clean_fields"] += 1
                c["clean_flagged"] += flagged
            want = case.expect.get(f)
            if want is None:
                continue
            ok = correct if want == "value" else flagged
            c["expected"] += 1
            c["met"] += ok
            per_kind[case.kind]["expected"] += 1
            per_kind[case.kind]["met"] += ok
            if want == "flag":
                c["hazard"] += 1
                c["hazard_flagged"] += flagged
            if not ok:
                failures.append(
                    {"field": f, "issue": f"expected_{want}", "reasons": outcome[f].review_reasons}
                )
        per_case.append(
            {
                "case_id": case.case_id,
                "kind": case.kind,
                "channel": case.channel,
                "perturbation": case.note,
                "failures": failures,
            }
        )
    n_fields = len(all_cases) * len(FIELDS)
    metrics = {
        "field_exact_match": _ratio(c["exact"], n_fields),
        "field_normalized_match": _ratio(c["norm"], n_fields),
        "required_field_completion": _ratio(c["completed"], len(all_cases) * len(required)),
        "expectation_met": _ratio(c["met"], c["expected"]),
        "hazard_review_recall": _ratio(c["hazard_flagged"], c["hazard"]),
        "silent_error_rate": _ratio(c["silent"], n_fields),
        "unnecessary_review_rate": _ratio(c["clean_flagged"], c["clean_fields"]),
    }
    return {
        "dataset": DATASET,
        "dataset_version": DATASET_VERSION,
        "size": {"cases": len(all_cases), "fields": n_fields, "per_kind": PER_KIND},
        "system_version": f"{PdfTextLayer.version}+{FixtureImageOcr.version}+{extractor.version}",
        "metrics": metrics,
        "per_kind": {
            k: {
                "expectation_met": _ratio(v["met"], v["expected"]),
                "silent_errors": v["silent"],
            }
            for k, v in per_kind.items()
        },
        "per_case": per_case,
        "method": __doc__,
        "disclaimer": DISCLAIMER,
    }
