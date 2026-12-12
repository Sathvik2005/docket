# Troubleshooting

Start from the correlation ID. Every response carries `X-Correlation-ID`, and every error body has `correlation_id`. Search the JSON logs of the API and the worker for it, or call `GET /api/v1/audit-events?correlation_id=…`. For a document, `GET /api/v1/documents/{id}/trace` shows every step and lists any `gaps`.

## Starting up

| Symptom | Cause and fix |
|---|---|
| The API exits at startup and mentions `INTAKEFLOW_AUTH_SECRET` | The secret is missing, shorter than 32 characters, or still the `.env.example` placeholder. Set a random value, for example with `openssl rand -hex 32`. |
| `GET /ready` answers 503 | A required dependency is down. The body names which one (`database` or `storage`). Redis is reported but not required: without it, workers poll instead of being woken. `GET /health` stays 200, because liveness does not depend on dependencies. |
| `alembic upgrade head` connects to the wrong database or fails to connect | Alembic reads `INTAKEFLOW_DATABASE_URL` from the environment. Load the env first with `set -a && . ../.env && set +a`. |
| `POST /auth/dev-token` answers 404 | Dev tokens exist only when `INTAKEFLOW_AUTH_MODE=local` and `INTAKEFLOW_ENVIRONMENT` is `local` or `test`. |
| `dev-token` answers 401 `Unknown user` | The seed has not run in this database. Run `uv run python -m intakeflow.seed`. Demo users are never created outside `local` and `test`. |
| `docker compose build` fails with TLS errors behind a corporate proxy | See "Building images behind a TLS-intercepting proxy" in the [README](../../README.md). Never commit a proxy CA. |

## Documents and processing

| Symptom | Cause and fix |
|---|---|
| A document stays `queued` | No worker is consuming the `processing` queue. Run `uv run python -m intakeflow.worker`, which consumes all queues by default. A worker started with an explicit `--queues` list must include `processing`. The job is durable in Postgres, so nothing is lost while the worker is down. |
| 415 `unsupported_media_type` or `content_mismatch` | The file's signature, extension and declared type must agree, and only PDF, PNG, JPEG and TIFF are accepted. |
| 413 `payload_too_large`, `too_many_pages` or `image_too_large` | Limits come from `INTAKEFLOW_MAX_UPLOAD_BYTES`, `…_MAX_PDF_PAGES` and `…_MAX_IMAGE_PIXELS`. |
| 422 `encrypted_document` or `corrupt_document` | Encrypted or unreadable PDFs are rejected at upload, and the rejection is audited as `document.upload_rejected`. |
| Processing failed | `GET /documents/{id}/versions` shows each attempt's `error_code` and `stage_reached`. Transient errors (`provider_timeout`) are retried up to `INTAKEFLOW_PROCESSING_MAX_ATTEMPTS`. Permanent errors (`invalid_provider_output`, `unsupported_extracted_fields`, unreadable pages) are not retried. The previous successful result stays current. Reprocess with `POST /documents/{id}/process` after fixing the cause. |
| A scanned image goes to review with everything held | There is no real OCR. Images only carry text when they embed fixture OCR text, which `python -m intakeflow.demo samples` writes. |
| 409 `idempotency_conflict` on upload | The `Idempotency-Key` was already used for a different file. Use a new key for a new submission. |

## Review

| Symptom | Cause and fix |
|---|---|
| Approve answers 422 `not_eligible` | The body's `blockers` list says what is open. Each blocker has a `code`, and `overridable` tells whether a senior reviewer may override it with a reason. Correct the field (`PATCH /reviews/{task}/fields/{field}`) and approve again. |
| 409 `conflict_stale_version` | Someone else changed the task after you loaded it. Reload and retry with the new `version`. |
| 409 `not_assignee` or `not_claimed` | Claim the task before editing it. Only the assignee, or a senior reviewer, can release it. |
| 409 `superseded` | A newer processing result replaced the one under review. Open the new task. |

## Delivery

| Symptom | Cause and fix |
|---|---|
| An approved claim has no delivery operation | The outbox relay runs in the worker's `delivery` queue. Check that the worker consumes it. Reconciliation reports `missing_outbox`, `outbox_not_published` or `missing_delivery_operation` with the IDs. |
| Delivery dead-lettered with `credentials_not_configured` | The partner's `auth_secret_ref` names an environment variable that the worker cannot see. For the demo partner this is `INTAKEFLOW_PARTNER_SIM_API_TOKEN`, and the API and the worker must both have it. Fix the variable, then replay. |
| Delivery dead-lettered with `http_401` or `http_403` (`auth_failure`) | The partner refused the credentials. This is not retried, because it needs a person. Rotate or fix the secret, then replay. In the lab, check that the `auth_failure` scenario is not still active. |
| Delivery dead-lettered with `retries_exhausted` or `max_age_exceeded` | The partner kept failing beyond `INTAKEFLOW_DELIVERY_MAX_ATTEMPTS` or `…_MAX_AGE_S`. Check the partner and replay once it has recovered. The replay is safe, because it reuses the idempotency key. |
| Replay answers 409 `not_eligible` | The document is no longer eligible, for example because it was archived, rejected or superseded by a new approval. The response says why. |
| The simulated partner answers 503 `partner_sim_not_configured` | `INTAKEFLOW_PARTNER_SIM_API_TOKEN` is not set for the API process (at least 16 characters). |
| `PUT /demo/partner-scenario` answers 404 | Fault injection is off. Set `INTAKEFLOW_PARTNER_SIM_FAULT_INJECTION_ENABLED=true` in `local` or `test`. |
| The partner's URL is wrong (connect errors to `api:8000` outside Compose) | The seed takes the base URL from `INTAKEFLOW_DEMO_CLAIMS_API_URL`. Re-run the seed after changing it. |

## Webhooks

| Symptom | Cause and fix |
|---|---|
| 401 `invalid_signature` | The sender's secret differs from the API's `INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET`, or the body changed after signing (for example, re-serialized JSON). Sign the exact bytes you send. |
| 401 `stale_timestamp` | The signature is older than `INTAKEFLOW_WEBHOOK_TIMESTAMP_TOLERANCE_S` (300 s), or the clocks differ. Sign right before sending. |
| 409 `event_id_conflict` | The same `event_id` was sent with a different body. Use a new event ID for a new event. |
| An event stays `queued` | The worker must consume the `inbound` queue, which it does by default. |

## Operations

| Symptom | Cause and fix |
|---|---|
| 409 `reconciliation_running` | Only one run per tenant may be active. The response has its `run_id`. Wait for it to finish. |
| A reconciliation run stays `queued` | The worker must consume the `reconciliation` queue, which it does by default. |
| An alert is firing | Each alert in `GET /operations/metrics` carries its `value`, `threshold` and definition. Thresholds are `INTAKEFLOW_ALERT_*` ([configuration](../reference/configuration.md)). After a failure drill, `partner_availability` fires on purpose. |

## Tests and docs

| Symptom | Cause and fix |
|---|---|
| Tests fail to create a database | Tests need a Postgres where the user may `CREATE DATABASE`. Set `INTAKEFLOW_TEST_DATABASE_URL`. |
| `tests/test_docs_current.py` fails | The generated reference is out of date. Run `uv run python -m intakeflow.docsgen` and commit the result. |
| Logging tests fail when pytest runs with `-p no:logging` | Those tests use `caplog`. Run pytest without that flag. |
