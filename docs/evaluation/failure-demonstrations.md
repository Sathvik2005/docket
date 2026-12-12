# Failure demonstrations (Prompt 16 C)

Each demonstration below can be reproduced in two ways. A **live** demonstration is a step of [`scripts/demo-walkthrough.sh`](../../scripts/demo-walkthrough.sh) against a running stack; the output recorded on 2026-10-26 on a fresh database is in [walkthrough-run-2026-10-26.txt](walkthrough-run-2026-10-26.txt). An **automated** demonstration is a test that sets up the failure and checks the resulting states, attempt counts and audit records. It runs in `uv run pytest` (522 passed on 2026-10-26). Two demonstrations cannot be triggered through the public API, so for them the tests are the only evidence; the table says so.

| # | Demonstration | Live (walkthrough step, recorded result) | Automated evidence | Result |
|---|---|---|---|---|
| 1 | Successful intake to delivery | Steps 1–4: 202 upload, processed, approved, delivered with receipt `SIM-…`; trace has all 10 stages with no gaps | `test_approved_claim_is_delivered_with_exact_contract`, `test_clean_claim_is_queued_claimed_and_approved` | PASS |
| 2 | Low-confidence extraction routed to review | Step 6b: conflicting claimant names give confidence 0.55 with `low_confidence` and `uncertain:conflicting_values`; approval is blocked by `unconfirmed_field` until the reviewer confirms | `test_uncertain_field_must_be_confirmed`, `test_conflicting_values_lower_confidence_and_are_reported`; hard dataset: conflicting amounts 8/8 flagged | PASS |
| 3 | Corrected data passes validation and approval | Step 6: `cross_field_contradiction` blocks approval; the correction with a reason makes it eligible; approved | `test_invalid_field_blocks_approval_until_corrected_and_original_is_kept` | PASS |
| 4 | Rate-limited partner recovers automatically | Step 5: attempt 1 `429` `rate_limited`, attempt 2 `201` success | `test_rate_limited_honours_retry_after_within_the_cap` | PASS |
| 5 | Duplicate webhook safely deduplicated | Step 7: the same signed event twice gives `202`, then `200`; states `processed` and `duplicate`; one document | `test_duplicate_event_returns_original_and_queues_once`, `test_same_event_id_different_content_is_409` | PASS |
| 6 | Timed-out delivery resolved without duplicate effects | Step 6c: attempt 1 `unknown` (the partner committed, then answered after the read timeout), attempt 2 `success` with the same key; the partner holds exactly 1 claim for that key and reports no duplicate document IDs | `test_commit_then_timeout_is_unknown_and_the_retry_creates_no_duplicate` | PASS |
| 7 | Retry exhaustion and operator replay | Step 8: four `transient` 503 attempts lead to `dead_lettered`; replay by an integration operator, with a reason and the same idempotency key, leads to `delivered`; earlier attempts kept | `test_retries_exhausted_go_to_the_dead_letter_queue`, `test_operator_replay_reuses_the_key_and_is_permission_checked`, `test_concurrent_replay_requests_requeue_once` | PASS |
| 8 | Reconciliation finds a missing or inconsistent delivery | Step 9 shows a clean run (0 findings, 5 receipts confirmed). A discrepancy cannot be created through the public API on purpose, so the findings are shown by tests only | `test_approval_without_outbox_entry_is_reported`, `test_unpublished_outbox_is_reported_then_cleared_after_the_relay_runs`, `test_local_success_without_partner_receipt_is_an_error_finding`, `test_partner_accepted_but_local_dead_letter_is_reported_and_replay_fixes_it`, `test_duplicate_business_operation_at_partner_is_reported`, `test_delivered_with_matching_receipt_becomes_reconciled_and_reruns_are_safe` | PASS (automated only for findings) |
| 9 | Unauthorized review or replay denied | Step 2: an integration operator's approval gets `403`. Step 8: a reviewer's replay gets `403` | `test_only_reviewers_can_decide` (intake, integrations, admin), `test_operator_replay_reuses_the_key_and_is_permission_checked`, `test_denial_is_audited_and_response_is_generic` | PASS |
| 10 | Provider outage handled safely | Not triggerable live: the local providers have no fault switch in the running app | `test_provider_timeouts_retry_within_policy_and_never_bypass_review` (a timeout is transient and retried within the attempt limit, and the document still needs review), `test_failed_reprocessing_keeps_last_good_result`, M13 boundary tests for invalid provider output | PASS (automated only) |

## Reproducing

```bash
# live: see docs/guides/demo-walkthrough.md for the stack and environment
API=http://localhost:8000/api/v1 scripts/demo-walkthrough.sh

# automated: every test named above
cd backend
uv run pytest -q tests/delivery tests/integrations tests/test_reviews.py tests/test_extraction.py tests/test_rbac.py
```

In the recorded live run, two failure drills were shortened through the environment: delivery max attempts 4, retry base 0.5 s, read timeout 2 s (`COMMIT_DELAY_MS=4000`, so the partner's late answer arrives after that timeout). With the defaults, step 8 takes several minutes, and step 6c needs `COMMIT_DELAY_MS` above the 10 s default read timeout (the script's default is 12000).

More failure modes that are tested but not in the list above are mapped in [M13](../milestones/M13.md). They include stale workers, worker crashes, database interruption, Redis outage, poison messages, forged deliveries and a seeded randomized workflow with 8 invariants.
