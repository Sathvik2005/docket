# Track A: six-decision classification engine

Date: 2026-10-26. Branch `track-a-classification`. Pure library: no DB, no HTTP, no migrations.

## What changed
- `backend/src/intakeflow/classification/`: contract models, evidence layer, identity rules engine, boundary walk, instance assembly (orphan reattachment, copies/versions), sequence, completeness (4 states), typed anomalies, policy layer (per-instance hold, hold-rate alarm), page conservation, provider-neutral voters (off by default, capped), scenario harness, eval + CLI.
- `backend/profiles/`: 6 Knowledge Profiles (claim_form, repair_invoice, repair_estimate, police_report, supporting_evidence, identity_placeholder).
- `backend/catalog/`: draft edge-case catalog (29 IDs, awaiting human review).
- `backend/tests/scenarios/`: 28 synthetic scenarios (dataset `classification-scenarios-v1`, 69 pages).
- `backend/tests/classification/`: 104 tests. Dependency added: PyYAML (+ types-PyYAML dev).

## Actual results (2026-10-26)
- `uv run pytest`: 129 passed (104 classification + 25 existing, Postgres and Redis up).
- `ruff check .`: clean. `mypy` (strict, src): clean. `ruff format --check .`: my files clean; `tests/conftest.py` (pre-existing, untouched) would be reformatted.
- `python -m intakeflow.classification eval classify`: 28/28 scenarios pass; all eight metrics 100% on their labelled denominators (identity 59/59, boundary 24/24, assembly 49/49, false split 0, false merge 0, sequence precision 5/5, completeness 26/26, missing-page precision 3/3); silent-wrong 0/49; AMBIGUOUS 4/41 transitions; hold rate 11/49 = 22.4%.

## Limitations
- The scenarios were written alongside the rules, so 100% shows the rules do what was designed, not that they generalize. No sealed set exists; the user's scenarios will be the first independent test.
- Hold rate 22% is above the 15% alarm because the dataset deliberately over-samples ambiguous cases.
- Text-only evidence; no OCR, vision or word-box producer is wired yet. Voters are interfaces only.
- Whole-package API; no incremental/chunked call with carried context.
- CLI is `python -m intakeflow.classification eval ...`; the top-level `intakeflow` command is for the main thread to wire.
- `DEFAULT_PROFILE_DIR` resolves relative to the source tree (fine for the repo and Docker image built from `backend/`).

## Next
Main thread: merge, wire into M04 processing attempts and persist inventory (doc 03), mount routing into M06/M07.
