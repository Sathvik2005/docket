# Parallel track briefs

Three tracks can run in parallel with the main thread (which owns M03 auth/audit, M04 documents/jobs/outbox, M06–M07, M09 and end-to-end wiring).

## Rules for every track

- Clone `/mnt/project-files/intakeflow.git` (first run `git config --global --add safe.directory /mnt/project-files/intakeflow.git`). Work on branch `track-<letter>-<name>`, push the branch, **never push `main`**; the main thread merges.
- Do not edit `backend/src/intakeflow/{core,identity,audit}/`, `main.py`, or existing migrations. Need a change there? Ask the main thread.
- Read `docs/design/` and `docs/traceability.md` first. Report in the milestone format (what changed, files, actual test results, limitations, risks, next step). Never invent results. Synthetic data only.
- Services: start `dockerd` if needed, then `docker compose up -d postgres redis`. Backend checks: `uv run pytest && uv run ruff check . && uv run ruff format --check . && uv run mypy`.

## Track A: classification engine (Prompt 05 classification + scenario harness)

Design: docs 05, 05a, 08. **Pure library**: no DB, no HTTP, no migrations.

- Folders: `backend/src/intakeflow/classification/`, `backend/profiles/*.yaml`, `backend/tests/classification/`, `backend/tests/scenarios/`.
- Contract: `classify_package(pages: list[PageInput], profiles: ProfileSet, policy: Policy) -> ClassifiedInventory`.
  `PageInput = (source_page_number, text, optional word boxes, optional image hash)`.
  Output: six decisions with independent grades per doc 05 (per-page identity with evidence refs; per-transition boundary CONTINUE/START_NEW/AMBIGUOUS; instances; sequence findings; four-state completeness; typed anomalies; holds; page-conservation assert; effective config hash; engine version).
- Knowledge Profiles: `claim_form`, `repair_invoice`, `repair_estimate`, `police_report`, `supporting_evidence` (photo sheet), `identity_placeholder`.
- Scenario harness: `tests/scenarios/<id>/scenario.yaml` + `pages/*.txt` auto-parametrized into pytest, partial expectations; `eval` computing the eight metrics + silent-wrong rate with dataset version/size.
- Provider-neutral voter interfaces (`IdentityVoter`, `BoundaryVoter`), disabled by default, with caps.
- PyYAML or similar may be added with `uv add`.

## Track B: simulated partner claims API (Prompt 10, partner side)

- Folders: `backend/src/intakeflow/partner_sim/`, `backend/tests/partner_sim/`, one new migration `backend/migrations/versions/b001_partner_sim.py` (revision `b001`, down_revision `"0001"`; main thread re-chains on merge). Tables prefixed `sim_`.
- Expose `router: APIRouter` (main thread mounts it at `/sim/partner`):
  - `POST /claims` requires `Authorization` and `Idempotency-Key`; validates the record; stores key + request hash + response; repeat with same key and body returns the original response; same key with different body → 409.
  - `GET /claims/{claim_number}`, `GET /_status` (test-only receipts), `PUT /_scenario` (fault injection).
- Fault injection refused unless environment is `local`/`test` **and** a partner_sim setting enables it (settings class inside `partner_sim`, not `core`).
- Scenarios: success; 429 + Retry-After; 500; slow; connection reset; invalid body; auth failure; temporary outage; recover after N failures; commit-then-timeout (persist, then delay past client timeout).
- Tests mount the router on their own FastAPI app.

## Track C: frontend console (Prompt 14 structure)

- Folder: `frontend/` only.
- App shell with react-router, layout and navigation for the 12 pages in Prompt 14; design tokens consistent with `src/styles.css` (light/dark, accessible contrast, visible focus).
- Reusable: data table with filter + cursor pagination, status badges for the separate processing/review/delivery states, confirm dialog, empty/loading/error states, toast that appears only after server confirmation.
- Typed API client from `docs/design/04-api-contract.md`. Real wiring for `/health`, `/ready`, `/me`, `/auth/dev-token` plus a sign-in picker for seeded users.
- Pages whose endpoints don't exist yet use an MSW mock layer, dev only, with a visible "mock data" banner. Never present mock data as live.
- Tests: vitest + testing-library, including keyboard navigation.
