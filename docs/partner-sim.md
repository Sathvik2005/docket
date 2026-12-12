# Simulated partner and failure laboratory (Prompt 10, partner side)

The simulated partner stands in for the downstream claims-management API that IntakeFlow delivers approved claims to. It lives in `backend/src/intakeflow/partner_sim/`, has its own tables (`sim_*`, migration `b001`) and its own settings, and shares nothing with the rest of the app except the database server. The delivery worker (M09) must reach it over real HTTP so the network path is exercised.

It is **local/test only**. The main app mounts `intakeflow.partner_sim.router` at `/sim/partner` when `INTAKEFLOW_ENVIRONMENT` is `local` or `test`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `INTAKEFLOW_PARTNER_SIM_API_TOKEN` | unset | Bearer token the partner expects (min 16 chars). While unset, every endpoint answers `503 partner_sim_not_configured` rather than accepting unauthenticated traffic. Values starting with `change-me` are refused. |
| `INTAKEFLOW_PARTNER_SIM_FAULT_INJECTION_ENABLED` | `false` | Allows `/_scenario`. Has effect only when the environment is `local` or `test`. |
| `INTAKEFLOW_PARTNER_SIM_MAX_DELAY_MS` | `30000` | Cap on any injected delay (max 120000). |
| `INTAKEFLOW_PARTNER_SIM_MAX_BODY_BYTES` | `65536` | Larger claim bodies get 413. |

Both fault-injection conditions are checked on **every request**, not only when a scenario is set: if injection is turned off or the environment changes, a scenario still stored in `sim_scenarios` is ignored.

## Endpoints

All require `Authorization: Bearer <token>`. Errors are RFC 9457 problem details and never echo submitted values.

| Endpoint | Behaviour |
|---|---|
| `POST /claims` | Requires `Idempotency-Key` (8–128 chars of `A-Z a-z 0-9 . _ : -`). Validates the record, persists claim + idempotency record + request-log row in one transaction, returns `201` with the receipt. |
| `GET /claims/{claim_number}` | The stored claim, or `404 claim_not_found`. |
| `GET /_status` | Test-only receipts: claim count, receipts (claim number, document, idempotency key, correlation ID), `duplicate_external_document_ids`, request counts by outcome, active scenario. Filters: `external_document_id`, `idempotency_key`, `limit` (1–500). `404` outside local/test. |
| `GET /_scenario`, `PUT /_scenario` | Read or replace the fault-injection scenario. `404` unless injection is allowed (checked before body validation, so a disabled endpoint can't be probed). |

### Claim record (`POST /claims` body)

Unknown fields are rejected (`422`) so drift between the delivery payload and the partner shows up immediately.

```json
{
  "external_document_id": "doc-0001",
  "claim_reference": "CLM-2026-0001",
  "policy_reference": "POL-778812",
  "incident_date": "2026-09-14",
  "claim_amount": "1250.00",
  "currency": "USD",
  "claimant_name": "Avery Quinn",
  "source_document_type": "claim_form"
}
```

Rules: references `^[A-Z0-9][A-Z0-9-]{3,39}$`; `incident_date` not in the future (UTC); `claim_amount` > 0, ≤ 10,000,000, at most 2 decimal places; `currency` three upper-case letters; `claimant_name` 1–200 chars; `source_document_type` lower snake case.

Response `201`:

```json
{"claim_number": "SIM-3F1A0C9B7D2E4A11", "status": "accepted", "external_document_id": "doc-0001",
 "claim_reference": "CLM-2026-0001", "received_at": "2026-10-26T06:40:00.123456Z"}
```

The claim number is derived from the idempotency key (`SIM-` + first 16 hex of its SHA-256), so responses are deterministic per key.

### Idempotency semantics

| Situation | Response | Business effect |
|---|---|---|
| New key | `201`, receipt | one claim created |
| Same key, same body (key order and whitespace ignored: the hash is over canonical JSON) | original status and body, header `Idempotent-Replayed: true` | none |
| Same key, different body | `409 idempotency_key_reused` | none; the stored result is unchanged |
| Concurrent requests with the same key | one `201`, the rest replays | one claim (transaction-scoped advisory lock on the key) |
| Invalid record (`400`/`422`) | error | none, and the key is **not** stored, so a corrected record may reuse it |
| Different keys for the same document | `201` each | two claims. A real partner can't know these are the same operation; `_status.duplicate_external_document_ids` exposes it for reconciliation. This is why IntakeFlow must reuse the same key for retries and replays (design 03 `delivery_operations.idempotency_key`). |

## Fault scenarios

`PUT /sim/partner/_scenario` with:

| Field | Default | Meaning |
|---|---|---|
| `mode` | required | see table below |
| `fail_count` | none (until changed) | fault the next N claim submissions, then recover. Decremented by one atomic `UPDATE`, so exactly N requests are faulted even under concurrency. |
| `duration_s` | none | fault until this many seconds from now, then recover |
| `retry_after_s` | 2 | `Retry-After` for `rate_limited` and `outage` |
| `status_code` | 500 | `500`, `502`, `503` or `504` for `server_error` |
| `delay_ms` | 2000 | delay for `slow` and `commit_then_timeout` (≤ `MAX_DELAY_MS`) |

Faults apply only to `POST /claims` from authenticated callers with a well-formed key; `GET /claims/*` and `/_status` always answer, so evidence can be collected during an outage.

| Prompt 10 scenario | `mode` | Partner behaviour | Persisted? |
|---|---|---|---|
| Successful response | `success` (clears the scenario) | normal processing | yes |
| HTTP 429 with Retry-After | `rate_limited` | `429`, `Retry-After: retry_after_s` | no |
| HTTP 500 | `server_error` | configured 5xx | no |
| Slow response | `slow` | waits `delay_ms`, then processes normally (if the caller gave up, the claim is still created: an unknown outcome) | yes |
| Connection reset / transport failure | `connection_reset` | sends a status line and part of a body, then closes the connection: the client gets a transport error (httpx `RemoteProtocolError`), not an HTTP status | no |
| Invalid response payload | `invalid_response` | commits the claim, then returns a truncated, unparseable JSON body | yes |
| Duplicate request | (no mode needed) | idempotency, see above | once |
| Authentication failure | `auth_failure` | `401` even with the right token (e.g. rotated credentials) | no |
| Temporary outage | `outage` with `duration_s` (or `fail_count`) | `503` + `Retry-After` until it expires | no |
| Recovery after N failures | any failing mode with `fail_count: N` | N faults, then normal | from N+1 |
| Commit then timeout | `commit_then_timeout` | commits, then delays the response by `delay_ms` (past the caller's timeout); a retry with the same key gets the stored response | yes |

Example: "500 twice, then succeed":

```bash
curl -s -X PUT localhost:8000/sim/partner/_scenario -H "Authorization: Bearer $SIM_TOKEN" \
  -H 'content-type: application/json' -d '{"mode":"server_error","fail_count":2}'
```

Every submission is recorded in `sim_request_log` with its outcome (`accepted`, `replayed`, `conflict`, `fault`, `invalid_body`, `invalid_json`, `payload_too_large`, `bad_idempotency_key`, `unauthorized`), status code (null for a cut-off connection), scenario mode and correlation ID, so attempt counts can be verified from the partner side. Request bodies are never logged or stored outside the accepted claim.

## Prompt 10 demonstration scenarios: status

The nine demonstrations are end-to-end: they need the delivery engine (M09) on the IntakeFlow side. This track delivers the partner side and proves it with automated tests; the end-to-end evidence is recorded when M09 lands.

| # | Demonstration | Partner side (this track) | End to end |
|---|---|---|---|
| 1 | Approved and delivered | `test_valid_claim_is_accepted_and_readable` | PASS `test_approved_claim_is_delivered_with_exact_contract` |
| 2 | 429, rescheduled | `test_rate_limited_returns_429_with_retry_after` | PASS `test_rate_limited_honours_retry_after_within_the_cap` |
| 3 | 500 twice, then success | `test_recovers_after_configured_number_of_failures` | PASS `test_server_errors_are_retried_with_backoff_then_succeed` |
| 4 | Commit then response timeout | `test_commit_then_timeout_persists_and_retry_returns_the_stored_result` | PASS `test_commit_then_timeout_is_unknown_and_the_retry_creates_no_duplicate` |
| 5 | Same webhook multiple times | inbound side, not the partner (M08) | PASS (Track D webhook dedupe tests) |
| 6 | Retries exhausted, DLQ | `outage` without limit (`test_outage_returns_503_until_changed`) | PASS `test_retries_exhausted_go_to_the_dead_letter_queue` |
| 7 | Operator replays safely | replays with the same key: `test_repeat_with_same_key_and_body_returns_original_response` | PASS `test_operator_replay_reuses_the_key_and_is_permission_checked` |
| 8 | Stale worker overwrite | IntakeFlow-side fencing, not the partner | PASS `test_stale_worker_cannot_overwrite_a_newer_claim` |
| 9 | Unavailable until retry-age limit | `outage` with `duration_s` longer than the max age | PASS `test_outage_longer_than_the_max_age_dead_letters` |

## Guarantees and limits

- The partner guarantees at most one claim per idempotency key. It cannot detect the same business operation sent under different keys; it only reports it.
- `connection_reset` is a cut-off response rather than a TCP RST, because ASGI gives the app no access to the socket. Clients see the same thing: a transport error with no usable status. Uvicorn logs one "returned without completing response" line for it.
- `slow` and `commit_then_timeout` hold a server coroutine for the delay; `MAX_DELAY_MS` bounds this.
- Scenarios are global to the sim (one active scenario), not per caller.
