# Evaluation report (Prompt 16 B)

Run on 2026-10-26 against a fresh database. Raw results: [results-2026-10-26.json](results-2026-10-26.json), produced by `python -m intakeflow.evaluation run --json`; the same runs are stored in `evaluation_runs` and shown by `GET /operations/metrics` and the console. Workflow figures come from the live run recorded in [walkthrough-run-2026-10-26.txt](walkthrough-run-2026-10-26.txt).

**Read this first.** Every dataset here is synthetic and was written by the team that wrote the rules being measured. The numbers describe these fixtures. They do not establish accuracy on real claim documents, and no claim of production accuracy should be made from them. Unit tests (522 passing) check behaviour; the figures below are a separate, empirical measurement.

## 1. Classification (six-decision engine)

Dataset `classification-scenarios-v1`: 28 scenarios, 69 pages, 49 instances (`backend/tests/scenarios/`, one folder per scenario with its expected decisions). Engine `classification-engine-1.0.0`, config hash `44acdb7a8cf5`.

| Metric | Result |
|---|---|
| Page identity accuracy | 59/59 |
| Boundary accuracy | 24/24 |
| Instance assembly accuracy | 49/49 (0 false splits, 0 false merges) |
| Sequence findings precision | 5/5 |
| Completeness accuracy | 26/26 |
| Missing-page precision | 3/3 |
| Hold rate (instances sent to a person) | 11/49 (22.4%) |
| Silent wrong rate | 0/49 instances, 0/59 pages |
| Scenarios passed | 28/28 |

How calculated: each scenario's expected decision per page and per instance is compared with the engine's output (`classification/eval.py`). A hold on a page the scenario expects to be held counts as correct. Limitation: the scenarios were written alongside the rules, so they cover the cases we thought of. The catalog in design 08 is built so new scenarios (including the ones the user will supply) are added as data.

## 2. Fields: `claim-form-fields` v1 (template forms)

40 seeded forms (30 text-layer PDFs, 10 fixture-OCR images), 320 fields; 11 fields made invalid on purpose (zero or negative amounts, an unknown currency).

| Metric | Result |
|---|---|
| Exact match | 320/320 |
| Normalized match | 320/320 |
| Required-field completion | 280/280 |
| Validation precision / recall | 11/11, 11/11 |

These forms use the exact labels the extractor matches, so this dataset mostly shows the path from document to validated record is wired correctly. It is not evidence of robustness. That is what the next dataset is for.

## 3. Fields: `claim-form-fields-hard` v1 (perturbed forms, new in M16)

64 seeded forms, 8 for each of 8 perturbation kinds, 512 fields. Every form goes through the production path from text to review decision: text-layer or fixture-OCR reading, the label extractor, the four validation layers, and `extraction.decision.decide`, which sets each field's `review_required`. Each perturbation states what a safe system must do with the affected field: read it correctly (`value`) or send it to a reviewer (`flag`).

| Metric | Result | Meaning |
|---|---|---|
| Exact match | 474/512 (92.6%) | raw text equals the true value |
| Normalized match | 488/512 (95.3%) | same value after normalization |
| Required-field completion | 441/448 (98.4%) | |
| Expectation met | 118/120 (98.3%) | perturbed fields handled as a safe system must |
| Hazard review recall | 30/32 (93.8%) | `flag` fields actually sent to review |
| **Silent error rate** | **2/512 (0.4%)** | wrong or missing value that nobody is shown |
| Unnecessary review rate | 0/64 | field-level flags on clean forms |

| Perturbation | Expectation met | Silent errors |
|---|---|---|
| clean (control) | 8/8 fields of interest, every field correct | 0 |
| known label synonym (`Claim Number`) | 8/8 | 0 |
| unknown label (`Loss Date`, `Policy #`) | 7/8 | 1 |
| benign OCR noise (case, spacing, separators) | 8/8 | 0 |
| breaking OCR noise (O for 0, dropped digit) | 7/8 | 1 |
| conflicting amounts | 8/8 | 0 |
| ambiguous date (`03/04/2026`) | 8/8 | 0 |
| unambiguous slashed date (`14/09/2026`) | 8/8 | 0 |

**The two silent errors are real weaknesses, not dataset noise:**

1. **CFH-024: an unknown label on an optional field.** `Date Reported` was printed as `Notified On`. The extractor does not know the label, and `date_reported` is optional, so it was recorded as not provided with no review flag. The cross-field rule that the incident comes before the report then had nothing to compare. A required field in the same situation is flagged as `missing_required` (the other 7 unknown-label cases).
2. **CFH-033: a dropped digit that still forms a valid value.** `980.00` read as `80.00` is a plausible amount, so nothing can catch it from one document alone. Catching it needs a second source, such as the repair invoice's total in the same package, or a model-reported confidence on the characters.

Both are pinned by `tests/evaluation/test_fields_hard.py`. The suite fails if a silent error appears in any other kind, or for a required field with an unknown label. Both are also listed in [known limitations](../known-limitations.md). Remedies worth building:
- flag a missing optional field that a cross-field rule needs;
- reconcile the amount against the invoice in the same package.

Limitations of this dataset: the perturbations are ones we chose and implemented ourselves. The fixture-OCR channel adds no character noise of its own, so OCR noise is injected into the text. One perturbation per form understates how often perturbations combine in real documents.

## 4. Workflow measurements (live run)

From the recorded walkthrough on a fresh database: 5 uploads and 1 webhook document (6 documents, 7 classified instances), 5 approved claims, with deliberate failures injected (one 429, four 503s, one commit-then-timeout).

| Measure | Result | Definition (from `GET /operations/metrics`) |
|---|---|---|
| Human review rate | 6/7 (0.857) | extraction results that need review / all results. Every claim form needs approval by policy; the one result without review is the clean repair invoice inside the package. |
| Delivery success after transient failures | 5/5 approved claims delivered; `retry_recovery_rate` 2/2 | the 429 and commit-then-timeout operations recovered on their own; the dead-lettered one was delivered after an operator replay (its attempt counter restarts on replay, so the metric counts it as a first-attempt success) |
| Duplicate business effects prevented | 0 duplicate claims at the partner; 1 replayed request answered from the partner's idempotency store; 1 duplicate webhook absorbed | partner `_status`: `claims_total` 5 for 5 approved claims, `duplicate_external_document_ids` empty |
| Queue wait (job created → first attempt) | p50 56 ms, p95 124 ms (6 samples) | |
| Partner response latency | p50 59 ms, p95 119 ms (10 samples) | every delivery attempt that got an HTTP response |
| Approval → delivered | p50 2.3 s, p95 4.9 s (5 samples) | includes the deliberately injected delays and retries |
| Upload → delivered | p50 3.0 s, p95 5.6 s (5 samples) | includes the scripted review, which is sub-second |

These are single-machine numbers with 5 to 10 samples each. They show the system behaves as designed under the injected faults. They are not a performance benchmark.

## How to reproduce

```bash
cd backend
uv run python -m intakeflow.evaluation run --json results.json        # sections 1-3
API=http://localhost:8000/api/v1 ../scripts/demo-walkthrough.sh         # section 4 (see the walkthrough guide)
```

Each dataset is versioned and seeded (`SEED` in `evaluation/fields.py` and `fields_hard.py`). Changing any generated case means bumping `DATASET_VERSION`.
