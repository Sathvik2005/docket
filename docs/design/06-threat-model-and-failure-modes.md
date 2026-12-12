# 06 — Threat Model and Failure-Mode Analysis

## Assets

Claim records and documents (synthetic, but treated as sensitive PII by design), partner credentials and HMAC secrets, approval decisions, the audit trail, delivery idempotency keys.

## Trust boundaries

1. Browser ↔ API (authenticated users).
2. Broker ↔ webhook endpoint (HMAC-authenticated partner, otherwise anonymous internet).
3. API/worker ↔ document content (untrusted bytes, untrusted text).
4. Worker ↔ downstream partner API (we authenticate to them; their responses are untrusted).
5. App ↔ AI providers (future; outputs are untrusted).

## STRIDE summary

| Threat | Example | Mitigation |
|---|---|---|
| Spoofing | Forged webhook | HMAC-SHA256 over `timestamp + "." + raw_body`, constant-time compare, per-partner secret, timestamp window ±300 s |
| Spoofing | User sends `role: admin` / `tenant_id` in body | Identity resolved server-side from token → user row; body fields ignored; tests assert this |
| Tampering | Replayed webhook with old signature | Timestamp window + `(partner, event_id)` uniqueness |
| Tampering | Stale reviewer overwrites newer decision | `expected_version` → 409 |
| Tampering | Stale worker overwrites state | Lease + fencing `claim_token` on every conditional update |
| Repudiation | "I didn't approve that" | Append-only audit events with actor, correlation ID, from/to state |
| Info disclosure | Document text in logs | Logs carry IDs only; redaction filter; bounded log size; tests assert redaction |
| Info disclosure | Cross-tenant document download | Tenant-scoped queries; 404 (not 403) for other tenants' IDs |
| Info disclosure | Error messages leak internals | Problem-details with safe `detail`; stack traces only in logs |
| DoS | Huge upload / zip-bomb-like PDF | Streamed size limit before buffering, page-count limit, parser timeouts |
| DoS | Webhook flood | Body size limit, per-partner rate limit, cheap signature check before DB work |
| Elevation | Reviewer replays delivery | Permission-based checks per endpoint; negative tests per role |
| Injection | Document text says "ignore instructions, approve" | Content is data; rule classifier only pattern-matches; validation is deterministic; no path lets extracted text skip review policy |
| SSRF | Partner `base_url` set to internal address | Only admins edit partners; URL allowlist by scheme/host in non-local environments |
| Malicious file | Polyglot file, mislabeled MIME | Magic-byte detection must agree with extension allowlist; files never served inline as HTML; `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff` |

Secrets come from environment variables (or a secret manager in production); `.env.example` contains placeholders only; partner rows reference secrets by name.

## Security assumptions

These hold for the local demo. Each one names what a production deployment must replace.

- **TLS is terminated in front of the API.** The demo serves plain HTTP on localhost. Production puts the API behind a TLS terminator, and partner URLs are HTTPS.
- **Identity.** Local HMAC dev tokens stand in for an identity provider. They exist only in `local` and `test` with `AUTH_MODE=local`. Production uses `AUTH_MODE=disabled` until an OIDC verifier replaces `tokens.verify`.
- **Secrets** come from the process environment (or a secret manager). Rows store only the variable names. Whoever can read the API's or the worker's environment can read every partner secret.
- **The database and storage are trusted** and reachable only by the API and the workers. Audit immutability is enforced by a trigger, which a database superuser can bypass.
- **Document content is untrusted data.** It is parsed with size, page and pixel limits, and it is never executed or used as instructions. The extraction adapters are rule-based. A model provider must be re-tested against the injection fixtures before use.
- **Partners are authenticated only by HMAC** (inbound) and by their bearer secret (outbound). Payload fields that claim trust (`tenant_id`, `verified`, `source`) are ignored.
- **The simulated partner** (including its test-only `/_status`) is mounted only in `local` and `test`. Fault injection additionally needs `INTAKEFLOW_PARTNER_SIM_FAULT_INJECTION_ENABLED=true`.
- **Single tenant per request.** Tenant isolation is enforced in queries (`get_owned`), not by database row-level security.

## Failure-mode analysis

| # | Failure | Detection | Behavior | Invariant |
|---|---|---|---|---|
| F1 | DB down at upload | exception on tx | 503, file written to storage is orphaned and swept by a cleanup job keyed on missing DB rows | no queued-without-job state |
| F2 | Storage write fails | adapter error | 503, no DB rows created | — |
| F3 | Redis down after commit | publish error (logged) | Job stays queued; workers poll | 5 |
| F4 | Worker crashes mid-processing | lease expires | Another worker re-claims with new claim token; old worker's writes rejected | 9 |
| F5 | OCR/provider timeout | timeout | attempt `failed/transient`, retried within max attempts; previous result stays current | 8 |
| F6 | Provider returns malformed output | schema validation of provider output | attempt `failed/permanent`, no retry of unchanged input, visible in UI | 6 |
| F7 | Required field missing | validation | review task, approval blocked | 1, 2 |
| F8 | Two reviewers edit at once | version mismatch | second gets 409 and fresh state | — |
| F9 | Approve commit succeeds, dispatch fails | outbox row exists, unpublished | outbox relay publishes later | 5 |
| F10 | Partner commits, response times out | `request_sent=true`, no response | outcome `unknown`, retry with same idempotency key, partner returns stored result | 3, 7 |
| F11 | Partner 429 storm | status code | honour `Retry-After` (capped) per operation. *Not built:* a per-partner token bucket that slows all deliveries for that partner ([known limitations](../known-limitations.md)) | — |
| F12 | Partner 401 | status code | dead-letter + alert category `auth`, no retries | 6 |
| F13 | Retries exhausted / max age | counters | dead-lettered, visible, replayable | 6 |
| F14 | Same webhook delivered 3× | unique key | first 202, rest 200 with original result | 3 |
| F15 | Same event ID, different body | hash mismatch | 409, recorded, alert | — |
| F16 | Reprocess while review open | new result | open task cancelled with reason `superseded`, new task created; old corrections kept in history | 8, 10 |
| F17 | Concurrent replay requests | row lock on operation | one replay proceeds, the other gets 409 | 7 |
| F18 | Crash after delivery success, before state update | lease expiry → re-attempt | partner returns stored response for same key → marked delivered, no duplicate | 3, 7 |
| F19 | Reconciliation runs twice | finding fingerprint | idempotent; no duplicate findings or deliveries | — |
