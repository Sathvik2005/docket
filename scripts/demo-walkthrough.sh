#!/usr/bin/env bash
# IntakeFlow demo walkthrough: Receive → Process → Validate → Review → Approve → Deliver →
# Observe → Recover, driven only through the public API with curl and jq.
#
# Needs a running API and worker in a local/test environment with the seed loaded, and
# INTAKEFLOW_PARTNER_SIM_FAULT_INJECTION_ENABLED=true (for the failure steps) and
# INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET set to the API's value (for the webhook step).
# See docs/guides/demo-walkthrough.md. All data is synthetic.
#
#   API=http://localhost:8000/api/v1 scripts/demo-walkthrough.sh
set -euo pipefail

API=${API:-http://localhost:8000/api/v1}
TENANT=${TENANT:-acme-insurance}
RUN=${RUN:-$(date +%s)}          # makes idempotency keys and event IDs unique per run
SAMPLES=${SAMPLES:-$(mktemp -d)}
HERE=$(cd "$(dirname "$0")/.." && pwd)

step() { printf '\n== %s\n' "$*"; }
token() {
  curl -sf -X POST "$API/auth/dev-token" -H 'content-type: application/json' \
    -d "{\"tenant\":\"$TENANT\",\"email\":\"$1\"}" | jq -r .access_token
}
# call TOKEN METHOD PATH [curl args...]: prints the body; fails on a non-2xx status
call() {
  local t=$1 m=$2 p=$3; shift 3
  curl -sS -X "$m" "$API$p" -H "Authorization: Bearer $t" "$@" -w '\n%{http_code}' |
    { body=$(cat); code=${body##*$'\n'}; body=${body%$'\n'*};
      [[ $code == 2* ]] || { echo "HTTP $code $m $p: $body" >&2; return 1; }; echo "$body"; }
}
# status TOKEN METHOD PATH [curl args...]: prints only the HTTP status
status() {
  local t=$1 m=$2 p=$3; shift 3
  curl -s -o /dev/null -w '%{http_code}' -X "$m" "$API$p" -H "Authorization: Bearer $t" "$@"
}
# wait_for SECONDS COMMAND...: retries until the command prints a non-empty, non-null value
wait_for() {
  local limit=$1; shift
  for _ in $(seq "$((limit * 2))"); do
    out=$("$@" 2>/dev/null || true)
    [[ -n $out && $out != null ]] && { echo "$out"; return 0; }
    sleep 0.5
  done
  echo "timed out after ${limit}s" >&2; return 1
}
scenario() { call "$ADMIN" PUT /demo/partner-scenario -H 'content-type: application/json' -d "$1" >/dev/null; }

upload() {  # upload FILE KEY REF → document id
  call "$INTAKE" POST /documents -H "Idempotency-Key: $2" -F "file=@$1" \
    -F "external_reference=$3" | jq -r .id
}
task_for() {  # the active review task of a document, once processing has created it
  call "$REVIEWER" GET /reviews | jq -r --arg d "$1" '.items[] | select(.document_id == $d) | .id'
}
approve() {  # approve DOCUMENT → prints the task id
  local task v
  task=$(wait_for 30 task_for "$1")
  v=$(call "$REVIEWER" GET "/reviews/$task" | jq .task.version)
  v=$(call "$REVIEWER" POST "/reviews/$task/claim" -H 'content-type: application/json' \
    -d "{\"expected_version\":$v}" | jq .task.version)
  call "$REVIEWER" POST "/reviews/$task/decision" -H 'content-type: application/json' \
    -d "{\"decision\":\"approve\",\"expected_version\":$v}" >/dev/null
  echo "$task"
}
op_for() { call "$OPS" GET "/deliveries?document_id=$1" | jq -r '.items[0].id'; }
op_state() { call "$OPS" GET "/deliveries/$1" | jq -r .operation.state; }
op_in() {  # op_in OP STATE...: prints the state once it is one of STATE
  local s; s=$(op_state "$1"); shift
  for want in "$@"; do [[ $s == "$want" ]] && { echo "$s"; return 0; }; done
  return 1
}

INTAKE=$(token intake@acme.example)
REVIEWER=$(token reviewer@acme.example)
OPS=$(token integrations@acme.example)
ADMIN=$(token admin@acme.example)

(cd "$HERE/backend" && uv run --quiet python -m intakeflow.demo samples "$SAMPLES" >/dev/null)
scenario '{"mode":"success"}'

step "1. Upload a synthetic claim form (202 = durably queued, not processed)"
DOC=$(upload "$SAMPLES/claim-clean.pdf" "demo-$RUN-clean" "BRK-$RUN-1")
echo "document $DOC"
step "   Processing finishes asynchronously; poll the document"
wait_for 30 bash -c "curl -sf '$API/documents/$DOC' -H 'Authorization: Bearer $INTAKE' |
  jq -r 'select(.processing_state == \"processed\") | {processing_state, review_state, delivery_state} | tostring'"

step "2. Review: the claim needs approval by policy; the reviewer claims and approves it"
TASK=$(wait_for 30 task_for "$DOC")
echo "integration operator tries to approve → $(status "$OPS" POST "/reviews/$TASK/decision" \
  -H 'content-type: application/json' -d '{"decision":"approve","expected_version":1}')"
approve "$DOC" >/dev/null
call "$REVIEWER" GET "/reviews/$TASK" | jq -c '{status: .task.status, outcome: .task.outcome}'

step "3. Delivery: the outbox relay creates an operation and the worker delivers it"
OP=$(wait_for 30 op_for "$DOC")
wait_for 30 op_in "$OP" delivered reconciled >/dev/null
call "$OPS" GET "/deliveries/$OP" | jq -c '.operation | {state, attempts, receipt_reference, idempotency_key}'

step "4. Trace: every step from upload to the partner's receipt, with correlation IDs"
call "$INTAKE" GET "/documents/$DOC/trace" | jq -c '{stages: [.steps[].stage], gaps}'

step "5. Rate limit: the partner answers 429 once; the delivery is rescheduled and recovers"
scenario '{"mode":"rate_limited","fail_count":1,"retry_after_s":1}'
DOC2=$(upload "$SAMPLES/claim-package.pdf" "demo-$RUN-package" "BRK-$RUN-2")
approve "$DOC2" >/dev/null
OP2=$(wait_for 30 op_for "$DOC2")
wait_for 30 op_in "$OP2" delivered reconciled >/dev/null
call "$OPS" GET "/deliveries/$OP2" | jq -c '{state: .operation.state, attempts: [.attempts[] | {n: .attempt_number, status: .status_code, outcome}]}'

step "6. Validation: a date-of-loss after the date reported blocks approval until corrected"
DOC3=$(upload "$SAMPLES/claim-date-conflict.pdf" "demo-$RUN-conflict" "BRK-$RUN-3")
TASK3=$(wait_for 30 task_for "$DOC3")
DETAIL=$(call "$REVIEWER" GET "/reviews/$TASK3")
echo "$DETAIL" | jq -c '{eligible, blockers: [.blockers[] | .code]}'
V=$(echo "$DETAIL" | jq .task.version)
V=$(call "$REVIEWER" POST "/reviews/$TASK3/claim" -H 'content-type: application/json' \
  -d "{\"expected_version\":$V}" | jq .task.version)
FIELD=$(echo "$DETAIL" | jq -r '.results[0].fields[] | select(.name == "incident_date") | .field_id')
call "$REVIEWER" PATCH "/reviews/$TASK3/fields/$FIELD" -H 'content-type: application/json' \
  -d "{\"value\":\"2026-09-12\",\"reason\":\"Date of loss confirmed with the broker\",\"expected_version\":$V}" |
  jq -c '{eligible, blockers: [.blockers[] | .code]}'
V=$(call "$REVIEWER" GET "/reviews/$TASK3" | jq .task.version)
call "$REVIEWER" POST "/reviews/$TASK3/decision" -H 'content-type: application/json' \
  -d "{\"decision\":\"approve\",\"expected_version\":$V}" | jq -c '{status: .task.status, outcome: .task.outcome}'

step "6b. Low confidence: two different claimant names; the reviewer must confirm the value"
DOC5=$(upload "$SAMPLES/claim-low-confidence.pdf" "demo-$RUN-lowconf" "BRK-$RUN-5")
TASK5=$(wait_for 30 task_for "$DOC5")
DETAIL=$(call "$REVIEWER" GET "/reviews/$TASK5")
echo "$DETAIL" | jq -c '{blockers: [.blockers[] | .code], claimant: (.results[0].fields[] | select(.name == "claimant_name") | {extracted_value, confidence, review_reasons})}'
V=$(call "$REVIEWER" POST "/reviews/$TASK5/claim" -H 'content-type: application/json' \
  -d "{\"expected_version\":$(echo "$DETAIL" | jq .task.version)}" | jq .task.version)
FIELD=$(echo "$DETAIL" | jq -r '.results[0].fields[] | select(.name == "claimant_name") | .field_id')
VALUE=$(echo "$DETAIL" | jq -r '.results[0].fields[] | select(.name == "claimant_name") | .extracted_value')
call "$REVIEWER" PATCH "/reviews/$TASK5/fields/$FIELD" -H 'content-type: application/json' \
  -d "{\"value\":\"$VALUE\",\"reason\":\"Checked against the policy record\",\"expected_version\":$V}" |
  jq -c '{eligible, blockers: [.blockers[] | .code]}'
V=$(call "$REVIEWER" GET "/reviews/$TASK5" | jq .task.version)
# for step 6c: the partner will commit this claim, then answer after the read timeout
scenario "{\"mode\":\"commit_then_timeout\",\"fail_count\":1,\"delay_ms\":${COMMIT_DELAY_MS:-12000}}"
call "$REVIEWER" POST "/reviews/$TASK5/decision" -H 'content-type: application/json' \
  -d "{\"decision\":\"approve\",\"expected_version\":$V}" | jq -c '{status: .task.status, outcome: .task.outcome}'

step "6c. Timeout after commit: the partner stored the claim but answered too late; the retry reuses the key"
OP5=$(wait_for 30 op_for "$DOC5")
wait_for 90 op_in "$OP5" delivered reconciled >/dev/null
call "$OPS" GET "/deliveries/$OP5" | jq -c '{state: .operation.state, attempts: [.attempts[] | .outcome], receipt: .operation.receipt_reference}'
KEY=$(call "$OPS" GET "/deliveries/$OP5" | jq -r .operation.idempotency_key)
call "$ADMIN" GET /demo/partner-status | jq -c --arg k "$KEY" \
  '{claims_at_partner_for_this_key: ([.receipts[] | select(.idempotency_key == $k)] | length), duplicate_external_document_ids}'

step "7. Duplicate webhook: the same signed event twice is processed once"
if [[ -n ${INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET:-} ]]; then
  jq -c --arg e "evt_demo_$RUN" '.event_id = $e' "$SAMPLES/webhook-claim.json" > "$SAMPLES/webhook-$RUN.json"
  for n in 1 2; do
    HDRS=$(cd "$HERE/backend" && uv run --quiet python -m intakeflow.demo sign \
      "$SAMPLES/webhook-$RUN.json" --event-id "evt_demo_$RUN" --format json)
    args=(); while read -r h; do args+=(-H "$h"); done < <(echo "$HDRS" | jq -r 'to_entries[] | "\(.key): \(.value)"')
    printf 'delivery %s → ' "$n"
    curl -s -o /dev/null -w '%{http_code}\n' -X POST "${API}/webhooks/northwind-broker" \
      -H 'content-type: application/json' "${args[@]}" --data-binary "@$SAMPLES/webhook-$RUN.json"
  done
  call "$OPS" GET "/events?limit=5" | jq -c --arg e "evt_demo_$RUN" '[.items[] | select(.partner_event_id == $e) | .state]'
else
  echo "skipped: INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET is not set"
fi

step "8. Retry exhaustion: the partner keeps failing, the delivery is dead-lettered"
scenario '{"mode":"server_error","status_code":503}'
DOC4=$(upload "$SAMPLES/claim-scanned.png" "demo-$RUN-scanned" "BRK-$RUN-4")
approve "$DOC4" >/dev/null
OP4=$(wait_for 30 op_for "$DOC4")
wait_for 90 op_in "$OP4" dead_lettered
step "   A reviewer may not replay it (403); the integration operator can"
echo "reviewer replay → $(status "$REVIEWER" POST "/deliveries/$OP4/replay" -H 'content-type: application/json' -d '{"reason":"try"}')"
scenario '{"mode":"success"}'
call "$OPS" POST "/deliveries/$OP4/replay" -H 'content-type: application/json' \
  -H "Idempotency-Key: replay-$RUN" -d '{"reason":"Partner outage over; replaying"}' | jq -c '.operation | {state, replay_count}'
wait_for 30 op_in "$OP4" delivered reconciled >/dev/null
call "$OPS" GET "/deliveries/$OP4" | jq -c '{state: .operation.state, replay_count: .operation.replay_count, attempts: [.attempts[] | .outcome], idempotency_key: .operation.idempotency_key}'

step "9. Reconciliation: compare approvals, deliveries and the partner's receipts"
RUN_ID=$(call "$OPS" POST /operations/reconciliation | jq -r .run.id)
wait_for 30 bash -c "curl -sf '$API/operations/reconciliation/runs/$RUN_ID' -H 'Authorization: Bearer $OPS' |
  jq -c 'select(.run.status == \"completed\") | {status: .run.status, stats: .run.stats}'"

step "10. Metrics over the last hour"
call "$OPS" GET "/operations/metrics?window=1h" |
  jq -c '{delivered: .deliveries.delivered_in_window.value, rates: (.workflow | with_entries(select(.value.unit? == "ratio")) | map_values(.value)), firing_alerts: [.alerts[] | select(.firing) | .name]}'

echo; echo "done (samples in $SAMPLES)"
