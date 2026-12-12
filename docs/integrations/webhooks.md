# Inbound webhooks (M08)

Partners (fictional brokers) push claim documents to IntakeFlow with signed HTTP webhooks. This page is the contract for senders and the operating guide for the event explorer. Code: `backend/src/intakeflow/integrations/`.

## Endpoint

`POST /api/v1/webhooks/{partner_slug}`. It is authenticated only by the HMAC signature: no bearer token, and no session.

| Header | Required | Meaning |
|---|---|---|
| `Content-Type: application/json` | yes | body is one JSON object |
| `X-IntakeFlow-Timestamp` | yes | Unix seconds when the sender signed |
| `X-IntakeFlow-Signature` | yes | `v1=<hex>`. Several comma-separated `v1=` entries are accepted, for secret rotation |
| `X-IntakeFlow-Event-Id` | yes | sender's unique event ID. It must equal the body's `event_id` |

### Signature scheme (demo HMAC)

```
signed_payload = X-IntakeFlow-Timestamp + "." + raw_body_bytes
signature      = "v1=" + hex(HMAC-SHA256(partner_secret, signed_payload))
```

- Verification uses a constant-time comparison over the exact raw bytes, before any JSON parsing.
- A timestamp more than `INTAKEFLOW_WEBHOOK_TIMESTAMP_TOLERANCE_S` away from server time (default 300 s, in either direction) is refused. A request captured and replayed later therefore fails, even though its signature is valid.
- The event ID is covered by the signature because it sits inside the signed body. The header copy must match it, so an attacker cannot re-label a captured request to get past dedupe.
- Secrets never live in the database. `partners.inbound_hmac_secret_ref` names an environment variable, for example `INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET`. If that variable is missing, shorter than 32 characters, or still a `change-me` placeholder, the endpoint answers **503**, so nothing is accepted unauthenticated and the partner retries later.

### Body

```json
{
  "event_id": "evt_01J9Z6Q4V8",
  "event_type": "claim.document_submitted",
  "occurred_at": "2026-10-26T12:00:00Z",
  "data": {
    "claim_reference": "CLM-2026-0001",
    "policy_reference": "POL-778812",
    "document": {
      "filename": "claim-form.pdf",
      "content_type": "application/pdf",
      "content_base64": "JVBERi0xLjQK...",
      "sha256": "optional lowercase hex of the decoded bytes"
    }
  }
}
```

Supported `event_type` values are `claim.document_submitted` and `partner.ping` (data `{"note": "..."}`, acknowledged with no business effect). Envelope fields the receiver does not know are ignored. Unknown fields inside `data` are rejected.

**Trust.** The tenant comes only from the partner row resolved from the URL. Authenticity comes only from the signature. A payload field such as `tenant_id`, `verified` or `source` changes nothing; `test_payload_claims_of_trust_are_ignored` checks this.

### Responses

| Status | Code | When | Stored? |
|---|---|---|---|
| 202 | — | new event, durably recorded with its processing job (`Location: /api/v1/events/{id}`) | event, payload, job |
| 200 | — | same `event_id` and same body hash again: the original event is returned with `"duplicate": true` | duplicate row pointing at the original; the original's `delivery_count` goes up |
| 401 | `missing_signature`, `invalid_signature`, `stale_timestamp` | authentication failed | rejected row (hash, no body), audit `denied` |
| 403 | `partner_disabled` | partner switched off | rejected row |
| 404 | `unknown_partner` | no such slug | nothing (no partner to attribute it to; logged) |
| 409 | `event_id_conflict` | same `event_id`, different body | conflict row, audit, original untouched |
| 413 | `payload_too_large` | body over `INTAKEFLOW_WEBHOOK_MAX_BODY_BYTES` (read in chunks and cut off), or decoded document over `INTAKEFLOW_MAX_UPLOAD_BYTES` | rejected row |
| 422 | `malformed_json`, `schema_invalid`, `missing_event_id`, `event_id_mismatch`, `unsupported_event_type`, `invalid_base64`, `content_hash_mismatch` | structure invalid (after authentication) | rejected row |
| 503 | `secret_unavailable`, `database_unavailable` | our side cannot verify or persist | rejected row, or nothing if the database is down |

Error bodies are RFC 9457 problem details. Validation errors list field locations and messages, never the submitted values.

**202 means "durably recorded and queued", not "processed".** The event row, its lifecycle rows, the audit row and the job are written in one transaction, which commits before the response is sent. If the commit fails, the sender gets 503 and nothing is stored, so a retry is accepted normally.

## Idempotency and business linking

| Situation | Behaviour |
|---|---|
| Same event delivered twice (or 3×) | dedupe key `(partner_id, partner_event_id)`, held by a partial unique index over the accepted states. The first delivery gets 202 and later ones get 200 with the original. One job only. |
| Sender retries after a timeout | It re-signs the same body with a new timestamp, so the body hash matches and the reply is 200 duplicate. |
| Same event ID, different payload | 409, recorded and audited. The original is never overwritten. |
| Concurrent identical deliveries | The unique index decides: exactly one 202 and the rest 200 (`test_concurrent_identical_deliveries_accept_exactly_once`). |
| Rejected delivery, then a valid retry | Rejected rows never hold the dedupe slot, so the valid retry is accepted. |
| Two different events about the same claim | **Business linking, not webhook dedupe.** Normalization serializes on `(partner, claim_reference)` with a transaction-scoped advisory lock. The first event creates the document. A later event with new content adds a version to that document (`new_version`). One with content already held only links to the existing version (`linked_existing`). One claim reference from one partner never produces two documents. |

Identical file content from *different* claims still follows the M04 policy: it is flagged as a possible duplicate and never merged.

## Event lifecycle

`received → authenticated → accepted → queued → processing → processed`. Side exits are `rejected`, `duplicate` and `conflict` (all terminal), and `retry_scheduled` for transient failures. A permanent failure, or exhausted attempts (`INTAKEFLOW_WEBHOOK_MAX_ATTEMPTS`, default 5, with full-jitter backoff), ends in `dead_lettered`. An operator moves it on with `replayed → queued` or `resolved`. Every transition is written to `lifecycle_events` (machine `inbound_event`) in the same transaction as the change.

Processing (worker job `process_inbound_event` on queue `inbound`) decodes the attachment and runs the same upload validation as M04. It then creates or links the document through `documents.service.ingest` / `add_version` with `source="webhook"` and `document_versions.inbound_event_id` for provenance. The document's own processing job is queued in the same transaction. Each step is fenced by the job's claim token, so a stale worker changes nothing.

- Permanent (dead-letter at once): unsupported or corrupt file, content mismatch, purged payload, document archived.
- Transient (retry): storage unavailable, database or Redis errors.

## Event explorer API

| Method & path | Permission | Notes |
|---|---|---|
| `GET /events` | `events:read` | filters `state`, `partner` (slug), `event_type`, `q` (partner event ID); cursor pagination |
| `GET /events/{id}` | `events:read` | auth outcome, skew, hash, attempts, errors, job, lifecycle history, repeat deliveries. `payload` is returned only with `events:read_payload`, and each view is audited. |
| `POST /events/{id}/replay` | `events:replay` | `{reason, expected_version?}`. Only `dead_lettered` events with a retained payload. 202 with a new job; previous jobs and history are kept. Stale version or wrong state gives 409. |
| `POST /events/{id}/resolve` | `events:replay` | `{reason, expected_version?}`. Closes a `dead_lettered` or `processed` event without reprocessing. |
| `GET /integrations` | `integrations:read` | partners in your tenant, with secret **references** and the webhook URL |

Rows from other tenants are 404. In the seeded roles, the integration operator can read payloads and replay. The administrator can read events but not payloads, and cannot replay. Reviewers and intake operators have no access.

## Retention

Rejected, duplicate and conflict rows never store a body, only its SHA-256 and size. Accepted events keep the payload, and the base64 document is dropped as soon as processing succeeds (the bytes now live in document storage). `service.purge_payloads` removes the remaining payload of finished events older than `INTAKEFLOW_WEBHOOK_PAYLOAD_RETENTION_DAYS` (default 30). Dead-lettered events keep theirs until resolved, because replay needs it. Purging is a function only: no scheduler runs it yet.

## Sending a test webhook

```bash
export INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET='<the same value the API has>'
cd backend && uv run python - <<'PY'
import base64, io, json, os, httpx
from pypdf import PdfWriter
from intakeflow.integrations import signing
w = PdfWriter(); w.add_blank_page(width=612, height=792); buf = io.BytesIO(); w.write(buf)
pdf = buf.getvalue()  # synthetic one-page PDF
body = json.dumps({
    "event_id": "evt_demo_0001", "event_type": "claim.document_submitted",
    "occurred_at": "2026-10-26T12:00:00Z",
    "data": {"claim_reference": "CLM-2026-0001", "document": {
        "filename": "claim.pdf", "content_type": "application/pdf",
        "content_base64": base64.b64encode(pdf).decode()}}}).encode()
h = signing.headers(os.environ["INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET"], body, "evt_demo_0001")
print(httpx.post("http://localhost:8000/api/v1/webhooks/northwind-broker", content=body, headers=h).text)
PY
```

Run the worker with `--queues processing,inbound` (this is now the default).

## Limitations

- Partners can be listed but not created or edited through the API yet (`POST/PATCH /integrations` is not built). The demo partner comes from `seed`.
- Per-partner inbound rate limiting is not implemented. Body size and a signature check before any database work bound the cost of each request.
- Unknown-partner requests are logged but not stored.
- Payload purge has no scheduler.
