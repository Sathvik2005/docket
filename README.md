# Docket

**A document-processing pipeline built to survive its own failures.** Docket takes messy insurance and mortgage documents in, extracts and validates the data, routes it through human review, and delivers the approved result to a partner system, with retries, idempotency and an audit trail at every step.

**Receive → Process → Validate → Review → Approve → Deliver → Observe → Recover**

All data is synthetic and no paid APIs are used. The AI steps (OCR, classification, extraction) sit behind provider interfaces with deterministic local implementations, so the engineering around them is the point.

## Why it is interesting

- **Reliable delivery.** Approving a claim writes a transactional outbox row in the same commit. A worker relays it with one idempotency key reused on every retry, and classifies partner failures (429 with Retry-After, 5xx backoff with jitter, unknown outcomes, dead letters).
- **Safe concurrency.** Durable jobs in Postgres are claimed with `FOR UPDATE SKIP LOCKED`, a lease and a fencing token, so a stalled worker cannot overwrite a newer one.
- **Explainable extraction.** Every extracted value carries page, box, source and method. Four deterministic validation layers run independently of model confidence.
- **Trustworthy by design.** Permission-code RBAC with segregation of duties, append-only audit rows enforced by database triggers, cross-tenant isolation, and log masking.
- **Failure lab.** A simulated partner API injects faults on demand so every recovery path can be exercised and tested.
- **Mortgage extension.** Hash-chained case events, bitemporal facts, rules as reviewed data (never code) and immutable training snapshots built only from reviewed fields.

**Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, Postgres, Redis (optional), React 19, TypeScript, Vite, Docker Compose.

![Operations overview](docs/screenshots/01-overview-desktop.png)

## Architecture

```mermaid
flowchart LR
    P[Partner / uploader] -->|signed webhook or upload| API[FastAPI API]
    API -->|one transaction| DB[(Postgres: documents, jobs, outbox, audit)]
    W[Worker] -->|claim: SKIP LOCKED + lease + fencing token| DB
    W --> PIPE[load → OCR → classify → extract → validate]
    PIPE --> DB
    R[Reviewer] -->|approve / correct| API
    API -->|approval + outbox row, same commit| DB
    W -->|relay outbox, one idempotency key| OUT[Partner claims API]
    OUT -.->|429 / 5xx / unknown → retry, else dead letter| W
    W --> REC[Reconciliation, metrics, alerts]
    REDIS[(Redis, optional)] -.->|wake workers early| W
```

The API only commits state; the worker does the work. Durable jobs live in Postgres, so a crash loses nothing, and Redis is only a doorbell.

## Status

All 16 milestones are built and audited. The [traceability matrix](docs/traceability.md) marks each criterion PASS, FAIL or NOT VERIFIED with evidence. See the [evaluation report](docs/evaluation/report.md), the [case study](docs/case-study.md) and [known limitations](docs/known-limitations.md) (no real OCR provider by default, local auth only, no scheduler).

**Documentation:** start at [docs/README.md](docs/README.md). The [demo walkthrough](docs/guides/demo-walkthrough.md) runs the whole flow with curl (`scripts/demo-walkthrough.sh`). The [API usage guide](docs/guides/api-usage.md), [auth and roles](docs/guides/auth-and-roles.md), the [failure laboratory](docs/guides/failure-lab.md) and [troubleshooting](docs/guides/troubleshooting.md) cover the rest. Diagrams of the architecture, lifecycles and data model are in [design 02](docs/design/02-architecture-and-lifecycles.md) and [design 03](docs/design/03-data-model.md).

## Layout

```
backend/    FastAPI app (Python 3.12+), SQLAlchemy 2, Alembic, pytest
frontend/   React + TypeScript + Vite operations console
docs/       guides, generated reference, design, traceability matrix, milestone reports
scripts/    demo-walkthrough.sh (the end-to-end demo through the API)
```

## Prerequisites

- Docker with Compose v2, **or** Postgres 16 and Redis 7 running locally
- Python 3.12+ and [uv](https://docs.astral.sh/uv/) (backend without Docker)
- Node 22 (frontend without Docker)

## Quick start (Docker)

```bash
cp .env.example .env
# set DOCKET_AUTH_SECRET, DOCKET_PARTNER_SIM_API_TOKEN and
# DOCKET_PARTNER_NORTHWIND_WEBHOOK_SECRET to random values (the app refuses the placeholder):
python -c "import secrets; print(secrets.token_urlsafe(48))"
docker compose up --build -d
docker compose exec api python -m docket.seed     # fictional tenant, users and demo partners
```

- API: http://localhost:8000/api/v1/health, interactive docs at http://localhost:8000/api/v1/docs
- Console: http://localhost:5173

The `api` container runs `alembic upgrade head` before starting. Stop with `docker compose down` (add `-v` to also delete the database and stored files).

## Running without Docker for the app

```bash
docker compose up -d postgres redis      # or your own Postgres/Redis
cd backend
uv sync
export $(grep -v '^#' ../.env | xargs)   # or set DOCKET_* variables yourself
uv run alembic upgrade head              # migrate (works from an empty database)
uv run python -m docket.seed         # fictional demo tenant and users (idempotent)
uv run uvicorn --factory docket.main:create_app --reload --port 8000
uv run python -m docket.worker     # in another terminal; all queues by default

cd ../frontend
npm ci
npm run dev                              # proxies /api to localhost:8000
```

## Signing in (local development only)

`POST /api/v1/auth/dev-token` issues a short-lived HMAC-signed token for a seeded user. It only exists when `DOCKET_AUTH_MODE=local` and `DOCKET_ENVIRONMENT` is `local` or `test`; it is not a production mechanism.

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/dev-token \
  -H 'content-type: application/json' \
  -d '{"tenant":"acme-insurance","email":"reviewer@acme.example"}' | jq -r .access_token)
curl -s localhost:8000/api/v1/me -H "Authorization: Bearer $TOKEN"
```

### Seeded fictional users and roles

| Tenant | Email | Role |
|---|---|---|
| `acme-insurance` | `admin@acme.example` | administrator |
| `acme-insurance` | `intake@acme.example` | intake_operator |
| `acme-insurance` | `reviewer@acme.example` | reviewer |
| `acme-insurance` | `senior.reviewer@acme.example` | senior_reviewer |
| `acme-insurance` | `integrations@acme.example` | integration_operator |
| `globex-claims` | `reviewer@globex.example` | reviewer + intake_operator (second tenant, for isolation demos) |

Authorization checks **permission codes** (`documents:upload`, `reviews:decide`, `deliveries:replay`, …), never role names. The catalog and built-in role grants are in `backend/src/docket/identity/permissions.py`; `python -m docket.seed` syncs them into the database (`--catalog-only` skips demo users; demo users are never created outside `local`/`test`). Segregation of duties: administrators configure the system but cannot decide reviews or replay deliveries; reviewers cannot replay; integration operators cannot approve.

Every authorization denial is written to the audit log (actor, action `authz.denied`, the permission, and the endpoint template, never concrete IDs or tokens). Other tenants' records answer 404, like missing ones. `GET /api/v1/audit-events` (permission `audit:read`) lists events for your tenant with filters and cursor pagination. Audit rows are append-only, enforced by a database trigger.

## Uploading a document

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/dev-token -H 'content-type: application/json' \
  -d '{"tenant":"acme-insurance","email":"intake@acme.example"}' | jq -r .access_token)
curl -s -X POST localhost:8000/api/v1/documents -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: broker-claim-0001" \
  -F file=@claim.pdf -F external_reference=BRK-2026-0001
# → 202 {"status":"queued", ...}; poll GET /api/v1/documents/{id} or /timeline
```

- Accepted formats: PDF, PNG, JPEG, TIFF. The extension, declared type and file signature must agree; files are parsed with size, page and pixel limits; encrypted PDFs are rejected.
- `202 Accepted` means the document and its processing job were committed together; it does not mean processing succeeded.
- **Duplicate policy:** identical content (SHA-256) in the same tenant within `DOCKET_DUPLICATE_WINDOW_DAYS` (default 30) creates a new document flagged `possible_duplicate_of`; it is never merged automatically, because two legitimate submissions can share a file. Retries of the *same* request should use `Idempotency-Key`, which returns the original document (200, `Idempotent-Replayed: true`) or 409 if the key is reused for a different file.
- Reprocessing (`POST /documents/{id}/process` with a reason) creates a new attempt; earlier attempts and results are kept.
- Downloads require `documents:download`, are audited, and are served as attachments with `nosniff` and a sandbox CSP.

## What processing does

The worker runs `load → read_text → classify → extract → decide` for each document version:

- **Text**: PDFs are read from their text layer. Images go through a *fixture* OCR adapter that reads text embedded by the synthetic generator (`docket.synthetic`); there is no OCR engine offline, so a page without text is marked unreadable and held, never guessed.
- **Classification**: the six-decision engine (identity, boundary, instance, sequence, completeness, anomalies; [design 05](docs/design/05-classification-strategy.md)) splits a package into instances such as a claim form plus an invoice. Unknown or contested instances are held for review.
- **Extraction**: a label-based local extractor reads fields named in the active schema, with page, approximate box, source line and method for every value. Its confidence values are **synthetic** and labelled as such.
- **Validation and review decision**: the four validation layers run on the extracted values. Only fields that need attention are flagged (missing, invalid, low confidence, contradictory, ambiguous, or conflicting values); a schema can also require human approval for every record.

Results are append-only. `GET /api/v1/documents/{id}/results` returns the current results (or one attempt's with `?attempt_id=`), and `GET .../classification` returns the classification inventory. Source text is only returned to callers with `documents:download`. A failed reprocessing leaves the previous results current.

## Review workflow

A result that needs a human gets one review task (`GET /api/v1/reviews`). A reviewer claims it (`POST /reviews/{id}/claim` with `expected_version`), corrects or confirms fields (`PATCH /reviews/{id}/fields/{field_id}`), and decides (`POST /reviews/{id}/decision`: `approve`, `reject` or `request_correction`).

- Every correction revalidates the whole record (all four layers). The extracted value is kept beside the correction, never overwritten.
- Approve returns 422 `not_eligible` with the list of blockers while anything mandatory is open:
  - missing required fields (cannot be overridden);
  - failed validations and rules (override needs `reviews:override_validation` plus a reason);
  - unconfirmed low-confidence or conflicting fields (confirm by sending the extracted value);
  - classification holds (a reviewer confirms with a reason);
  - instances without a schema (reject or request a correction).
- Every change needs the task's current `version`. A stale version or a second reviewer's claim gets 409.
- Reprocessing cancels the open task as `superseded` and creates a new one.
- Approval stores the approved record (normalized values after corrections). Delivery (M09) will send exactly that record.

## Delivery to the claims system

Approving a claim form writes an outbox row in the same transaction. The worker (`--queues processing,inbound,delivery,reconciliation`, the default) relays it to a delivery operation and sends the approved record to the tenant's destination partner. Locally that is the simulated claims system at `/sim/partner`, seeded as `northwind-claims-system` and authenticated with `DOCKET_PARTNER_SIM_API_TOKEN`.

- Every operation has one idempotency key, sha256(tenant, partner, kind, document, result), and every retry and replay sends that same key. So a timeout after the partner committed never creates a second claim.
- How each partner response is handled:
  - 429: rescheduled, honouring `Retry-After` up to `DOCKET_DELIVERY_RETRY_AFTER_CAP_S`.
  - 408, 5xx and connect errors: retried with exponential backoff and full jitter.
  - Read timeouts, resets and unparseable 2xx: recorded as *unknown* and retried with the same key.
  - 401/403 and other 4xx: dead-lettered immediately.
- Retries stop at `DOCKET_DELIVERY_MAX_ATTEMPTS` or when the next try would pass `DOCKET_DELIVERY_MAX_AGE_S`. The operation is then dead-lettered.
- Before every send the worker re-checks that the document is still approved by the same decision. If it isn't, the operation is cancelled and nothing is sent.
- `GET /api/v1/deliveries` and `GET /deliveries/{id}` show state, attempts (`request_sent`, status, outcome, latency, Retry-After) and the exact payload.
- `POST /deliveries/{id}/replay` (`deliveries:replay`, with a reason and an optional `Idempotency-Key`) requeues a dead-lettered delivery with the same key.
- `GET /api/v1/demo/partner-status` and `PUT /api/v1/demo/partner-scenario` (`demo:manage`, local/test only) let the console drive the simulated partner's fault scenarios without the browser ever holding the partner token.

## Operations: metrics and reconciliation

- `GET /api/v1/operations/metrics?window=1h|24h|7d` (`operations:read`) returns delivery, webhook, queue, error, latency, retry and per-partner metrics. Each metric carries its definition; current-state counts say they are not windowed.
- `POST /api/v1/operations/reconciliation` (`operations:reconcile`) queues a run on the worker's `reconciliation` queue and returns 202. One run per tenant can be queued or running at a time; another request gets 409.
- A run compares approvals, outbox messages, delivery operations, jobs and partner receipts, and records findings with severity, evidence and a recommended action. Kinds: missing or unpublished outbox, missing operation, no destination, stuck delivery, expired leases, stale jobs, receipt mismatches in either direction, duplicates at the partner.
- Reruns are safe. Findings are upserted (`seen_count`), and findings whose condition is gone are cleared. Nothing is ever re-sent. The one automatic change is `delivered → reconciled` when the partner holds a receipt under the operation's own idempotency key.
- `GET /operations/reconciliation/runs`, `/runs/{id}` and `/findings?resolution=open` show results. Tuning: `DOCKET_RECONCILIATION_STUCK_AFTER_S`, `DOCKET_RECONCILIATION_OUTBOX_GRACE_S`.

## Observability and cost tracking

- `GET /api/v1/documents/{id}/trace` lists every step of one document, from the inbound webhook through processing, review and approval to the outbox, delivery attempts and partner receipt. Each step shows its correlation ID and links, and `gaps` names any missing step.
- `GET /api/v1/operations/metrics` also returns:
  - `workflow`: acceptance, completion, validation failure, review rate, review turnaround, queue wait, delivery success, retry recovery, dead-letter rate, partner latency and provider failures;
  - `usage`: provider usage per kind;
  - `evaluation`: the latest offline evaluation;
  - `alerts`: each with a threshold set by `DOCKET_ALERT_*`.
- Provider usage is recorded per pipeline stage as `actual` (provider-reported), `estimated` or `synthetic` (local providers, no bill). Costs are estimates from a versioned pricing file (`DOCKET_PRICING_FILE`, default `backend/src/docket/usage/pricing/local-2026-10-26.json`), never a provider invoice.
- `uv run python -m docket.evaluation run` scores the labelled synthetic fixtures (classification scenarios and the `claim-form-fields` dataset) and stores the result. The scores describe the fixtures, not production accuracy.
- Logs are JSON with correlation IDs. Credentials, Bearer values, source text, claimant names and field values are masked, and long values are truncated.

## Extraction schemas and validation

Each document type has a versioned schema (fields, types, patterns, cross-field and business rules, review policy). Administrators (`schemas:manage`) create drafts with `POST /api/v1/schemas`, edit them with `PUT /schemas/{id}/versions/{n}`, and activate explicitly with `POST .../activate`, which retires the previous version. Active and retired versions are immutable (enforced by the API and a database trigger), so earlier results keep pointing at the version that produced them. `POST /api/v1/schemas/dry-run` validates sample values against a schema without storing anything. Validation runs in four deterministic layers (structural, field, cross-field, business) and is independent of extraction confidence: a high-confidence value that fails a rule still fails. Ambiguous dates such as `03/04/2026` are flagged for review rather than guessed. The seed activates default schemas for `claim_form`, `repair_invoice`, `repair_estimate`, `police_report`, `supporting_evidence` and `identity_placeholder`.

## Background worker and job semantics

Jobs live in the `processing_jobs` table, written in the same transaction as the document. Workers claim with `FOR UPDATE SKIP LOCKED` and a lease (`DOCKET_JOB_LEASE_S`). Each claim increments a fencing token, and all worker writes are conditional on it, so a worker whose lease expired cannot overwrite newer state. Transient failures retry with exponential backoff and full jitter up to `DOCKET_PROCESSING_MAX_ATTEMPTS`; permanent failures stop immediately and remain visible on the attempt (`error_code`, `error_detail_safe`). Redis only wakes workers early; without it they poll every `DOCKET_WORKER_POLL_INTERVAL_S`.

## Health and readiness

| Endpoint | Meaning | Depends on |
|---|---|---|
| `GET /api/v1/health` | process is alive | nothing |
| `GET /api/v1/ready` | can accept work: 200 `ok`, 200 `degraded`, or 503 `fail` | Postgres and storage (required); Redis (optional, reported as `degraded`) |

Redis is optional for readiness because durable work lives in Postgres; Redis only wakes workers early (see [docs/design/02](docs/design/02-architecture-and-lifecycles.md)).

## Tests, lint, type checks

```bash
# backend (needs a Postgres where the user can CREATE DATABASE; defaults to the compose one)
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run python -m docket.docsgen --check   # generated reference is current (also a test)
# override the server used by tests:
DOCKET_TEST_DATABASE_URL=postgresql+psycopg://user:pass@host:5432/postgres uv run pytest

# frontend
cd frontend
npm run lint && npm run typecheck && npm test && npm run build
```

CI runs the same commands (`.github/workflows/ci.yml`).

## Conventions

- **Time:** all timestamps are stored as `timestamptz` in UTC and serialized as ISO-8601 with `Z`. DB sessions are pinned to `timezone=UTC`. The UI converts to local time for display only. Dates read from documents (e.g. incident date) are plain dates.
- **Correlation IDs:** send `X-Correlation-ID` (8–64 chars of `A-Za-z0-9._-`) or one is generated; it is echoed on every response and included in every log line.
- **Errors:** `application/problem+json` with a stable `code` and `correlation_id`; request values are never echoed.
- **Logs:** JSON lines to stdout; keys such as `authorization`, `token`, `secret`, `password`, `signature`, `source_text` are redacted and long values are truncated.
- **Secrets:** only via environment variables. `.env` is git-ignored; `.env.example` holds placeholders.

## Configuration reference

All configuration comes from `DOCKET_*` environment variables (or a git-ignored `.env`; `.env.example` has safe placeholders). The full list, with defaults, constraints and meaning, is generated from the settings classes into [docs/reference/configuration.md](docs/reference/configuration.md). The ones you set first:

| Variable | Why |
|---|---|
| `DOCKET_AUTH_SECRET` | Required, at least 32 characters; the placeholder is refused. Signs local dev tokens. |
| `DOCKET_DATABASE_URL`, `DOCKET_REDIS_URL`, `DOCKET_STORAGE_DIR` | Where Postgres, Redis and the file store are. |
| `DOCKET_PARTNER_SIM_API_TOKEN` | The demo claims partner's bearer token (both the sender and the simulated receiver use it). |
| `DOCKET_PARTNER_NORTHWIND_WEBHOOK_SECRET` | HMAC secret of the demo inbound partner. |
| `DOCKET_PARTNER_SIM_FAULT_INJECTION_ENABLED` | `true` to use the failure laboratory (local/test only). |

## Building images behind a TLS-intercepting proxy

If `docker compose build` fails with certificate errors when installing packages, your network re-signs TLS. Add your proxy's CA to the build (for example a local, uncommitted Dockerfile override that copies the CA and sets `PIP_CERT`/`SSL_CERT_FILE`) and build with `--network host`. Do not commit the CA.
