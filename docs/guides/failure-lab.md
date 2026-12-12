# Failure laboratory

The failure lab makes the simulated claims API misbehave on purpose, so you can watch IntakeFlow recover. It works only when `INTAKEFLOW_ENVIRONMENT` is `local` or `test` and `INTAKEFLOW_PARTNER_SIM_FAULT_INJECTION_ENABLED=true`. In any other environment the scenario endpoint answers 404. All data is synthetic. The partner-side contract is described in [partner-sim.md](../partner-sim.md).

## Setting a scenario

You can set a scenario in three ways:

- **Console:** open *Settings and demo scenarios* as `admin@acme.example`.
- **API, through IntakeFlow:** `PUT /api/v1/demo/partner-scenario` (permission `demo:manage`). The partner token stays on the server.
- **Directly on the partner:** `PUT /sim/partner/_scenario` with the partner token.

```bash
ADMIN=$(token admin@acme.example)          # token() is defined in api-usage.md
scenario() { curl -s -X PUT $API/demo/partner-scenario -H "Authorization: Bearer $ADMIN" \
  -H 'content-type: application/json' -d "$1"; }
scenario '{"mode":"server_error","fail_count":2}'     # 500 twice, then recover
curl -s $API/demo/partner-status -H "Authorization: Bearer $ADMIN" | jq .scenario
scenario '{"mode":"success"}'                         # clear it
```

Scenario fields:

- `mode` chooses the fault.
- `fail_count` faults the next N submissions, then recovers.
- `duration_s` faults for a period of time.
- `retry_after_s` sets the `Retry-After` for `rate_limited` and `outage`.
- `status_code` (500, 502, 503 or 504) applies to `server_error`.
- `delay_ms` applies to `slow` and `commit_then_timeout`.

Only one scenario is active at a time. Each change is audited as `demo.partner_scenario_set`.

Then approve a claim (see the [walkthrough](demo-walkthrough.md)) and watch the delivery in the console (*Delivery operations* and *Delivery detail*) or with `GET /api/v1/deliveries/{id}`.

## What each fault does, and what IntakeFlow does about it

Each delivery attempt is classified by `delivery/worker.py: classify` and `send`. Retryable outcomes back off exponentially with full jitter, starting at `INTAKEFLOW_DELIVERY_RETRY_BASE_S` and capped at `…_RETRY_CAP_S`. Every operation is bounded by `INTAKEFLOW_DELIVERY_MAX_ATTEMPTS` and `…_MAX_AGE_S`, and reaching either bound dead-letters it.

| `mode` | Partner does | Attempt outcome | IntakeFlow does | Automated evidence |
|---|---|---|---|---|
| `success` | accepts, `201` and receipt | `success` | delivered, receipt stored | `test_approved_claim_is_delivered_with_exact_contract` |
| `rate_limited` | `429` + `Retry-After` | `rate_limited` | waits `Retry-After` (capped by `…_RETRY_AFTER_CAP_S`), retries | `test_rate_limited_honours_retry_after_within_the_cap` |
| `server_error` | `5xx` | `transient` | retries with backoff | `test_server_errors_are_retried_with_backoff_then_succeed` |
| `outage` | `503` + `Retry-After` for `duration_s` | `transient` | retries until it recovers or the max age is reached, then dead-letters | `test_outage_longer_than_the_max_age_dead_letters` |
| `slow` | waits `delay_ms`, then accepts | `success` if within the read timeout, else `unknown` | an unknown outcome is retried with the same key | `test_commit_then_timeout_is_unknown_and_the_retry_creates_no_duplicate` |
| `commit_then_timeout` | commits, then answers too late | `unknown` | retries with the same idempotency key; the partner returns the stored claim, with no duplicate | same as above |
| `connection_reset` | cuts the response off | `unknown` (the request was sent) | retries with the same key | `test_connection_reset_is_retried` |
| `invalid_response` | commits, returns broken JSON | `unknown` (`unparseable_receipt`) | retries with the same key; the stored response completes it | `test_invalid_response_after_commit_is_retried_without_duplicate` |
| `auth_failure` | `401` with the right token | `auth` | dead-letters immediately for investigation, with no blind retries | `test_auth_failure_is_not_retried` |
| (any 4xx such as 409 or 422) | permanent rejection | `permanent` | dead-letters immediately; an unchanged payload is not retried | `test_poison_delivery_dead_letters_without_blocking_other_claims` |

A connect failure (the partner is down, so nothing was sent) is `transient`. A read timeout or reset after the request was sent is `unknown`, because the partner may have committed it. IntakeFlow never assumes it did not. The stable idempotency key makes the retry safe.

**Dead letter and replay.** A dead-lettered operation appears in the console under *Failures and dead letters*. An integration operator can replay it with a reason (`POST /deliveries/{id}/replay`). Before a replay, the operation's eligibility is checked again. The replay reuses the idempotency key and keeps the earlier attempts. Step 8 of the [walkthrough](demo-walkthrough.md) shows the full cycle live.

**Reconciliation.** After a failure drill, run `POST /operations/reconciliation`. It compares approvals, delivery records and the partner's receipts, and reports any discrepancy as a finding. Its only automatic change is the safe one: a delivered operation that the partner confirmed moves to `reconciled`. [M11](../milestones/M11.md) lists every finding kind.

## Inbound failures

Send these with `python -m intakeflow.demo sign` (see [API usage](api-usage.md#sending-a-signed-webhook)):

- **Wrong secret or an altered body:** 401 `invalid_signature`.
- **A signature older than 300 s:** 401 `stale_timestamp`.
- **The same event twice:** the repeat gets 200 duplicate.
- **The same `event_id` with a different body:** 409 `event_id_conflict`.

An event whose processing keeps failing is dead-lettered after `INTAKEFLOW_WEBHOOK_MAX_ATTEMPTS`. It appears in the event explorer, where an integration operator can replay it or resolve it manually with a reason. See [webhooks](../integrations/webhooks.md) for the full table.

## The automated version

The same drills run in the test suite against a live uvicorn process of the simulated partner:

```bash
cd backend && uv run pytest tests/delivery tests/partner_sim tests/integrations -q
```

[M13](../milestones/M13.md) maps each adversarial test to the risk it covers. That includes worker crashes, database interruptions, a Redis outage, concurrent replays, stale workers and a seeded randomized workflow that checks 8 invariants.
