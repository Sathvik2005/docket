# API usage

These are the conventions and curl examples for the IntakeFlow API. Every example was run against a local stack on 2026-10-26, and the responses shown are the real ones, shortened with `jq`. For the end-to-end flow, see the [demo walkthrough](demo-walkthrough.md). For every route, see the [endpoint reference](../reference/endpoints.md). For request and response schemas, see [openapi.json](../api/openapi.json) or the interactive docs at `http://localhost:8000/api/v1/docs`.

```bash
API=http://localhost:8000/api/v1
token() { curl -s -X POST $API/auth/dev-token -H 'content-type: application/json' \
  -d "{\"tenant\":\"${2:-acme-insurance}\",\"email\":\"$1\"}" | jq -r .access_token; }
INTAKE=$(token intake@acme.example)
python -m intakeflow.demo samples ./samples      # synthetic files used below (run in backend/)
```

## Authentication and authorization

Send `Authorization: Bearer <token>` on every request except `/health`, `/ready`, `/auth/dev-token` and the signed webhook endpoint. The server looks up the user, tenant and permissions from the token's subject. A request body cannot change them. The [auth and roles guide](auth-and-roles.md) describes the local token mechanism and the roles.

```bash
curl -s $API/documents | jq -c .
# 401 {"type":"https://intakeflow.local/problems/unauthenticated","title":"Authentication required",
#      "status":401,"code":"unauthenticated","detail":null,"correlation_id":"a9c7…"}

curl -s -X POST $API/operations/reconciliation -H "Authorization: Bearer $(token reviewer@acme.example)" | jq -c '{status,code}'
# 403 {"status":403,"code":"forbidden"}       (the denial is also written to the audit log)

curl -s $API/documents/$ACME_DOC -H "Authorization: Bearer $(token reviewer@globex.example globex-claims)" | jq -c '{status,code}'
# 404 {"status":404,"code":"not_found"}       (another tenant's record looks like a missing one)
```

## Errors

Errors use `application/problem+json` (RFC 9457) with a stable `code`. Branch on `code`, not on `title`. The [error-code reference](../reference/error-codes.md) is generated from the source and lists every code with its status. `title` and `detail` never contain document content or secrets. Every error carries the request's `correlation_id`.

```bash
printf 'hello' > note.pdf
curl -s -X POST $API/documents -H "Authorization: Bearer $INTAKE" -F file=@note.pdf | jq -c '{status,code,title}'
# 415 {"status":415,"code":"unsupported_media_type","title":"File content is not a supported format"}

curl -s "$API/documents?limit=500" -H "Authorization: Bearer $INTAKE" | jq -c '{status,code,errors: (.errors|length)}'
# 422 {"status":422,"code":"validation_failed","errors":1}
```

## Correlation IDs

Send `X-Correlation-ID` to choose the ID, or let the server generate one. The response always echoes it. The ID appears in logs, audit events, jobs and delivery attempts, and `GET /documents/{id}/trace` lists the IDs of every step.

```bash
curl -s -D - -o /dev/null $API/health -H "X-Correlation-ID: demo-req-0001" | grep -i correlation
# x-correlation-id: demo-req-0001
```

## Pagination

List endpoints use cursors: `?limit=` (at most 200) returns `{"items": [...], "next_cursor": "…"}`. Pass `next_cursor` back as `?cursor=` until it is `null`. Cursors are opaque, and a tampered cursor gets 400 `invalid_cursor`.

```bash
P=$(curl -s "$API/documents?limit=2" -H "Authorization: Bearer $INTAKE")
curl -s "$API/documents?limit=2&cursor=$(echo $P | jq -r .next_cursor)" -H "Authorization: Bearer $INTAKE" | jq '.items | length'
# 2
```

## Asynchronous processing (202)

`202 Accepted` means the request was durably recorded with the job that will do the work. It does not mean the work succeeded. The response carries a `Location` to poll. Uploads, new versions, reprocessing, webhook events, delivery replays and reconciliation runs all behave this way.

```bash
curl -s -D - -X POST $API/documents -H "Authorization: Bearer $INTAKE" \
  -H "Idempotency-Key: ex-key-0001" -F file=@samples/claim-clean.pdf -F external_reference=BRK-2026-0001
# HTTP/1.1 202 Accepted
# location: /api/v1/documents/cabc9d9e-…
# {"id":"cabc9d9e-…","status":"queued","processing_state":"queued","review_state":"not_started","delivery_state":"not_ready",…}

curl -s $API/documents/cabc9d9e-… -H "Authorization: Bearer $INTAKE" | jq -c '{processing_state,review_state,delivery_state}'
# {"processing_state":"processed","review_state":"review_required","delivery_state":"not_ready"}
```

A document has three separate states: `processing_state`, `review_state` and `delivery_state`. `status` is a summary derived from them for lists.

## Idempotency

`POST /documents` and `POST /deliveries/{id}/replay` accept an `Idempotency-Key` header of 8 to 128 characters (`A-Z a-z 0-9 . _ : -`).

- A repeat with the same key and the same request returns the original response, with status 200 and `Idempotent-Replayed: true`.
- The same key with a different request gets 409 `idempotency_conflict`.
- While the first request is still running, a repeat gets 409 `idempotency_in_progress`.

```bash
curl -s -D - -o /dev/null -X POST $API/documents -H "Authorization: Bearer $INTAKE" \
  -H "Idempotency-Key: ex-key-0001" -F file=@samples/claim-clean.pdf | grep -iE '^HTTP|replayed'
# HTTP/1.1 200 OK
# idempotent-replayed: true

curl -s -X POST $API/documents -H "Authorization: Bearer $INTAKE" \
  -H "Idempotency-Key: ex-key-0001" -F file=@samples/claim-package.pdf | jq -c '{status,code}'
# 409 {"status":409,"code":"idempotency_conflict"}
```

Other layers deduplicate in their own way:

- **Webhooks** are deduplicated on partner plus `event_id`. An exact repeat gets 200 duplicate, and the same ID with a different body gets 409 `event_id_conflict`. See [webhooks](../integrations/webhooks.md).
- **Deliveries** carry a stable `Idempotency-Key` derived from the business operation and the destination. Retries and replays reuse it, so the partner returns its original outcome instead of creating a second claim.
- **Identical file content** uploaded under different keys is a business-level duplicate. It is flagged with `possible_duplicate_of` and never merged.

## Optimistic concurrency

Review tasks carry a `version`. Claim, field edits and decisions send `expected_version`, and a stale version gets 409 `conflict_stale_version`. This means a reviewer working from an old copy cannot silently overwrite a newer decision.

```bash
REVIEWER=$(token reviewer@acme.example)
TASK=$(curl -s $API/reviews -H "Authorization: Bearer $REVIEWER" | jq -r '.items[0].id')
V=$(curl -s $API/reviews/$TASK -H "Authorization: Bearer $REVIEWER" | jq .task.version)
V=$(curl -s -X POST $API/reviews/$TASK/claim -H "Authorization: Bearer $REVIEWER" \
  -H 'content-type: application/json' -d "{\"expected_version\":$V}" | jq .task.version)
curl -s -X POST $API/reviews/$TASK/decision -H "Authorization: Bearer $REVIEWER" \
  -H 'content-type: application/json' -d "{\"decision\":\"approve\",\"expected_version\":$V}" | jq -c .task.outcome
# "approve"
```

Correcting a field (`PATCH /reviews/{task}/fields/{field_id}` with `{value, reason, expected_version}`) revalidates the record and returns the task with its new `eligible` flag and `blockers`. Step 6 of the [walkthrough](demo-walkthrough.md) shows this.

## Deliveries, replay and reconciliation

```bash
OPS=$(token integrations@acme.example)
curl -s "$API/deliveries?state=dead_lettered" -H "Authorization: Bearer $OPS" | jq -c '[.items[] | {id, attempts, last_error_code}]'
curl -s -X POST $API/deliveries/$OP/replay -H "Authorization: Bearer $OPS" -H 'content-type: application/json' \
  -H "Idempotency-Key: replay-0001" -d '{"reason":"Partner outage over; replaying"}' | jq -c '.operation | {state, replay_count}'
# 202 {"state":"ready","replay_count":1}

curl -s -X POST $API/operations/reconciliation -H "Authorization: Bearer $OPS" | jq -r .run.id   # 202, queued
curl -s $API/operations/reconciliation/runs/$RUN -H "Authorization: Bearer $OPS" | jq -c '{status: .run.status, findings: (.findings | length)}'
curl -s "$API/operations/metrics?window=1h" -H "Authorization: Bearer $OPS" | jq '.workflow.delivery_success_rate'
# {"value":1.0,"numerator":5,"denominator":5,"unit":"ratio","definition":"Operations delivered in the window / …"}
```

Each metric carries its own definition and window. A replay rechecks eligibility, records the operator and the reason, keeps the earlier attempts and reuses the idempotency key.

## Sending a signed webhook

```bash
cd backend
uv run python -m intakeflow.demo sign ../samples/webhook-claim.json --event-id evt_demo_0001
# -H 'X-IntakeFlow-Timestamp: 1793…' -H 'X-IntakeFlow-Signature: v1=…' -H 'X-IntakeFlow-Event-Id: evt_demo_0001'
eval curl -s -X POST $API/webhooks/northwind-broker -H "'content-type: application/json'" \
  $(uv run python -m intakeflow.demo sign ../samples/webhook-claim.json --event-id evt_demo_0001) \
  --data-binary @../samples/webhook-claim.json
# 202 the first time, 200 (duplicate) after that
```

The signer reads `INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET` from the environment and must use the same value as the API. Signatures expire after `INTAKEFLOW_WEBHOOK_TIMESTAMP_TOLERANCE_S` (300 s), so sign right before sending.
