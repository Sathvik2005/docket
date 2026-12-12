# 02 — Architecture and Lifecycles

## Shape: modular monolith plus workers

One Python package (`intakeflow`) deployed as two process types from the same image:

- **api**: FastAPI app serving `/api/v1/*`, the simulated partner under `/sim/partner/*` (local only), and nothing else.
- **worker**: `python -m intakeflow.worker --queues processing,inbound,delivery,reconciliation`. Any number of replicas.

Plus PostgreSQL, Redis, and the React frontend (static build, or Vite dev server).

```mermaid
flowchart LR
  subgraph Clients
    UI[React console]
    Broker[Broker system<br/>signed webhooks]
  end
  subgraph API[api process]
    R[Routers /api/v1]
    Auth[identity + authz]
    Svc[Domain services]
    Sim[Simulated partner<br/>/sim/partner — local only]
  end
  subgraph W[worker processes]
    PW[processing worker]
    DW[delivery worker]
    IW[inbound event worker]
    RW[reconciliation job]
  end
  PG[(PostgreSQL<br/>state, jobs, outbox, audit)]
  RD[(Redis<br/>wake-ups, rate-limit tokens)]
  FS[(Object storage<br/>local FS adapter)]
  UI --> R
  Broker --> R
  R --> Auth --> Svc
  Svc --> PG
  Svc --> FS
  Svc -. notify .-> RD
  RD -. wake .-> W
  W --> PG
  PW --> FS
  DW -- HTTP + Idempotency-Key --> Sim
```

### Modules (packages under `backend/src/intakeflow/`)

| Module | Responsibility | Could split out later? |
|---|---|---|
| `core` | settings, DB session, logging + redaction, correlation IDs, errors, clock | no (shared kernel) |
| `identity` | users, roles, permissions, local token auth, tenant scoping | yes, replaced by an IdP |
| `audit` | append-only audit events | no |
| `documents` | upload validation, storage abstraction, documents/versions, duplicate policy | no |
| `processing` | job queue, pipeline orchestration, provider interfaces (OCR, classifier, extractor) and local adapters | yes: OCR/LLM calls are the expensive, scale-independent part |
| `schemas` | versioned extraction schemas, activation | no |
| `validation` | deterministic rule engine (structural, field, cross-field, business) | no |
| `reviews` | review tasks, corrections, decisions | no |
| `integrations` | partners, inbound webhooks, outbox, delivery operations/attempts, retry policy, rate limiting | yes: delivery throughput scales separately from the UI |
| `partner_sim` | simulated claims API with idempotency store and fault injection | it is conceptually external already; separate tables, own router |
| `operations` | metrics, reconciliation, dashboards | maybe, as a read replica consumer |

Rule: modules talk through service functions, never by importing each other's ORM internals for writes. `partner_sim` shares nothing with the rest except the DB server (separate table prefix `sim_`), and the delivery worker reaches it over real HTTP so the network path is exercised.

### Durable work: Postgres is the queue of record, Redis is the doorbell

The spec suggests Redis with a lightweight worker. A Redis-only queue reintroduces the dual-write problem (commit DB, then `LPUSH` fails → work lost). Instead:

1. Business state change and a `jobs`/`outbox_messages` row are written in **one Postgres transaction**.
2. After commit, the API does a best-effort `PUBLISH`/`LPUSH` to Redis to wake a worker immediately.
3. Workers claim rows with `SELECT … FOR UPDATE SKIP LOCKED`, set `lease_owner`, `lease_expires_at`, and increment `claim_token` (a fencing token).
4. Every write a worker makes is conditional on `claim_token = :mine`. A stale worker whose lease expired and was re-claimed updates zero rows and aborts (invariant 9).
5. If Redis is down, workers fall back to polling every `WORKER_POLL_INTERVAL` seconds. Work is delayed, never lost (invariant 5).

Redis also holds per-partner token buckets for rate limiting (if Redis is unavailable, delivery falls back to a conservative in-process limit and the condition is surfaced in readiness and metrics).

Consequence for readiness: accepting work needs PostgreSQL and storage. Redis is reported as `degraded`, not as not-ready.

### Timezones

All timestamps are `timestamptz` stored in UTC, produced by `core.clock.utcnow()` (injectable for tests). The API serializes ISO-8601 with `Z`. The UI converts to the viewer's local zone for display only. Business dates extracted from documents (e.g. incident date) are stored as `date` with no timezone, because the source document has none.

## Document lifecycle

Three independent state machines plus an archive flag, so that "approved but delivery retrying" or "reprocessing while previous result is under review" are representable.

**Processing state** (per document version, driven by processing attempts):

```mermaid
stateDiagram-v2
  [*] --> received: upload validated + stored
  received --> queued: job row committed (same tx)
  queued --> processing: worker claims lease
  processing --> processed: attempt succeeded
  processing --> queued: transient failure, retry scheduled
  processing --> failed: permanent failure or retries exhausted
  failed --> queued: operator reprocess
  processed --> queued: operator reprocess (new attempt, old result kept)
```

**Review state** (per document, evaluated from the current result):

```mermaid
stateDiagram-v2
  [*] --> not_started
  not_started --> review_required: triggers present
  not_started --> auto_approvable: no triggers and policy allows
  review_required --> in_review: reviewer claims task
  in_review --> review_required: released / reassigned / changes requested
  in_review --> approved: all conditions resolved
  auto_approvable --> approved: policy auto-approval (recorded as system actor)
  in_review --> rejected: reason required
  approved --> review_required: superseded by newer processing result
```

**Delivery state** (per document, per destination; derived from `delivery_operations`):

```mermaid
stateDiagram-v2
  [*] --> not_ready
  not_ready --> ready: approved (outbox row in same tx)
  ready --> in_flight: worker leases operation
  in_flight --> delivered: 2xx receipt stored
  in_flight --> retry_scheduled: transient / 429 / 5xx / unknown outcome
  retry_scheduled --> in_flight: next_attempt_at reached
  in_flight --> dead_lettered: permanent error, max attempts or max age
  retry_scheduled --> dead_lettered: max age reached
  dead_lettered --> ready: operator replay (same idempotency key)
  delivered --> reconciled: receipt matched by reconciliation
```

Each operation also has its own machine (`delivery_operation`), with the same states plus `cancelled`. An operation is cancelled from ready, retry_scheduled or dead_lettered when its approval no longer stands, or when a later approval of the same document instance supersedes it before the partner accepted it. **One claim per document instance and destination**: a re-approval (for example after reprocessing) is never submitted again automatically if the partner may already hold the earlier submission. That is the case when the earlier operation is in flight, delivered or reconciled, or had an attempt that succeeded or ended with an unknown outcome. Such a re-approval is recorded as `already_submitted`, audited as `delivery.resubmission_blocked`, and reported by reconciliation as `resubmission_blocked`. An amendment needs an explicit new operation.

The user-facing document status shown in the inbox (Received, Queued, Processing, Review required, Approved, Rejected, Ready for delivery, Delivered, Failed/awaiting recovery, Archived) is a **derived view** of these three, computed by one documented function, never stored as a single column.

Invariant 1 is enforced in two places: approval is the only code path that writes a delivery outbox row, and the delivery worker re-checks `review_state = approved` and the result version before sending.

## Integration event lifecycle (inbound webhooks)

```mermaid
stateDiagram-v2
  [*] --> received: bytes read, size checked
  received --> rejected: bad signature / stale timestamp / schema invalid
  received --> authenticated: HMAC + timestamp ok
  authenticated --> duplicate: same partner_event_id, same payload hash (200, original result)
  authenticated --> conflict: same partner_event_id, different hash (409, recorded)
  authenticated --> accepted: new event persisted → 202
  accepted --> queued: inbound job row in same tx
  queued --> processing
  processing --> processed: normalized; document fetched/created
  processing --> retry_scheduled: transient failure
  retry_scheduled --> processing
  processing --> dead_lettered: permanent or exhausted
  dead_lettered --> replayed: operator replay
  replayed --> queued
  processed --> resolved: reconciled or manually resolved
```

Terminal states: `rejected`, `duplicate` (a pointer to the original), `conflict`, `processed`/`resolved`. `dead_lettered` is terminal for automation but actionable for operators. Rejected requests are still recorded (minus payload body, plus hash and reason) so forged traffic is visible.

## Retry and recovery rules (summary)

| Outcome | Classification | Action |
|---|---|---|
| Connection error before request sent | transient | retry with backoff |
| Timeout after request sent | **unknown** | retry with *same* idempotency key; never treat as failed-and-safe-to-recreate |
| 429 | rate_limited | wait `Retry-After` (capped at `RETRY_AFTER_MAX`), else backoff |
| 500, 502, 503, 504 | transient | retry |
| 400, 422 | permanent | dead-letter; payload must change (new operation) |
| 401, 403 | auth | dead-letter + alert; no blind retry |
| 409 with idempotency mismatch | permanent | dead-letter, investigate |
| 2xx with invalid body | unknown | retry same key; receiver returns stored outcome |

Backoff: `min(cap, base * 2^attempt) * random()` (full jitter). Limits: `DELIVERY_MAX_ATTEMPTS` (default 8), `DELIVERY_MAX_AGE` (default 24h). Both are stored on each operation at creation so a config change does not retroactively alter in-flight policy.

## Observability

Correlation ID: accepted from `X-Correlation-ID` if it matches `^[A-Za-z0-9._-]{8,64}$`, otherwise generated (UUID4). It is stored on inbound events, documents, jobs, attempts, review decisions, outbox rows and delivery attempts, propagated to the partner as `X-Correlation-ID`, and included in every log line. Logs are JSON, bounded in size, with a redaction filter for keys like `authorization`, `password`, `secret`, `token`, `signature`, and configured PII field names.
