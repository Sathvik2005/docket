# 07 — Local Development Plan and Milestones

## Local development

- `docker compose up` runs `postgres`, `redis`, `api` (runs `alembic upgrade head` on start), `worker` (from M04), and `web`.
- Without Docker: run Postgres 16 and Redis locally, `uv sync` in `backend/`, `npm ci` in `frontend/`. See README.
- Demo mode: `ENVIRONMENT=local`, `AUTH_MODE=local`, `PROVIDERS=local`. Seeded fictional tenant `acme-insurance` and one user per role (M03).
- Tests: `pytest` needs a Postgres URL (`TEST_DATABASE_URL`); the suite creates and migrates its own database. Redis-dependent tests skip with a clear reason if Redis isn't reachable, except tests that explicitly exercise "Redis down".
- No paid APIs anywhere; the local providers are deterministic fixtures.

## Milestones

Each milestone ends with a report: what changed, files, actual test output, limitations, risks, next step.

| # | Milestone | Exit criteria |
|---|---|---|
| M01 | Design (this folder) | Artifacts reviewed |
| M02 | Foundation | FastAPI app, SQLAlchemy + Alembic, JSON logs with correlation IDs and redaction, `/health` `/ready` `/me`, React+TS+Vite shell, Compose, `.env.example`, Ruff, mypy, ESLint, lockfiles, CI. Migrations run on an empty DB; readiness differs from liveness when DB is down |
| M03 | Identity, RBAC, audit | Seeded users per role, permission checks, negative tests per role, audit events for denials |
| M04 | Ingestion + lifecycle | Upload validation, storage adapter, documents/versions, job table with leases, duplicate-flag policy, failure tests |
| M05 | OCR, classification, extraction | Provider interfaces, cascaded rule classifier (doc 05), local extractor, provenance, preservation of prior results, classification eval report |
| M06 | Schemas + validation | Versioned schemas, activation, 4 validation layers |
| M07 | Review workbench | Review tasks, corrections, approval gates, concurrency, review UI |
| M08 | Inbound webhooks | HMAC, replay window, dedupe semantics |
| M09 | Outbox + delivery engine | Leases, retry classes, backoff, DLQ, replay |
| M10 | Simulated partner + failure lab | All fault scenarios with automated evidence |
| M11 | Ops console + reconciliation | Dashboard, delivery detail, idempotent reconciliation |
| M12 | Observability + cost tracking | End-to-end correlation, metrics, redaction tests |
| M13 | Adversarial testing | Invariant suite, property-based tests |
| M14 | Frontend polish | 12 pages wired to real APIs |
| M15 | Docs + DX | Full documentation set |
| M16 | Evaluation + audit | PASS/FAIL/NOT VERIFIED report with evidence |

Vertical-slice note: after M07 the system can already run Receive → Process → Validate → Review → Approve end to end; M08–M10 add Deliver and Recover. Breadth (more document types, a learned classifier, real OCR) waits until that slice is tested.

## Risks to the plan

- **OCR in local mode.** Tesseract may not be available everywhere. Local mode uses the PDF text layer plus fixture sidecar text for images, and Tesseract is an optional adapter.
- **Scope.** Sixteen milestones is a lot. Each is kept independently demonstrable so the project is presentable at any stopping point.
- **Docker availability.** The build container used here has no Docker daemon, so Compose files are written but verified by running the same services natively. This is called out in each report until Compose is actually exercised.
