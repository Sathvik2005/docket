# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Docket is a synthetic insurance-claims document intake and integration-reliability platform: Receive → Process → Validate → Review → Approve → Deliver → Observe → Recover. All data is synthetic; no paid APIs. AI-shaped steps (OCR, classification, extraction) sit behind provider interfaces with deterministic local implementations. `README.md` is detailed and accurate; `docs/README.md` indexes design docs, guides and the traceability matrix.

## Layout

- `backend/` — FastAPI, SQLAlchemy 2, Alembic, pytest (Python 3.12+, managed with `uv`). Package: `backend/src/docket/`.
- `frontend/` — React 19 + TypeScript + Vite operations console (vitest, eslint).
- `docs/` — guides, design, milestone reports. `docs/reference/*` and `docs/api/openapi.json` are **generated**; never hand-edit.
- `scripts/demo-walkthrough.sh` — end-to-end demo via curl.

## Commands

Infra: `docker compose up -d postgres redis`; full stack: `cp .env.example .env` (set the three secrets `DOCKET_AUTH_SECRET`, `DOCKET_PARTNER_SIM_API_TOKEN`, `DOCKET_PARTNER_NORTHWIND_WEBHOOK_SECRET` — the app rejects placeholders), then `docker compose up --build -d` and `docker compose exec api python -m docket.seed`.

Backend (run in `backend/`; load `../.env` into the shell first):
```bash
uv sync
uv run alembic upgrade head
uv run python -m docket.seed                       # idempotent; --catalog-only skips demo users
uv run uvicorn --factory docket.main:create_app --reload --port 8000
uv run python -m docket.worker                     # separate process; default queues processing,inbound,delivery,reconciliation
uv run pytest                                          # needs Postgres where user can CREATE DATABASE
uv run pytest tests/test_reviews.py::test_name         # single test
uv run ruff check . && uv run ruff format --check .
uv run mypy                                            # strict, pydantic plugin
uv run python -m docket.docsgen                    # regenerate docs/reference + openapi; --check to verify
uv run python -m docket.evaluation run             # offline eval on labelled synthetic fixtures
uv run python -m docket.evaluation ocr             # end-to-end eval with real Tesseract (needs it installed)
```
Override the test DB with `DOCKET_TEST_DATABASE_URL=postgresql+psycopg://user:pass@host:5432/postgres`.

Frontend (in `frontend/`): `npm ci`, `npm run dev` (proxies `/api` to :8000), `npm run lint && npm run typecheck && npm test && npm run build`. Single test: `npx vitest run path/to/file`.

CI (`.github/workflows/ci.yml`) runs the same backend/frontend checks plus a clean Docker Compose boot.

## Architecture (big picture)

- **API + worker split.** The API process only commits state; the worker (`worker.py`) does the work. Durable jobs live in Postgres `processing_jobs`, written in the same transaction as the document/approval. Workers claim with `FOR UPDATE SKIP LOCKED`, a lease, and a fencing token (all worker writes are conditional on the token). Redis is optional — it only wakes workers early; readiness reports `degraded` without it.
- **Transactional outbox.** Approving a claim writes an outbox row in the same transaction; the worker relays it to a delivery operation and sends the approved record to the partner. One idempotency key per operation (sha256 of tenant, partner, kind, document, result) is reused on every retry/replay. Partner responses are classified: 429 (honour Retry-After), 408/5xx/connect (backoff + jitter), read-timeout/unparseable 2xx (*unknown*, retry same key), other 4xx (dead-letter). Before each send the worker re-checks the document is still approved.
- **Processing pipeline** (`processing/`): `load → read_text → classify → extract → decide` per document version. Classification (`classification/`) is a six-decision engine that splits packages into instances. Extraction is label-based, per active versioned schema, with page/box/source/method per value. Validation (`validation/`) has four deterministic layers independent of confidence. Results are append-only; reprocessing creates a new attempt and a failed one leaves the previous results current.
- **Schemas** are versioned; active/retired versions are immutable (API + DB trigger). Audit rows are append-only (DB trigger).
- **Auth/RBAC** (`identity/`): authorization checks permission codes (`identity/permissions.py`), never role names; segregation of duties is intentional (admins can't decide reviews or replay deliveries). Cross-tenant records answer 404. Authz denials are audited. Dev tokens (`/auth/dev-token`) exist only when `AUTH_MODE=local` and environment is `local`/`test`; `AUTH_MODE=oidc` verifies IdP bearer JWTs (`identity/oidc.py`) and maps them to provisioned users by email.
- **Scheduler** (`scheduler.py`): the worker loop runs reconciliation, orphan sweep and payload purge every `DOCKET_SCHEDULER_INTERVAL_S`. Inbound webhooks are rate limited per partner (`core/ratelimit.py`, in-process).
- **Other modules**: `integrations/` (signed inbound webhooks, dedup, partners), `partner_sim/` (simulated claims API at `/sim/partner` with fault scenarios), `operations/` (metrics, reconciliation — findings upserted, nothing re-sent), `usage/` (provider usage/cost, pricing file), `core/` (config, db, errors, idempotency, correlation IDs, JSON logging with masking).
- Reviews use optimistic concurrency: every change needs the task's current `version`; stale → 409. Approve returns 422 `not_eligible` listing blockers.

## Conventions and gotchas

- Config is env-only with prefix `DOCKET_` (see `docs/reference/configuration.md`). New endpoints/errors/permissions/config must be followed by `docsgen`; `tests/test_docs_current.py` fails on drift.
- Ruff rules: E,F,I,B,UP,S,SIM,RUF, line length 100 (S101 allowed; S105/S106 allowed in tests).
- Schema changes require an Alembic migration (`backend/migrations`); `test_migrations.py` checks them.
- Never log or return source text, claimant names, field values, or credentials (log masking exists; keep it intact).
- New test scenarios go as data under `backend/tests/scenarios/`.
- Known gaps (e.g. no scheduler for reconciliation/retention, no real OCR): `docs/known-limitations.md`; status notes: `docs/RESUME.md`.

## Mortgage evolution (see `Docket_Mortgage_Operations_Intelligence_Architecture.md`, `docs/design/mortgage-*.md`)

Phases 0-5, 7 and 8 are built; **Phase 6 (fine-tuning, model registry, W&B) is deferred** and the frontend redesign is done (design system, app shell/nav, list pages, detail pages, forms; see `docs/design/frontend-design-system.md`), verified by tests only, not reviewed in a browser. Everything lives under `backend/src/docket/mortgage/` and `api/mortgage*.py`, `api/ai_studio.py`, `api/improvement.py`:
- `models.py`/`service.py` cases, programs/products, participants, legal holds; `temporal*.py` append-only hash-chained events + bitemporal facts (as-of / known-at); `rules_*.py` rules are validated JSON data (never code), approved only with a cited approved guideline + passing tests + a different approver; `learning*.py` immutable dataset snapshots from explicitly reviewed fields only; `improvement*.py` side-effect-free replay, release, rollback.
- Mortgage document types are classification profiles in `backend/profiles/` plus schemas in `mortgage/schemas.py`; synthetic docs in `synthetic_mortgage.py`.
- Real OCR: `providers/ocr.py` (Tesseract CLI, `DOCKET_OCR_ENGINE=tesseract|auto`); `providers/vlm.py` is an Ollama adapter only checked against a mock.
- Append-only/immutability triggers exist in both the Alembic migrations (Postgres) and `core/sqlite_compat.py` (SQLite); keep them in sync when adding tables.
- Migrations 0011-0016 have **not been run against Postgres**.

## SQLite dev mode (no Postgres/Docker/Redis)
`DOCKET_DATABASE_URL=sqlite:///./docket-dev.db`; `scripts/dev-sqlite.ps1 [-Reset]` creates the schema (`python -m docket.devdb`, not Alembic), seeds, and starts API + one worker + Vite; `python -m docket.demo_mortgage` loads synthetic demo data. Run **one** worker. Tests: `DOCKET_TEST_DATABASE_URL=sqlite:///x DOCKET_TEST_REDIS_URL=redis://localhost:6399/0 uv run pytest ...` works for the mortgage tests; a few older tests are Postgres/Redis-only (raw-SQL dashed UUIDs, `SKIP LOCKED` concurrency, Redis wake-up). JSON columns use `core/jsontype.JSONB` (JSONB on Postgres); use `.as_string()` not `.astext`. Writing files via a bash heredoc containing triple quotes breaks the shell tool; use the Write tool.

## Frontend conventions (redesign)
- Styling lives in `frontend/src/styles.css`: use design tokens (`--s-*`, `--text-*`, `--radius*`, `--shadow-*`), never raw values. Colours use `light-dark()`; the UI is **light by default** (`theme.ts`; dark and system are opt-in).
- Forms: use `components/Field.tsx` (`Field` wires label/hint/error; `FormActions`, `FormSection`). Do not use `window.prompt/confirm`; use `ConfirmDialog` (focus trap, Escape). Validate JSON inputs as the user types.
- Tables: `DataTable` columns accept `primary` and `numeric`; filters show as chips. Detail pages pass `breadcrumb` (parents only) and `status` to `PageHeader`.
- Navigation data is `components/nav.ts` (groups, `soon` flag); tests pin its order in `test/flows/shell.test.tsx`.
- Node 26 shadows jsdom's `localStorage` in vitest; stub it with `vi.stubGlobal` when a test needs persistence.
