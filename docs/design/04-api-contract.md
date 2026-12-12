# 04 — API Contract (draft)

Base path `/api/v1`. JSON only, except uploads (`multipart/form-data`) and downloads. The OpenAPI document served at `/api/v1/openapi.json` is the authoritative contract once each milestone lands; this page is the design intent.

## Conventions

- **Auth:** `Authorization: Bearer <token>`. Local mode issues HMAC-signed short-lived tokens via `POST /api/v1/auth/dev-token` (only when `AUTH_MODE=local`). Identity, roles and tenant come from the token's server-side user lookup, never from request bodies.
- **Correlation:** `X-Correlation-ID` accepted (validated) or generated; always echoed in the response.
- **Errors:** RFC 9457 problem details: `{"type","title","status","code","detail","correlation_id"}`. `detail` never contains document contents or secrets. Stable `code` values, e.g. `validation_failed`, `unsupported_media_type`, `payload_too_large`, `not_found`, `forbidden`, `conflict_stale_version`, `idempotency_conflict`, `not_eligible`.
- **Pagination:** cursor-based. `?limit=50&cursor=<opaque>` → `{"items":[…],"next_cursor":…}`. Max limit 200.
- **Concurrency:** mutable resources return `version`; mutating requests send `If-Match: <version>` (or `expected_version` in body); mismatch ⇒ 409 `conflict_stale_version`.
- **Async semantics:** operations that enqueue work return **202** with the resource and its current state plus a `Location` to poll. 202 means "durably recorded", not "succeeded".
- **Idempotent creation:** `POST /documents` and `/deliveries/{id}/replay` accept `Idempotency-Key`; a repeat with the same key and same request hash returns the original response, with a different hash returns 409 `idempotency_conflict`.

## Endpoints

The generated [endpoint reference](../reference/endpoints.md) is the authoritative list (it is rebuilt from the app and checked by a test); this table records the design intent and the notes behind each resource.

| Method & path | Permission | Notes |
|---|---|---|
| `GET /health` | none | liveness: process is up. Never touches dependencies. |
| `GET /ready` | none | 200 when DB + storage OK; 503 otherwise. Redis reported as `degraded`. |
| `GET /me` | authenticated | user, tenant, roles, permissions. |
| `POST /auth/dev-token` | none (local mode only) | `{email}` → token. 404 when `AUTH_MODE≠local`. |
| `POST /documents` | `documents:upload` | multipart `file`, optional `external_reference`. 202 → document + version + `processing_state=queued`. 413/415/422 on validation failures. |
| `GET /documents` | `documents:read` | filters: `status`, `document_type`, `q` (reference), `created_from/to`. |
| `GET /documents/{id}` | `documents:read` | derived status, three states, current result summary, duplicate flag. |
| `GET /documents/{id}/versions` | `documents:read` | versions with processing attempts. |
| `POST /documents/{id}/versions` | `documents:upload` | upload a corrected file as a new version. |
| `GET /documents/{id}/versions/{vid}/content` | `documents:download` | streams the file; audit-logged. |
| `POST /documents/{id}/process` | `documents:reprocess` | new attempt on current (or given) version; previous result preserved. 202. |
| `GET /documents/{id}/timeline` | `documents:read` | lifecycle + audit events merged. |
| `GET /reviews` | `reviews:read` | queue; filter `status`, `assignee=me`. |
| `GET /reviews/{id}` | `reviews:read` | task, fields with confidence/validation/evidence, history. |
| `POST /reviews/{id}/claim` / `release` | `reviews:decide` | optimistic concurrency. |
| `PATCH /reviews/{id}/fields/{field_id}` | `reviews:decide` | `{value, reason?, expected_version}` → revalidated task. Fields are addressed by extracted-field ID because a package can hold several instances with the same field names. Sending the extracted value confirms it. |
| `POST /reviews/{id}/decision` | `reviews:decide` | `{decision, reason_code?, comment?, expected_version, overrides?: [{key, reason}]}`. Approve fails 422 `not_eligible` with `blockers[]` (each with `key`, `code`, `overridable`, `override_permission`) while mandatory conditions are open. |
| `GET/POST /schemas` | `schemas:read` / `schemas:manage` | create draft version. |
| `POST /schemas/{id}/versions/{n}/activate` | `schemas:manage` | validates config first. |
| `GET /integrations` | `integrations:read` | partners; secrets referenced by name, never returned. Partners are configured by the seed (no create/update endpoint yet; see known limitations). |
| `POST /webhooks/{partner_slug}` | HMAC signature | headers `X-IntakeFlow-Timestamp`, `X-IntakeFlow-Signature: v1=<hex>`, `X-IntakeFlow-Event-Id`. 202 new, 200 duplicate, 401 bad sig/stale, 409 id reuse with different body, 413, 422. |
| `GET /events` / `GET /events/{id}` | `events:read` | inbound events; payload visible only with `events:read_payload`. |
| `POST /events/{id}/replay` | `events:replay` | reason required. |
| `POST /events/{id}/resolve` | `events:replay` | close a dead-lettered or processed event manually, with a reason. |
| `GET /deliveries` / `GET /deliveries/{id}` | `deliveries:read` | attempts, next retry, eligibility. |
| `POST /deliveries/{id}/replay` | `deliveries:replay` | `{reason}`; rechecks eligibility; same idempotency key. |
| `POST /operations/reconciliation` | `operations:reconcile` | 202 → queued run (409 `reconciliation_running` while one is active). `GET /operations/reconciliation/runs`, `/runs/{id}` and `/findings` (`operations:read`) list runs and findings. |
| `GET /operations/metrics` | `operations:read` | metrics with explicit `window` (1h, 24h, 7d), each with its definition; workflow rates, usage by kind, latest offline evaluation, alerts. |
| `GET /documents/{id}/trace` | `documents:read` | end-to-end steps with correlation IDs and links; IDs and states only. |
| `GET /audit-events` | `audit:read` | filter by entity, actor, action, correlation ID. |

Simulated partner (local only, separate router `/sim/partner`): `POST /claims` (requires `Authorization` + `Idempotency-Key`), `GET /claims/{claim_number}`, `GET /_status` (test-only receipts), `PUT /_scenario` (fault injection; 404 unless enabled).

## Example: upload

```http
POST /api/v1/documents
Authorization: Bearer eyJ…
Idempotency-Key: 3f1c…
Content-Type: multipart/form-data; boundary=…

→ 202 Accepted
Location: /api/v1/documents/7b0e…
{
  "id": "7b0e…",
  "status": "queued",
  "processing_state": "queued",
  "review_state": "not_started",
  "delivery_state": "not_ready",
  "current_version": {"id": "c2a9…", "version_number": 1, "sha256": "9f2…", "mime_type": "application/pdf"},
  "possible_duplicate_of": null,
  "correlation_id": "req-5d9…"
}
```
