# Known limitations

This list covers what Docket does not do, or does only partly, as of Milestone 16. Each item names where it is handled or why it was left out. The per-milestone reports in [milestones/](milestones/) have the detail, and [traceability.md](traceability.md) marks each requirement PASS, FAIL or NOT VERIFIED.

## Scope by design

- **No real AI provider by default.** Classification and extraction run on deterministic local adapters behind provider interfaces. OCR defaults to a fixture reader; the Tesseract adapter is real and measured on degraded synthetic scans ([real OCR evaluation](evaluation/ocr-real.md)), but it has never seen real customer documents. Confidence values come from the fixture adapter and are labelled `synthetic`; they are not calibrated. When a real provider is added, the adversarial tests (prompt injection, malformed output, timeouts) must run against it too ([M13](milestones/M13.md)).
- **Synthetic data only.** All fixtures, sample files and seeded users are fictional.
- **OIDC is API-only.** `DOCKET_AUTH_MODE=oidc` verifies bearer JWTs from any OIDC provider (JWKS, issuer, audience, expiry) and maps them to provisioned users. The bundled web console has no OIDC login flow and still uses the dev-token form, so it does not work in production mode. There is no user provisioning or group-to-role mapping from the provider. Custom roles cannot be created through the API, because the built-in grants are defined in code.
- **Single-region monolith.** The API and workers share one Postgres, which is also the queue of record, and Redis is only a wake-up signal. This is sized for a demo, and [design 02](design/02-architecture-and-lifecycles.md) records the trade-off and what could be split out later.
- **No exactly-once delivery.** Delivery is at-least-once with a stable idempotency key, so a partner that honours the key sees each business operation once. A partner that ignores the key could see duplicates after an unknown outcome. Reconciliation reports `duplicate_business_operation` but cannot undo it.

## Not built yet

- **Partner deletion.** Partners can be created and edited (`POST`/`PATCH /integrations`) but not deleted; disable them instead.
- **Per-partner outbound rate limit.** `rate_limit_per_sec` is stored but not enforced on our side. Partner 429s and `Retry-After` (in seconds) are honoured, but `Retry-After` in HTTP-date form falls back to backoff.
- **Inbound rate limiting** is per partner and per API process (`DOCKET_WEBHOOK_RATE_LIMIT_PER_MIN`), in memory. With several API replicas the limit multiplies; use a gateway limiter for a hard global limit.
- **Review reassignment and cancellation endpoints.** There is no explicit assign-to-user endpoint. A senior reviewer can force-release a claimed task, and a superseding result cancels the old task.
- **Notifications.** Nobody is notified of a `request_correction` decision, and alerts are evaluated only when metrics are read: nothing pages anyone unless an uptime monitor polls `GET /operations/metrics`. Alert thresholds are global, not per tenant.
- **Scheduler is in-worker.** Reconciliation, the orphaned-file sweep and the webhook payload purge run from the worker loop every `DOCKET_SCHEDULER_INTERVAL_S` (default hourly). There is no cron-style schedule, per-tenant interval or run history beyond the reconciliation runs themselves.
- **Claim amendments.** If a delivered claim is approved again with changed values, the new approval is blocked and surfaced (`delivery.resubmission_blocked`), not sent. A distinct `update_claim` operation is not built.
- **Delivery of other document types.** Only `claim_form` instances are delivered. Approved invoices and estimates stay in Docket. Auto-approvable documents are not system-approved, so claims always need a human approval.
- **Real partner receipts.** Reconciliation reads receipts from the simulated partner's test-only `/_status`. A real partner needs a receipt lookup behind the same `ReceiptSource` interface, with batched lookups.

## Measurement limits

- **Two silent field errors on the hard dataset** ([evaluation report](evaluation/report.md) §3). An optional field printed under an unknown label (`Notified On` for `Date Reported`) is recorded as not provided without a review flag, so the incident-before-report rule cannot run. A dropped digit that still forms a valid amount (`980.00` read as `80.00`) passes validation. Both are pinned by `tests/evaluation/test_fields_hard.py`. Remedies: flag a missing optional field that a cross-field rule needs, and cross-check the amount against the invoice in the same package.

- **Evaluation datasets are small and synthetic.** The classification suite has 28 scenarios and 69 pages. The field suite has 40 cases rendered from the template whose labels the extractor matches, so its perfect score says little about real documents. The 64-form hard dataset (M16) adds perturbations, but they are ones we chose. Fixture results do not establish production accuracy.
- **Usage and cost.** Local mode records `synthetic` usage only. `actual` and `estimated` usage are exercised with a stand-in provider in tests. Prices come from the versioned file `pricing/local-2026-10-26.json` and are not a provider bill.
- **Randomized tests are seeded,** not property-based with shrinking. Database interruption is simulated in the worker. A real Postgres restart in the middle of a delivery is not exercised automatically.

## Operational notes

- Uvicorn logs one "returned without completing response" line for each `connection_reset` fault. This is expected.
- Derived document `status` filtering happens after the query, which is fine at demo scale.
- The trace endpoint runs several queries per document, also fine at demo scale.
- CI is defined in `.github/workflows/ci.yml` (backend, frontend and a Compose smoke job), but it has not run on a hosted runner, because there is no GitHub repository yet. The same commands pass locally, and the full Compose install was run in this sandbox.
