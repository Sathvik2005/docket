# Demo walkthrough

This walkthrough runs the full workflow (Receive → Process → Validate → Review → Approve → Deliver → Observe → Recover) through the public API. It uses synthetic documents only. [`scripts/demo-walkthrough.sh`](../../scripts/demo-walkthrough.sh) runs every step with curl and jq and fails on the first unexpected HTTP status. The output below comes from real runs on 2026-10-26 against a fresh database (migrated from empty, then seeded). The complete output of the latest runs is in [evaluation/walkthrough-run-2026-10-26.txt](../evaluation/walkthrough-run-2026-10-26.txt) (local stack) and [walkthrough-compose-2026-10-26.txt](../evaluation/walkthrough-compose-2026-10-26.txt) (a clean Docker Compose install).

## 1. Start a local stack

```bash
cp .env.example .env            # set INTAKEFLOW_AUTH_SECRET and the partner secrets to random values
docker compose up -d postgres redis
cd backend && uv sync
set -a && . ../.env && set +a
export INTAKEFLOW_PARTNER_SIM_FAULT_INJECTION_ENABLED=true     # for the failure steps
export INTAKEFLOW_PARTNER_NORTHWIND_WEBHOOK_SECRET=$(openssl rand -hex 24)   # inbound webhook demo
uv run alembic upgrade head
uv run python -m intakeflow.seed
uv run uvicorn --factory intakeflow.main:create_app --port 8000 &
uv run python -m intakeflow.worker &      # all queues: processing, inbound, delivery, reconciliation
```

The worker and the API must see the same environment. With Docker Compose (`docker compose up --build`), put these variables in `.env` instead.

To keep the failure steps short, the recorded runs set `INTAKEFLOW_DELIVERY_MAX_ATTEMPTS=4` and `INTAKEFLOW_DELIVERY_RETRY_BASE_S=0.5`. With the defaults (8 attempts, 2 s base), step 8 takes a few minutes. Step 6c needs the partner's delay (`COMMIT_DELAY_MS`, default 12000) to exceed `INTAKEFLOW_DELIVERY_READ_TIMEOUT_S` (default 10 s).

## 2. Run it

```bash
API=http://localhost:8000/api/v1 scripts/demo-walkthrough.sh
```

`python -m intakeflow.demo samples DIR` writes the sample files the script uses:

| File | What it shows |
|---|---|
| `claim-clean.pdf` | A complete, valid two-page claim form. It still goes to review, because policy requires a human approval for claims. |
| `claim-date-conflict.pdf` | Date of loss after the date reported. This cross-field contradiction blocks approval until it is corrected. |
| `claim-low-confidence.pdf` | Two different claimant names, so the value has low confidence and must be confirmed. |
| `claim-scanned.png` | A "scanned" claim. The text comes from the fixture OCR adapter, and the confidence is labelled synthetic. |
| `claim-package.pdf` | A claim form plus a repair invoice in one PDF, classified as two instances. |
| `webhook-claim.json` | A partner webhook body with an embedded claim PDF. Sign it with `python -m intakeflow.demo sign`. |

## 3. What happens, step by step (recorded output)

**1. Upload.** `202` means the document and its processing job were committed together. It does not mean the document was processed. The script then polls the document until processing finishes.

```
document cd912b4f-14f2-46e9-835b-d1ef653d28a8
{"processing_state":"processed","review_state":"review_required","delivery_state":"not_ready"}
```

**2. Review and approve.** First an integration operator tries to approve and is refused, because approving is not their role. Then the reviewer claims the task (optimistic concurrency with `expected_version`) and approves it.

```
integration operator tries to approve → 403
{"status":"completed","outcome":"approve"}
```

**3. Delivery.** The approval wrote an outbox message in the same transaction. The relay turned it into a delivery operation with a stable idempotency key, and the worker delivered it to the simulated claims API.

```
{"state":"delivered","attempts":1,"receipt_reference":"SIM-6D1D6B8DFBA04BBD","idempotency_key":"90b1f660…af33"}
```

**4. Trace.** `GET /documents/{id}/trace` follows the persisted IDs from upload to the partner's receipt. An empty `gaps` list means no expected step is missing.

```
{"stages":["document","document_version","processing_job","processing_attempt","review_task","approval","outbox_event","delivery_operation","delivery_attempt","downstream_receipt"],"gaps":[]}
```

**5. Rate limit.** The partner answers 429 with `Retry-After: 1` once. The attempt is recorded as `rate_limited`, the retry waits for at least `Retry-After`, and the next attempt succeeds.

```
{"state":"delivered","attempts":[{"n":1,"status":429,"outcome":"rate_limited"},{"n":2,"status":201,"outcome":"success"}]}
```

**6. Validation and correction.** The contradiction blocks approval. The reviewer corrects the date with a reason, which revalidates the record, and then approves it. The original extracted value stays on record next to the correction.

```
{"eligible":false,"blockers":["cross_field_contradiction"]}
{"eligible":true,"blockers":[]}
{"status":"completed","outcome":"approve"}
```

**6b. Low confidence.** Two different claimant names lower the extractor's confidence to 0.55 and report the conflict. Approval is blocked until the reviewer confirms the value, with a reason.

```
{"blockers":["unconfirmed_field"],"claimant":{"extracted_value":"Sample Claimant","confidence":0.55,"review_reasons":["low_confidence","uncertain:conflicting_values"]}}
{"eligible":true,"blockers":[]}
{"status":"completed","outcome":"approve"}
```

**6c. Timeout after commit.** The partner stores the claim but answers after IntakeFlow's read timeout. The attempt is `unknown`, because the partner may have committed it. The retry uses the same idempotency key and gets the stored result. The partner holds exactly one claim for that key.

```
{"state":"delivered","attempts":["unknown","success"],"receipt":"SIM-A7C779FAD1497B96"}
{"claims_at_partner_for_this_key":1,"duplicate_external_document_ids":[]}
```

**7. Duplicate webhook.** The same signed event is sent twice. The first delivery is accepted (`202`) and processed. The second is recorded as a duplicate (`200`) and creates nothing.

```
delivery 1 → 202
delivery 2 → 200
["duplicate","processed"]
```

**8. Retry exhaustion and replay.** The partner keeps answering 503. After the maximum number of attempts, the operation is dead-lettered. A reviewer's replay is denied (`403`). The integration operator replays it with a reason after the partner recovers. The replay reuses the same idempotency key and keeps the earlier attempts.

```
dead_lettered
reviewer replay → 403
{"state":"ready","replay_count":1}
{"state":"delivered","replay_count":1,"attempts":["transient","transient","transient","transient","success"],"idempotency_key":"ed66…dfe3b"}
```

**9. Reconciliation.** The run compares approved documents, delivery operations and the partner's receipts. Here it found no discrepancies, and it moved the 4 delivered operations that the partner confirmed to `reconciled`.

```
{"status":"completed","stats":{"by_kind":{},"findings":0,"receipts":"checked","new_findings":0,"receipt_lookups":4,"cleared_findings":0,"reconciled_operations":4,"approved_documents_checked":9}}
```

**10. Metrics.** These are the workflow rates for the last hour. `partner_availability` fires because steps 5 and 8 deliberately made the partner fail. That is the alert working as intended, not a defect.

```
{"delivered":9,"rates":{"upload_acceptance_rate":1.0,"processing_completion_rate":1.0,"validation_failure_rate":0.0,"human_review_rate":0.8462,"delivery_success_rate":1.0,"retry_recovery_rate":1.0,"dead_letter_rate":0.0},"firing_alerts":["partner_availability"]}
```

The numbers depend on what the database already holds. In this run, step 9's database also had the documents of two earlier runs of the script.

## 4. The same flow in the console

Run `cd frontend && npm ci && npm run dev`, open http://localhost:5173 and sign in as one of the seeded users (see the [auth guide](auth-and-roles.md)). Screenshots from the live console:

| Overview | Review workbench | Delivery detail |
|---|---|---|
| ![Overview](../screenshots/01-overview-desktop.png) | ![Workbench](../screenshots/04b-workbench-desktop.png) | ![Delivery](../screenshots/10-delivery-desktop.png) |

More: [inbox](../screenshots/02-inbox-desktop.png), [events](../screenshots/07a-events-desktop.png), [delivery operations](../screenshots/08-delivery-ops-desktop.png), [failures and dead letters](../screenshots/09-failures-desktop.png), [workbench on a phone](../screenshots/04b-workbench-phone.png).
