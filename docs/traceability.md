# Requirements Traceability Matrix

Updated at the end of every milestone. Status is **PASS** (verified by the cited automated test or recorded evidence), **FAIL** (verified broken), or **NOT VERIFIED** (not built yet, or built but not yet proven). A row only becomes PASS with evidence; a happy-path demo is not enough.

Last updated: Milestone 16 (evaluation and final audit), 2026-10-26.

## Critical workflow invariants

| # | Invariant | Design | Code | Tests | Status |
|---|---|---|---|---|---|
| I1 | No delivery before validation and approval | 02 §Document lifecycle | outbox written only in the approval transaction (`delivery.service.on_approved` from `reviews.service.decide`); worker re-checks approval and that the decision is still current before every send (`ineligibility`) | `test_document_that_lost_its_approval_is_never_sent`, `test_invalid_field_blocks_approval_until_corrected_and_original_is_kept` | PASS (M13: `test_forged_delivery_for_an_unapproved_document_is_never_sent`, randomized invariant 3) |
| I2 | Low-confidence/invalid fields follow review policy | 05, 06 | `extraction/decision.py` (per-field triggers, policy approval) | `test_invalid_and_contradictory_fields_are_flagged_individually`, `test_high_confidence_never_bypasses_validation`, `test_ambiguous_dates_are_flagged_not_guessed`, `test_claim_package_is_classified_extracted_validated_and_pinned` plus M07 approval gates (`test_validation_override_needs_permission_and_reason`, `test_missing_required_field_cannot_be_overridden`) | PASS |
| I3 | Reprocessing creates no duplicate business records | 03 `delivery_operations.idempotency_key` | key = sha256(tenant, partner, kind, document, result); relay inserts with ON CONFLICT on the key; retries and replays reuse it | `test_commit_then_timeout_is_unknown_and_the_retry_creates_no_duplicate`, `test_invalid_response_after_commit_is_retried_without_duplicate`, `test_operator_replay_reuses_the_key_and_is_permission_checked`, `test_idempotency_key_is_stable_per_business_operation` | PASS (M13: `test_reprocessing_and_reapproving_a_delivered_claim_never_submits_it_twice`, `test_reapproval_supersedes_a_delivery_the_partner_never_accepted`, randomized invariants 4 and 8) |
| I4 | Every event, attempt, decision, delivery traceable | 02 §Observability, 03 audit/lifecycle | audit events, lifecycle events, persisted correlation IDs and foreign keys; `GET /documents/{id}/trace` (M12) | `test_trace_follows_one_claim_from_webhook_to_partner_receipt`, `test_trace_reports_a_missing_link`, `test_delivery_detail_masks_personal_fields_and_shows_history`, `test_rbac.py` audit tests | PASS |
| I5 | Transient failures never silently lose work | 02 §Durable work | `jobs/queue.py`, `documents/service.py` | `test_redis_down_still_accepts_and_work_is_not_lost`, `test_transient_failure_retries_then_succeeds`, `test_worker_crash_mid_run_is_recovered`, `test_database_failure_during_job_creation_leaves_no_queued_document` | PASS for processing jobs and deliveries (`test_server_errors_are_retried_with_backoff_then_succeed`, `test_rate_limited_honours_retry_after_within_the_cap`) |
| I6 | Permanent failures visible and actionable | 02 §Retry rules | `processing/handler.py` | `test_permanent_failure_is_visible_and_not_retried`, `test_retries_are_bounded` | PASS for processing and delivery (`test_retries_exhausted_go_to_the_dead_letter_queue`, `test_auth_failure_is_not_retried`); stuck and inconsistent work surfaced by reconciliation findings (M11 table) |
| I7 | Retry never blindly repeats a non-idempotent op | 02 §Retry rules, 06 F10/F18 | every delivery retry carries the same `Idempotency-Key`; unknown outcomes (timeouts, resets, unparseable 2xx) are retried only because the partner dedupes on it; `request_sent` recorded per attempt | `test_commit_then_timeout_is_unknown_and_the_retry_creates_no_duplicate`, `test_connection_reset_is_retried`, `test_unreachable_partner_is_transient_and_not_sent` | PASS |
| I8 | Failed reprocess keeps last valid result + audit | 03 `extraction_results.is_current` | attempts append-only (M04); results computed in memory, persisted and `is_current` moved only in the success transaction (`extraction/persist.py`); append-only trigger (migration `0006`) | `test_failed_reprocessing_preserves_earlier_success`, `test_failed_reprocessing_keeps_last_good_result`, `test_results_and_fields_are_append_only` | PASS |
| I9 | Stale workers can't overwrite newer state | 02 §Durable work (fencing `claim_token`) | `jobs/queue.py` `assert_current`/`_fenced_update` | `test_expired_lease_is_reclaimed_and_stale_worker_is_fenced`, `test_concurrent_claims_never_share_a_job` | PASS for processing and delivery (`test_stale_worker_cannot_overwrite_a_newer_claim`) |
| I10 | Provenance to source and processing version | 03 `extracted_fields`, `processing_attempts` | page, bbox, source_text, method per field; attempt `processing_version` = pipeline+text provider+engine+extractor; result pins `schema_version_id`; classification run stores engine version and config hash | `test_label_extraction_with_provenance`, `test_claim_package_is_classified_extracted_validated_and_pinned`, `test_reprocess_moves_current_and_old_results_keep_their_schema_version` | PASS |

## Engineering rules (Prompt 00)

| # | Rule | Evidence | Status |
|---|---|---|---|
| E1 | No hardcoded secrets | `core/config.py` requires `INTAKEFLOW_AUTH_SECRET`, rejects `change-me*` (`test_placeholder_secret_is_refused`); `.env` git-ignored; `.env.example` placeholders only | PASS |
| E2 | Validate untrusted input at boundaries | Pydantic request models; `test_validation_errors_do_not_echo_input`; correlation header validated (`test_malformed_correlation_id_is_replaced`) | PASS (for M02 endpoints) |
| E3 | Transactions for related state changes | `core/db.get_session` commits/rolls back per request; role change + its audit row share one transaction (`api/users.set_roles`) | PASS (for M03 writes) |
| E4 | UTC internally, documented | `core/clock.utcnow`, session `timezone=UTC`, README §Conventions | PASS |
| E5 | Observable async operations | attempts with stage/error, lifecycle events, `/documents/{id}/timeline`, job rows with error codes, structured worker logs with correlation IDs | PASS (processing); metrics in M12 |
| E6 | Actionable errors without secrets/content | problem+json handlers; `test_errors_are_problem_details_with_correlation_id`; readiness hides connection details (`test_database_down_makes_ready_fail_but_health_stays_ok` asserts no username leak) | PASS |
| E7 | Structured logs, correlation IDs, redaction | `core/logging.py`, `core/correlation.py`; `tests/test_logging.py` (4 tests), `test_correlation_*` | PASS |
| E8 | AI calls behind interfaces; deterministic offline mode | `classification/voters.py` (`IdentityVoter`, `BoundaryVoter`, disabled by default, capped); `tests/classification/test_voters.py` | PASS (classification scope; no OCR/extraction provider yet) |
| E9 | Failure-path tests, not just success | DB down, Redis down, storage unwritable, forged/expired/tampered tokens | PASS (for M02 scope) |
| E10 | Accepted request ≠ background success | upload returns 202 with `processing_state=queued`; success only visible after the worker records it | `test_valid_upload_is_accepted_and_queued`, `test_worker_processes_queued_document` | PASS |

## Milestone 02 acceptance criteria

| Criterion | Evidence | Status |
|---|---|---|
| FastAPI app | `backend/src/intakeflow/main.py` | PASS |
| React + TS frontend | `frontend/`; `npm run build` succeeds; 3 vitest tests | PASS |
| Postgres + Redis in Compose | `docker-compose.yml`; both services reached `healthy` with `docker compose up -d postgres redis` | PASS |
| Env vars + safe example file | `.env.example`, README config table | PASS |
| SQLAlchemy + Alembic | `core/db.py`, `migrations/` | PASS |
| Migrations from empty DB | `test_upgrade_downgrade_upgrade_on_empty_database` (upgrade → downgrade → upgrade, then model/migration diff is empty); also ran inside the API container on a fresh compose Postgres | PASS |
| Structured logging + correlation IDs | see E7 | PASS |
| `/health`, `/ready`, `/me` | `tests/test_health.py`, `tests/test_identity.py` | PASS |
| Health vs readiness differ when a required dependency is down | Tests: DB down → ready 503, health 200; storage unwritable → 503; Redis down → 200 `degraded`. Also observed live against the Docker image by stopping the compose Redis then Postgres | PASS |
| Lint, format, type check, tests | Ruff (check + format), mypy `--strict`, ESLint, `tsc`, pytest, vitest all clean | PASS |
| Pinned dependencies / lockfiles | `backend/uv.lock`, `frontend/package-lock.json` | PASS |
| Clean checkout starts with documented commands | README; API image built and started with `alembic upgrade head` on empty DB | PASS with caveat: the image build here needed a sandbox-only CA override for the TLS proxy (not committed). Full `docker compose up --build` including the `web` image not run end to end |
| API and frontend start independently | API started alone via uvicorn and via Docker; frontend builds without API and renders an error state when API is unreachable (vitest) | PASS |
| Tests don't need paid APIs | no external calls in tests | PASS |
| No secrets committed | `.gitignore` has `.env`; repository grep for secrets before commit | PASS |
| CI | `.github/workflows/ci.yml` | NOT VERIFIED (no GitHub repo yet; workflow never run) |

## Milestone 03 acceptance criteria

| Criterion | Code | Tests | Status |
|---|---|---|---|
| Users, roles, permissions defined | `identity/permissions.py`, `identity/models.py`, migration `0002` | `test_role_matrix` (13 cases), `test_seed_is_idempotent` | PASS |
| Admin, intake operator, reviewer, integration operator roles (+ senior reviewer) | `BUILTIN_ROLES` | `test_role_matrix` | PASS |
| Server-side authorization on endpoints | `identity/deps.require` | `test_permission_enforcement` (6), `test_users_endpoint_authorization` | PASS |
| Ownership and tenant boundaries | `identity/tenancy.get_owned`, tenant filters on listings | `test_cross_tenant_user_is_not_found`, `test_user_listing_is_tenant_scoped`, `test_audit_log_is_tenant_scoped` | PASS |
| Don't trust IDs/roles from request bodies | principal built only from token + DB | `test_body_fields_do_not_change_identity`, `test_non_admin_cannot_change_roles` | PASS |
| Configurable local auth for development, separate from business logic | `identity/tokens.py`, `AUTH_MODE`, dev-token only in local/test | `test_dev_token_disabled_outside_local`, token forgery/expiry tests | PASS |
| Seeded fictional users, documented per role | `seed.py`, README | `test_seed_is_idempotent` | PASS |
| Audit fields: actor, action, entity, timestamp, outcome, correlation ID, transition, reason | `audit/models.py`, `audit/service.py` | `test_role_change_is_audited_with_transition`, `test_denial_is_audited_and_response_is_generic` | PASS |
| No secrets/tokens/unnecessary data in audit | `redact()` on details; route templates instead of IDs | `test_denial_is_audited_and_response_is_generic`, `test_non_admin_cannot_change_roles` | PASS |
| Reviewers cannot replay; integration operators cannot approve | permission matrix + `require` | `test_permission_enforcement` via probe routes | PASS for the mechanism; re-verified on the real replay/approve endpoints in M07/M09 |
| Failed authorization recorded without leaking protected info | `require` → `record_independent` | `test_denial_is_audited_and_response_is_generic` | PASS |
| Audit append-only | DB trigger in `0002` | `test_audit_events_are_append_only` | PASS |

## Milestone 04 acceptance criteria

| Criterion | Code | Tests | Status |
|---|---|---|---|
| Upload a document | `POST /documents` | `test_valid_upload_is_accepted_and_queued` | PASS |
| Validate extension, MIME, signature, size, integrity | `documents/validation.py` | `test_upload_validation.py` (27) | PASS |
| SHA-256 content hash | `ValidatedUpload.sha256`, `stored_files.sha256` | `test_valid_uploads` | PASS |
| Storage abstraction | `storage/base.py`, `storage/local.py` | storage failure + orphan sweep tests | PASS |
| Create processing job; return ID + status | same transaction as document | `test_valid_upload_is_accepted_and_queued` | PASS |
| List, search, inspect | `GET /documents`, `/{id}`, `/versions`, `/timeline` | `test_listing_filters_and_pagination`, `test_timeline_merges_lifecycle_and_audit` | PASS |
| Authorized download only | `documents:download`, tenant 404 | `test_download_authorization`, `test_cross_tenant_document_is_not_found` | PASS |
| Versions and reprocessing attempts tracked | `document_versions`, `processing_attempts` | `test_new_version_upload`, `test_reprocessing_creates_new_attempt_and_keeps_old` | PASS |
| Logical document separate from versions | `documents` vs `document_versions` | migration `0003` | PASS |
| Explicit duplicate policy (flag, never merge) | `service._find_duplicate`, Idempotency-Key | `test_identical_content_is_flagged_not_merged`, `test_duplicate_detection_is_tenant_scoped`, `test_duplicate_window_zero_disables_flag`, `test_idempotency_key_replays_and_conflicts` | PASS |
| Storage/DB failures handled safely | ordering in `service.ingest`; 503 handlers | `test_storage_failure_returns_503_and_creates_nothing`, `test_database_failure_during_job_creation_leaves_no_queued_document` | PASS |
| No permanently queued doc if job creation failed | job in same tx | same test | PASS |
| Durable dispatch strategy documented | design 02; Postgres job table + Redis doorbell, ring only after root commit | `test_wake_up_is_sent_only_after_the_job_is_visible`, `test_redis_wake_up_interrupts_the_poll_wait` | PASS |
| Failed processing preserves diagnostics | attempt `error_code`, `error_detail_safe`, `stage_reached` | `test_permanent_failure_is_visible_and_not_retried` | PASS |
| Reprocessing doesn't erase outputs/audit | append-only attempts, lifecycle, audit | `test_failed_reprocessing_preserves_earlier_success` | PASS |
| Unsupported format / empty / malformed / oversized | validation | `test_invalid_uploads_create_nothing`, `test_oversized_upload` | PASS |
| Worker process runs | `python -m intakeflow.worker` | `test_worker_process_starts_and_drains`; live run: 3 uploads processed within 300 ms each | PASS |

## Final audit (Prompt 16, 2026-10-26)

All commands were run on 2026-10-26 on the commit that merges M16.

### A. Functional verification

| Criterion | Evidence | Status |
|---|---|---|
| Fresh installation | Clean `git archive` of main, `.env` from `.env.example`, `docker compose up --build`, seed. API ready, worker running, console 200 on :5173, full walkthrough exit 0 ([evaluation/walkthrough-compose-2026-10-26.txt](evaluation/walkthrough-compose-2026-10-26.txt)). It first **failed**: `httpx` was a dev-only dependency, and the storage volume was not writable by the app user. Both fixed in M16 (`pyproject.toml`, `backend/Dockerfile`) and guarded by `tests/test_runtime_dependencies.py` and a new CI `compose` job. In this sandbox, the build pulled base images through `mirror.gcr.io` and used a local CA override (neither committed) | PASS |
| Database migrations | `alembic upgrade head` on an empty database (twice: local and compose); `alembic check` reports no drift; `test_upgrade_downgrade_upgrade_on_empty_database` | PASS |
| Document upload | Walkthrough step 1; `test_documents.py`, `test_upload_validation.py` | PASS |
| Classification and extraction | Evaluation report §1–3; walkthrough (the package is classified as 2 instances) | PASS |
| Schema validation | Walkthrough step 6 (cross-field contradiction); `test_validation_engine.py`, `test_schemas_api.py` | PASS |
| Human review | Walkthrough steps 2, 6, 6b; `test_reviews.py` | PASS |
| Approval | Walkthrough steps 2, 6, 6b; I1 | PASS |
| Outbound delivery | Walkthrough steps 3, 5, 6c, 8 | PASS |
| Inbound webhook processing | Walkthrough step 7; `tests/integrations/` | PASS |
| Retry and backoff | Walkthrough steps 5, 6c, 8; M09 table | PASS |
| Dead-letter handling | Walkthrough step 8; `test_retries_exhausted_go_to_the_dead_letter_queue` | PASS |
| Replay | Walkthrough step 8; `test_concurrent_replay_requests_requeue_once` | PASS |
| Reconciliation | Walkthrough step 9 (clean run); finding kinds by tests (M11 table) | PASS |
| Observability | Walkthrough steps 4 and 10; M12 table | PASS |

### B. Quantitative evaluation

[evaluation/report.md](evaluation/report.md). Classification 28/28 scenarios with no silent errors. Template fields 320/320. **Hard fields (new): 2/512 silent errors**, both analysed and pinned by a test. Workflow: 5/5 approved claims delivered through injected failures, 0 duplicate claims at the partner. Every dataset's size, method and limits are stated, with the warning that fixture results do not establish production accuracy. | PASS |

### C. Failure demonstrations

[evaluation/failure-demonstrations.md](evaluation/failure-demonstrations.md): all 10 PASS. Eight are shown live by `scripts/demo-walkthrough.sh` (recorded twice: local stack and Docker Compose). Two have automated evidence only, because they cannot be triggered through the public API: reconciliation findings (#8, whose clean run is shown live) and provider outage (#10). | PASS |

### D. Security and quality audit

| Check | Result |
|---|---|
| Backend tests | 527 passed (`uv run pytest`) |
| Lint and format | `ruff check`, `ruff format --check` clean (186 files) |
| Type check | `mypy` strict, no issues (122 source files) |
| Migrations | upgrade from empty OK; `alembic check` no drift |
| Generated docs current | `python -m intakeflow.docsgen --check` exit 0 |
| Frontend | eslint clean, `tsc` clean, 78 vitest passed, `vite build` OK |
| Hosted CI | NOT VERIFIED: the workflow is defined (backend, frontend, compose), but there is no GitHub repository to run it |

| Area | What was inspected | Evidence | Status |
|---|---|---|---|
| Authorization | every route's permission (generated from `require()`); only `/health`, `/ready` and `/auth/dev-token` are open; webhooks use HMAC; the sim is local/test only; tenant isolation by `get_owned` | [reference/endpoints.md](reference/endpoints.md); `test_role_matrix`, `test_only_reviewers_can_decide`, cross-tenant tests | PASS |
| File validation | signature, extension and declared type must agree; size, page and pixel limits; encrypted and corrupt files rejected; rejections audited | `test_upload_validation.py`, M13 adversarial file tests | PASS |
| Secret handling | no secrets in the repo (scan of tracked files: no keys, no `.env`, no CA); secrets only from env, rows store names; placeholder auth secret refused; log redaction | `test_logging.py`, `test_redact_masks_sensitive_keys_bearer_tokens_and_bounds_sizes`, M12 log scan (0 secrets) | PASS |
| Idempotency | upload keys, webhook dedupe, delivery keys reused across retries and replays, partner idempotency store | invariants I3, I7; walkthrough steps 6c, 7, 8 | PASS |
| Concurrency | fenced leases (claim tokens), SKIP LOCKED, optimistic versions on review tasks, one active reconciliation run per tenant | I9; `test_stale_worker_cannot_overwrite_a_newer_claim`, `test_stale_versions_and_double_claims_are_rejected`, seeded randomized workflow | PASS |
| Retry bounds | max attempts and max age for processing, inbound and delivery; `Retry-After` capped | `test_outage_longer_than_the_max_age_dead_letters`, M09 table | PASS |
| Transactional outbox | outbox row written in the approval transaction; relay with ON CONFLICT on the key; unpublished rows reported | I1; `test_unpublished_outbox_is_reported_then_cleared_after_the_relay_runs` | PASS |
| Audit history | append-only (DB trigger), denials audited without IDs or tokens, replays and decisions audited with reasons | `test_audit_events_are_append_only`, `test_denial_is_audited_and_response_is_generic` | PASS |
| Data retention: rules | rejected and duplicate webhook rows store no body; base64 document dropped after processing; finished payloads purged after N days | `purge_payloads` test in `tests/integrations/test_processing.py` | PASS |
| Data retention: enforcement | the purge and the orphan-file sweep are functions only; nothing schedules them | [known-limitations.md](known-limitations.md) | **FAIL** |
| Error handling | problem+json everywhere, stable codes (65, generated), no document content in errors | [reference/error-codes.md](reference/error-codes.md); `test_correlation_and_errors.py` | PASS |
| Test coverage of critical invariants | I1–I10 each mapped to tests (table at the top); M13 invariant map; hard dataset pins silent-error behaviour | this file, [milestones/M13.md](milestones/M13.md) | PASS |
| Production identity provider | dev tokens only; OIDC not built | [guides/auth-and-roles.md](guides/auth-and-roles.md) | NOT VERIFIED (out of scope for the local demo) |
| Real OCR or model provider | provider interfaces exist; only deterministic local adapters are implemented | evaluation report disclaimer | NOT VERIFIED (out of scope by design) |

## Milestone 15 acceptance criteria (API contract, documentation, developer experience)

Evidence run 2026-10-26: fresh database `intakeflow_demo` migrated from empty and seeded, API and worker started from the documented commands, `scripts/demo-walkthrough.sh` run to completion (exit 0, recorded output in the walkthrough). Backend suite 522 passed; ruff, ruff format and mypy (121 files) clean; frontend 78 vitest passed, lint and build clean.

| Requirement | Evidence | Status |
|---|---|---|
| Request and response schemas documented | `docs/api/openapi.json` generated from the app; served at `/api/v1/openapi.json` and `/api/v1/docs` | PASS |
| Authentication and authorization documented | [guides/auth-and-roles.md](guides/auth-and-roles.md); generated [reference/roles.md](reference/roles.md) and per-endpoint permission in [reference/endpoints.md](reference/endpoints.md) (read from the `require()` dependency, so it cannot disagree with the server) | PASS |
| Pagination, idempotency, async (202) semantics, concurrency | [guides/api-usage.md](guides/api-usage.md); every example run live with its real response | PASS |
| Error codes | [reference/error-codes.md](reference/error-codes.md): 65 codes scanned from the source (AST), with statuses and titles | PASS |
| Endpoints organised around the listed resources | All 15 listed resources exist. `/webhooks/{partner_slug}` uses the slug, `/reviews/{task_id}` the task. No duplicate operations. Design 04 table aligned with the code (integrations is read-only; resolve and reconciliation runs/findings rows added) | PASS |
| Docs cannot drift from code | `python -m intakeflow.docsgen --check`; `tests/test_docs_current.py` fails when any generated file is stale; generation pinned to the local surface, independent of the shell's environment | PASS |
| README with prerequisites and quick start | `README.md` (status, docs index, commands, worker now consumes all queues by default) | PASS |
| Architecture, document lifecycle, integration-event lifecycle diagrams | Mermaid in [design 02](design/02-architecture-and-lifecycles.md) | PASS |
| Entity relationship diagram | Mermaid `erDiagram` in [design 03](design/03-data-model.md) | PASS |
| API usage examples, realistic curl, synthetic fixtures | [guides/api-usage.md](guides/api-usage.md); `python -m intakeflow.demo samples` (5 synthetic files) and `demo sign` (HMAC headers, secret from env) | PASS |
| Configuration reference | [reference/configuration.md](reference/configuration.md): every field of the three settings classes with default, constraints and meaning (from code comments), plus variables read by name; checked that every `INTAKEFLOW_*` name in the code is listed | PASS |
| Test and lint commands | README "Tests, lint, type checks" | PASS |
| Failure laboratory guide | [guides/failure-lab.md](guides/failure-lab.md): every fault mode, its classified outcome, IntakeFlow's response and the test that proves it | PASS |
| Troubleshooting guide | [guides/troubleshooting.md](guides/troubleshooting.md) | PASS |
| Threat model and security assumptions | [design 06](design/06-threat-model-and-failure-modes.md), new "Security assumptions" section; F11 corrected (per-partner token bucket is not built) | PASS |
| Known limitations | [known-limitations.md](known-limitations.md) | PASS |
| Demo walkthrough | [guides/demo-walkthrough.md](guides/demo-walkthrough.md) + `scripts/demo-walkthrough.sh`: upload, review, delivery, trace, 429 recovery, validation correction, duplicate webhook, dead letter + denied and allowed replay, reconciliation, metrics; console screenshots from M14 | PASS |
| Hosted CI run | Workflow defined; not run on a hosted runner (no GitHub repository) | NOT VERIFIED |

## Milestone 12 acceptance criteria (end-to-end observability and cost tracking)

Evidence: `backend/tests/delivery/test_observability.py` (18 tests) and the runs in `docs/milestones/M12.md`.

| Criterion | Code | Tests | Status |
|---|---|---|---|
| Traceable across webhook, document and version, job, attempts, review, approval, outbox, delivery, receipt | `api/trace.py` | `test_trace_follows_one_claim_from_webhook_to_partner_receipt` | PASS |
| Correlation IDs propagated and persisted | correlation middleware, jobs, outbox, operations, attempts (`X-Correlation-ID`) | same (each hop asserted; the partner's stored claim carries the approval request's ID) | PASS |
| Missing links visible | `gaps` | `test_trace_reports_a_missing_link` | PASS |
| Upload acceptance, processing completion, validation failure, human review, review turnaround, queue wait | `operations/metrics._workflow`; `document.upload_rejected` audit | `test_workflow_metrics_have_definitions_and_move_with_real_events`, `test_upload_rejection_is_audited_without_the_file_name` | PASS |
| Delivery success, retry recovery, dead-letter rate, end-to-end and partner latency, provider failures and timeouts | same, plus M11 latency metrics | same; `test_metrics_count_rate_limits_and_server_errors` | PASS |
| Classification accuracy on labelled fixtures | `evaluation/runner.run_classification`, `evaluation` section | `test_evaluation_results_are_stored_and_shown_with_their_disclaimer` | PASS (fixture results only) |
| Field-level extraction accuracy | `evaluation/fields.py` (claim-form-fields v1) | same; `test_field_evaluation_is_deterministic` | PASS (easy dataset; harder variants in M16) |
| Usage and cost with versioned pricing; actual vs estimated vs synthetic kept apart | `usage/` (`provider_usage_records`, pricing file) | `test_local_providers_record_synthetic_usage_with_no_charge`, `test_provider_reported_usage_is_actual_and_priced_from_the_versioned_file`, `test_usage_is_recorded_for_failed_attempts_too`, `test_invalid_pricing_files_are_rejected` | PASS |
| No fabricated cost or simulated usage presented as a bill | `local_no_charge` and `no_pricing` bases, labelled estimates | same | PASS |
| Configurable alert thresholds | `INTAKEFLOW_ALERT_*`, `alerts[]` | `test_alerts_use_configurable_thresholds` | PASS (evaluated on read; no notifications) |
| Structured logs, redaction, bounded log payload sizes | `core/logging.py` | `test_redact_masks_sensitive_keys_bearer_tokens_and_bounds_sizes`, `test_full_workflow_logs_carry_no_secrets_or_claim_values` | PASS |
| Safe error responses | `core/errors.py` (no input echo) | `test_validation_errors_do_not_echo_submitted_values` | PASS |
| Delivery detail: redacted payload, operator actions and audit history (Prompt 11) | `api/deliveries.get_delivery` | `test_delivery_detail_masks_personal_fields_and_shows_history` | PASS |
| Metrics endpoint | `GET /operations/metrics` | M11 and M12 tests | PASS |
| Health and readiness | M02 | M02 tests | PASS |
| Console views for metrics, alerts, usage, trace | Track C | none yet | NOT VERIFIED |

## Milestone 11 acceptance criteria (operations metrics and reconciliation, backend)

Evidence: `backend/tests/delivery/test_reconciliation.py` (17 tests, real worker and live simulated partner) and the live run in `docs/milestones/M11.md`.

| Criterion | Code | Tests | Status |
|---|---|---|---|
| Metrics with explicit windows and a definition per metric | `operations/metrics.py`, `GET /operations/metrics?window=` | `test_metrics_reflect_real_deliveries_with_definitions` (bad window 422) | PASS |
| Pending, delivered, retry, DLQ, failed webhooks, queue depth, oldest job, error categories, latency p50/p95, end-to-end, retry distribution, per-partner availability, 429s, 5xx | same | `test_metrics_reflect_real_deliveries_with_definitions`, `test_metrics_count_rate_limits_and_server_errors` | PASS |
| Reconciliation compares approvals, outbox, local deliveries and partner receipts | `operations/reconcile.py` | all tests in the file | PASS |
| Interrupted delivery (expired lease) | `expired_delivery_lease` | `test_interrupted_delivery_with_expired_lease_is_reported_and_recovered` | PASS |
| Missing outbox publication | `missing_outbox`, `outbox_not_published` | `test_approval_without_outbox_entry_is_reported`, `test_unpublished_outbox_is_reported_then_cleared_after_the_relay_runs` | PASS |
| Stale jobs | `stale_job`, `expired_job_lease`, `stuck_delivery` | `test_stale_jobs_and_expired_job_leases_are_reported_then_cleared`, `test_due_delivery_not_picked_up_is_reported_as_stuck` | PASS |
| Inconsistent receipts, both directions | `local_success_without_receipt`, `receiver_accepted_missing_local` | `test_local_success_without_partner_receipt_is_an_error_finding`, `test_partner_accepted_but_local_dead_letter_is_reported_and_replay_fixes_it` | PASS |
| Duplicate business operation | `duplicate_business_operation` | `test_duplicate_business_operation_at_partner_is_reported` | PASS |
| Safe to rerun (F19): no duplicate findings, deliveries or partner requests | upsert on (tenant, kind, entity, fingerprint) | `test_delivered_with_matching_receipt_becomes_reconciled_and_reruns_are_safe`, `seen_count == 2` assertions | PASS |
| Only safe automatic change: delivered → reconciled on own-key receipt | `_receipts` | `test_delivered_with_matching_receipt_becomes_reconciled_and_reruns_are_safe`, `test_auto_resolved_when_the_receipt_appears` | PASS |
| Findings classified with severity, evidence and recommended action | `_Found` | asserted per kind above | PASS |
| Runs queued as worker jobs (design 02 `reconciliation` queue, API 202) | `request_run`, `handle` | `reconcile()` helper; `test_failed_run_is_recorded_and_does_not_block_the_next` | PASS |
| One active run per tenant; concurrent request refused | partial unique index, advisory lock | `test_only_one_run_is_queued_or_running_at_a_time` | PASS |
| Permissions and tenant isolation | `operations:reconcile`, `operations:read` | `test_reconciliation_needs_operations_reconcile`, `test_runs_are_listed_with_findings_and_tenant_scoped` | PASS |
| Runs audited | `operations.reconciliation_requested`, `operations.reconciliation_run` | `test_reconciliation_run_is_audited` | PASS |
| Live end to end | API + worker (`processing,inbound,delivery,reconciliation`) | 202 queued, then completed in 404 ms; 2 reconciled; 0 findings; 0 secrets or claim values in logs | PASS |
| Scheduled reconciliation | not built (on demand only) | none | NOT VERIFIED (not built) |
| Operations page UI | Track C | Track C | NOT VERIFIED |

## Milestone 09 acceptance criteria (outbox and delivery)

Evidence: `backend/tests/delivery/test_delivery.py` (16 tests) runs the real worker code against the simulated partner on a real uvicorn server.

| Criterion / Prompt 10 demonstration | Code | Tests | Status |
|---|---|---|---|
| Transactional outbox in the approval transaction | `delivery.service.on_approved` | `test_approved_claim_is_delivered_with_exact_contract` | PASS |
| Relay to delivery operations, safe to rerun | `publish_pending` (SKIP LOCKED, ON CONFLICT on the key) | same; `test_idempotency_key_is_stable_per_business_operation` | PASS |
| Payload matches the partner contract exactly | `claim_payload` | `test_approved_claim_is_delivered_with_exact_contract` (key set equals `ClaimSubmission` fields, validates) | PASS |
| Lease + fencing; stale worker cannot overwrite (#8) | `delivery.worker.claim/finish` (`claim_token`) | `test_stale_worker_cannot_overwrite_a_newer_claim` | PASS |
| #1 approved and delivered, receipt stored, correlation ID propagated | `finish` | `test_approved_claim_is_delivered_with_exact_contract` | PASS |
| #2 429 rescheduled, Retry-After honoured within the cap | `classify`, `delivery_retry_after_cap_s` | `test_rate_limited_honours_retry_after_within_the_cap` | PASS |
| #3 500 twice then success, backoff with full jitter | `backoff_s` | `test_server_errors_are_retried_with_backoff_then_succeed` | PASS |
| #4 partner commits, response times out: unknown outcome, no duplicate | `send` (read timeout = unknown, request_sent) | `test_commit_then_timeout_is_unknown_and_the_retry_creates_no_duplicate`, `test_invalid_response_after_commit_is_retried_without_duplicate`, `test_connection_reset_is_retried` | PASS |
| #5 same webhook multiple times | Track D | Track D table (dedupe tests) | PASS |
| #6 retries exhausted → dead letter, visible | `delivery_max_attempts`, `GET /deliveries?state=dead_lettered` | `test_retries_exhausted_go_to_the_dead_letter_queue`, `test_auth_failure_is_not_retried` | PASS |
| #7 operator replay: permission, reason, same key, audited, idempotent request | `POST /deliveries/{id}/replay` | `test_operator_replay_reuses_the_key_and_is_permission_checked` | PASS |
| #9 unavailable until the retry-age limit | `max_age_s` checked before scheduling and before sending | `test_outage_longer_than_the_max_age_dead_letters` | PASS |
| Connect failures are retried and recorded as not sent | `send` | `test_unreachable_partner_is_transient_and_not_sent` | PASS |
| Delivery read API, tenant isolation, permissions | `api/deliveries.py` | `test_delivery_detail_and_tenant_isolation` | PASS |
| Partner token never reaches the browser (demo proxy) | `GET /demo/partner-status`, `PUT /demo/partner-scenario` (`demo:manage`) | `test_demo_proxy_keeps_the_partner_token_server_side` | PASS |
| No secrets or record values in logs | structured logs carry IDs, outcome, status only; error excerpts keep `code: title` only | live run: 0 occurrences of claimant, claim reference, bearer or token in API/worker logs | PASS |
| Live end to end | API + worker (`processing,inbound,delivery`, now also `reconciliation`) against Compose Postgres/Redis | approval → delivered in 410 ms, 1 attempt, receipt `SIM-…` | PASS |
| Per-partner rate limit (`rate_limit_per_sec`) | not enforced client-side yet; partner 429s are honoured | none | NOT VERIFIED (not built) |

## Milestone 07 acceptance criteria (review workbench, backend)

| Criterion | Code | Tests | Status |
|---|---|---|---|
| Review task created when a result needs review; none when auto-approvable | `reviews.service.on_new_result` (called from the processing success transaction) | `test_clean_claim_is_queued_claimed_and_approved`, `test_auto_approvable_document_gets_no_task` | PASS |
| One active task per document; reprocess supersedes it | partial unique index `uq_review_tasks_one_active`; cancel `superseded` | `test_reprocessing_supersedes_the_open_task` | PASS |
| Queue, claim, release | `GET /reviews`, `POST /reviews/{id}/claim|release` | `test_clean_claim_is_queued_claimed_and_approved`, `test_validation_override_needs_permission_and_reason` | PASS |
| Field corrections revalidate; original kept beside the correction | `correct_field` + `evaluate` (overlay, full four-layer validation); fields append-only | `test_invalid_field_blocks_approval_until_corrected_and_original_is_kept` | PASS |
| Uncertain fields must be confirmed or corrected | `unconfirmed_field` blocker; PATCH with the extracted value = confirmation | `test_uncertain_field_must_be_confirmed` | PASS |
| Approval blocked while mandatory conditions are open (422 `not_eligible` with blockers) | `decide` recomputes eligibility server-side | `test_invalid_field_blocks_approval_until_corrected_and_original_is_kept`, `test_missing_required_field_cannot_be_overridden`, `test_unknown_document_cannot_be_approved_but_can_be_rejected` | PASS |
| Validation overrides need `reviews:override_validation` and a reason; recorded on the decision | override keys per blocker | `test_validation_override_needs_permission_and_reason` | PASS |
| Classification holds released only by a reviewer's explicit, reasoned confirmation (never automatically) | `classification_hold` blocker, `reviews:decide` | `test_classification_hold_can_be_confirmed_by_a_reviewer_with_a_reason` | PASS |
| Reasons required for reject, request-correction and configured field corrections | `reason_code` checks, `reason_required_fields` | `test_reject_and_request_correction_need_a_reason`, `test_reason_required_for_configured_fields` | PASS |
| Optimistic concurrency (stale version 409; double claim 409; only the assignee edits) | `lock_task` (row lock + `expected_version`) | `test_stale_versions_and_double_claims_are_rejected` | PASS |
| Decisions and corrections append-only; blocked approvals audited | migration `0007` trigger; `record_independent` | `test_decisions_and_corrections_are_append_only`, `test_blocked_approval_is_audited` | PASS |
| Segregation of duties on the real endpoints | `require(P.REVIEWS_DECIDE)` | `test_only_reviewers_can_decide` (intake, integrations, admin → 403), `test_other_tenant_cannot_see_tasks` | PASS |
| Approved record captured for delivery | `review_decisions.approved_record` (normalized values after corrections, per instance, with schema version) | `test_clean_claim_is_queued_claimed_and_approved` | PASS |
| Review UI | frontend `ReviewWorkbenchPage` (Track C) against the real API | pending Track C live wiring | NOT VERIFIED |

## Milestone 05 acceptance criteria (extraction and pipeline wiring)

| Criterion | Code | Tests | Status |
|---|---|---|---|
| OCR/text behind a provider interface, deterministic local adapters | `providers/text.py` (`PdfTextLayer`, `FixtureImageOcr`) | `test_pdf_text_layer_reads_lines_with_boxes_and_flags_pages_without_text`, `test_fixture_ocr_reads_each_tiff_frame_and_never_guesses` | PASS |
| Pages without text are never guessed | `no_text_layer` / `no_ocr_text` → `unreadable` → classification hold | `test_unreadable_document_is_held_for_review` | PASS |
| Six-decision classifier wired into attempts and persisted | `processing/pipeline.classify`, `classification_runs` | `test_claim_package_is_classified_extracted_validated_and_pinned`, `test_unreadable_document_is_held_for_review` (conservation ok) | PASS |
| Unknown types held, not forced into a schema | `decision.decide` → `unknown_document_type` | `test_unknown_document_type_is_held` | PASS |
| Extraction behind a provider interface; confidence labelled synthetic | `extraction/extractor.py` (`LabelExtractor`), `confidence_source` | `test_label_extraction_with_provenance`, `test_conflicting_values_lower_confidence_and_are_reported`, `test_ocr_text_gets_lower_synthetic_confidence` | PASS |
| Active schema snapshotted per attempt; results pinned to it | `persist.snapshot_schemas`, `extraction_results.schema_version_id` | `test_reprocess_moves_current_and_old_results_keep_their_schema_version` | PASS |
| Validation separate from extraction and confidence | `validation.validate` after extraction, never reads confidence | `test_high_confidence_never_bypasses_validation` | PASS |
| Review decision: fields not whole documents; all six trigger kinds | `extraction/decision.py` | `test_invalid_and_contradictory_fields_are_flagged_individually`, `test_ambiguous_dates_are_flagged_not_guessed`, `test_clean_invoice_alone_is_auto_approvable` | PASS |
| Results and fields append-only; `is_current` moves only on success | migration `0006` triggers, `persist.persist` | `test_results_and_fields_are_append_only`, `test_failed_reprocessing_keeps_last_good_result` | PASS |
| Source text access-controlled and never logged | `api/results.py` (needs `documents:download`); logs carry IDs only | `test_source_text_needs_download_permission_and_tenants_are_isolated`; live run: 0 occurrences of field values in API/worker logs | PASS |
| Results API with tenant isolation | `GET /documents/{id}/results`, `/classification` | same test | PASS |
| Live end to end | API + worker against Compose Postgres/Redis | claim form + invoice PDF: two instances, 15 fields extracted and valid, `review_required` by claim-form policy, 409 ms upload to result | PASS |

## Milestone 06 acceptance criteria

| Criterion | Code | Tests | Status |
|---|---|---|---|
| Versioned schema per document type | `schema_definitions`, `schema_versions` (migration `0005`) | `test_draft_edit_activate_retires_previous` | PASS |
| Invalid configurations rejected | `schemas/spec.py` consistency validator, `service.parse_spec` → 422 `invalid_schema` | `test_invalid_schema_configs_rejected`, `test_invalid_configuration_rejected` | PASS |
| Explicit activation; previous retired; at most one active | `service.activate`, partial unique index | `test_draft_edit_activate_retires_previous` | PASS |
| Active versions immutable (API and DB) | `update_draft` 409 `schema_immutable`; trigger `schema_versions_guard` | same test (API 409 + direct SQL UPDATE rejected) | PASS |
| Schema changes audited | `schema.draft_created/draft_updated/activated` | same test (audit query) | PASS |
| Only `schemas:manage` can change; tenant isolation | `require(P.SCHEMAS_MANAGE)`, tenant 404 | `test_only_schema_managers_can_change`, `test_other_tenant_schema_is_404` | PASS |
| Four deterministic validation layers, separate from confidence | `validation/engine.py` (structural, field, cross_field, business) | `test_validation_engine.py` (16 tests, parametrized), `test_high_confidence_does_not_bypass_validation` | PASS |
| Ambiguous dates flagged, not guessed | `validation/normalize.py` `ambiguous_date` | `test_date_parsing` | PASS |
| Dry-run validation without storing | `POST /schemas/dry-run` | `test_dry_run_reports_layers_without_storing` | PASS |
| Default schemas seeded active | `seed.seed_schemas`, `schemas/defaults.py` | `test_seeded_defaults_are_active`, `test_all_default_schemas_are_valid` | PASS |
| Results pinned to the schema version that produced them | `extraction_results.schema_version_id` | `test_reprocess_moves_current_and_old_results_keep_their_schema_version` | PASS |

## Later milestones (summary rows; expanded when each milestone starts)

| Prompt | Area | Status |
|---|---|---|
| 03 | Users, roles, permissions, tenant scoping, audit events, negative authz tests | PASS (see M03 table) |
| 04 | Upload validation, storage abstraction, documents/versions, jobs, duplicate policy | PASS (see M04 table) |
| 05 | Six-decision classification, evidence layer, profiles, extraction, provenance, scenario harness | PASS (Track A table for classification; M05 table for extraction, provenance and wiring) |
| 06 | Versioned schemas, activation, 4 validation layers | PASS (see M06 table) |
| 07 | Review tasks, corrections, approval gates, concurrency, review UI | Backend PASS (see M07 table); review UI wired to the real API and checked live (Track C, Prompt 14 section) |
| 08 | Inbound webhooks: HMAC, replay window, dedupe | PASS (Track D table); routers mounted in `main.py` |
| 09 | Outbox, leases, retries, backoff, DLQ, replay | PASS (see M09 table) |
| 10 | Simulated partner + 9 failure scenarios | Partner side PASS (Track B); 8 of 9 demonstrations PASS end to end in `tests/delivery/` (M09 table), #5 duplicate webhook PASS in Track D tests; failure-lab UI wired to the live demo proxy (Track C, see delivery wiring update below) |
| 11 | Ops console, delivery detail, reconciliation | Backend metrics and reconciliation PASS (see M11 table). Delivery list, DLQ and delivery detail with replay wired to the M09 API and checked live in Chromium (Track C). Operations page wired to the M11 metrics and reconciliation endpoints and checked live in Chromium (Track C, see operations wiring update below) |
| 12 | End-to-end correlation, metrics, cost tracking | Backend PASS (see M12 table). Console PASS, live (Track C): workflow rates with numerator/denominator, usage by kind (never summed, synthetic labelled as no bill), evaluation with disclaimers, alerts, document trace with gaps, delivery history and redaction. Actual and estimated usage rows checked in tests only (no hosted provider in the default build) |
| 13 | Adversarial/invariant suite | PASS (risk and invariant map in docs/milestones/M13.md; 19 new tests incl. seeded randomized workflow; one real gap found and fixed: re-approval after reprocessing no longer resubmits a delivered claim) |
| 14 | 12 console pages | Built by Track C (see Prompt 14 section below). Inbox, detail (incl. M05 results), review queue and workbench (M07), event explorer and partner list (M08), schemas, audit and users/roles, deliveries, DLQ, delivery detail and the demo-scenario failure lab (M09) wired to the real API and checked in Chromium; operations metrics and reconciliation (M11) and the M12 observability views (alerts, workflow, usage, evaluation, trace, delivery history) wired and checked live; nothing in the console is mocked any more. M14 interaction audit: all 12 pages at desktop and phone width, 0 axe violations, 0 overflow, keyboard/dialog/state/pagination/submission checks live (see M14 interaction audit below) |
| 15 | Documentation set | PASS (see M15 table): generated reference with a drift test, live-verified curl walkthrough and API guide, all 14 listed deliverables |
| 16 | Evaluation + final audit | PASS with recorded exceptions (see Final audit section): evaluation report, 10 failure demonstrations, full audit. One FAIL (automatic data retention) and three NOT VERIFIED items, all listed |

## Prompt 10, partner side (Track B, 2026-10-26)

Evidence: `backend/tests/partner_sim/` (67 tests), run against the compose Postgres with a real uvicorn server for transport-level faults. Contract and recipes: [docs/partner-sim.md](partner-sim.md).

| Requirement | Code | Tests | Status |
|---|---|---|---|
| Separate router and `sim_` tables, own migration | `partner_sim/`, `migrations/versions/b001_partner_sim.py` | `test_b001_upgrade_downgrade_round_trip`; `tests/test_migrations.py` model/migration diff now includes `sim_*` | PASS |
| Validates incoming records | `partner_sim/schemas.py::ClaimSubmission` (extra fields forbidden) | `test_invalid_records_are_rejected_without_echoing_values` (11 cases), `test_missing_required_field_is_422`, `test_non_json_body_is_400`, `test_oversized_body_is_413` | PASS |
| Requires `Authorization` | `router._authenticate` (constant-time compare; 503 when unconfigured, placeholder refused) | `test_bad_credentials_are_401_and_nothing_is_stored` (3), `test_unconfigured_partner_answers_503_not_open_access`, `test_placeholder_token_is_refused` | PASS |
| Enforces idempotency: same key + body → original response | `service.submit_claim` (advisory lock, one transaction) | `test_repeat_with_same_key_and_body_returns_original_response`, `test_key_order_and_whitespace_do_not_change_the_request_hash`, `test_concurrent_requests_with_same_key_create_exactly_one_claim` (12 parallel → 1 claim) | PASS |
| Same key, different body → 409 | same | `test_same_key_with_different_body_is_409_and_creates_nothing` | PASS |
| Persists accepted operations; deterministic responses | `sim_claims`, `sim_idempotency_records`; claim number derived from key | `test_valid_claim_is_accepted_and_readable`, `test_claim_number_is_deterministic_per_key` | PASS |
| Test-only status endpoint | `GET /_status` (404 outside local/test) | `test_status_filters_by_key_and_document`, `test_scenario_endpoints_are_404_outside_local_even_with_flag_on` | PASS |
| Fault injection disabled/protected outside local demo | `settings.fault_injection_allowed` (env local/test AND flag), checked per request, 404 before body validation | `test_scenario_endpoints_are_404_when_flag_is_off`, `..._outside_local_even_with_flag_on` (staging, production), `test_stored_scenario_is_ignored_once_injection_is_disabled`, `test_scenario_requires_partner_credentials` | PASS |
| Scenario: success | `mode=success` | `test_success_mode_clears_the_scenario` | PASS |
| Scenario: 429 + Retry-After | `rate_limited` | `test_rate_limited_returns_429_with_retry_after` | PASS |
| Scenario: 500 | `server_error` (500/502/503/504) | `test_server_error_returns_configured_5xx` (4) | PASS |
| Scenario: slow | `slow` | `test_slow_response_delays_then_succeeds` | PASS |
| Scenario: connection reset | `connection_reset` (cut-off response) | `test_connection_reset_is_a_transport_error_and_persists_nothing` | PASS (simulated as truncated response, see limits in partner-sim.md) |
| Scenario: invalid response payload | `invalid_response` (after commit) | `test_invalid_response_after_commit_then_retry_gets_valid_stored_response` | PASS |
| Scenario: duplicate request | idempotency | see idempotency rows; `test_different_keys_for_same_document_create_two_claims_and_are_reported` | PASS |
| Scenario: authentication failure | `auth_failure` | `test_auth_failure_returns_401_even_with_valid_credentials` | PASS |
| Scenario: temporary outage | `outage` + `duration_s` | `test_outage_returns_503_until_changed`, `test_temporary_outage_recovers_after_its_duration` | PASS |
| Scenario: recover after N failures | `fail_count` (atomic decrement) | `test_recovers_after_configured_number_of_failures`, `test_fail_count_is_exact_under_concurrency` (10 parallel, N=3 → exactly 3 faulted) | PASS |
| Scenario: commit then timeout | `commit_then_timeout` | `test_commit_then_timeout_persists_and_retry_returns_the_stored_result` (client timeout 0.5 s, retry → same claim, 1 claim total) | PASS |
| Attempt evidence per operation | `sim_request_log` | `requests_by_outcome` asserted in most tests above | PASS |
| No secrets or claim content in logs or errors | structured logs carry outcome/key/mode only | `test_logs_never_contain_token_or_claim_content`; 401/409/422 tests assert no echo | PASS |
| 9 demonstration scenarios end to end | needs delivery engine | partner-side tests mapped in partner-sim.md | NOT VERIFIED (pending M08/M09) |

## Track A: six-decision classification engine (Prompt 05 classification part)

Pure library `backend/src/intakeflow/classification/`, profiles `backend/profiles/`, catalog `backend/catalog/`, scenarios `backend/tests/scenarios/`. Evidence is the cited test passing on 2026-10-26 (104 classification tests; full backend suite 129 passed). PASS means verified on synthetic fixtures written by the same author as the rules, not production accuracy.

| # | Requirement (contract / doc 05, 05a, 08) | Code | Tests | Status |
|---|---|---|---|---|
| A1 | Six decisions per page/instance, model-independent output contract | `models.py`, `engine.classify_package` | `test_engine::test_six_grades_present_for_every_page_and_instance`, `test_voters::test_uncontested_package_is_provider_independent` | PASS |
| A2 | Six independent grades, never blended; no numeric confidence; provider value stored beside grade | `models.SixGrades`, `Grade.provider_reported` | `test_no_numeric_confidence_is_emitted_without_a_provider`, `test_ambiguous_instances_hold_with_both_readings` (identity HIGH while boundary LOW), CLS-0025 | PASS |
| A3 | Identity: strong / supporting / weak / negative / cross-page; referenced or out-of-zone titles not counted | `identity.py`, engine `_cross_page_identity` | `test_identity.py` (11 tests), CLS-0003, CLS-0026, CLS-0028 | PASS |
| A4 | No profile match: UNKNOWN + "No configured Knowledge Profile — inferred classification."; CLOSEST hint, KNOWN_UNSUPPORTED visible | `identity._unknown`, engine | `test_unknown_instance_carries_the_no_profile_statement`, `test_closest_is_a_hint_only...`, `test_known_but_disabled_type_is_visible_and_held`, CLS-0006 | PASS |
| A5 | Boundary: do-not-split; START_NEW by decisive signal or ≥2 corroborating; else AMBIGUOUS, never defaulted | `boundary.py` | `test_boundary_rule_table` (11 cases), `test_heading_change_alone_does_not_split`, CLS-0002/0016/0017/0025 | PASS |
| A6 | Keyword/supporting terms never raise boundary, instance or completeness | `boundary.collect_signals` uses structural signals only | `test_keyword_terms_are_never_boundary_signals` | PASS |
| A7 | Instance: false-merge protection, differentiators, copies/versions separate, AMBIGUOUS with both readings | engine `_reattach_orphans`, `_relations` | CLS-0001/0008/0009/0010/0011 | PASS |
| A8 | Sequence: source order never reordered; independent findings; missing pages only on affirmative evidence | `sequence.py` | `test_source_order_is_never_reordered`, CLS-0004/0005/0007/0011 | PASS |
| A9 | Completeness: four states, per instance, after assembly, identity kept when incomplete | `completeness.py` | `test_completeness_is_per_instance...`, `test_incomplete_instance_keeps_its_identity`, CLS-0018/0019/0020/0024 | PASS |
| A10 | Typed anomalies, never one generic flag | engine findings | scenario `anomalies_include` checks across 20 scenarios | PASS |
| A11 | Requirement intelligence out of scope | `classify_package` takes no requirement input | `test_engine_takes_no_requirement_input`, CLS-0021 | PASS |
| A12 | Family is context only, never grouping | family only copied to output | by construction (no code path reads it); no dedicated test | NOT VERIFIED (no test) |
| A13 | Insufficient context stated; visual evidence recommended | engine statements, unreadable pages | CLS-0014, CLS-0015 | PASS |
| A14 | Per-document hold, siblings proceed; hold-rate alarm never auto-releases | `_hold_reasons`, `Policy` | `test_hold_isolation...`, `test_hold_rate_alarm_never_releases` | PASS |
| A15 | Page conservation asserted every run | `_conserve`, `ConservationError` | `test_page_conservation_violation_fails_the_attempt`, `test_conservation_counts_every_page` | PASS |
| A16 | Effective config hash + engine version on every run | `config_hash`, `ENGINE_VERSION` | `test_config_hash_tracks_profiles_and_policy`, `test_deterministic_output` | PASS |
| A17 | Profiles in versioned YAML, validated; new type by config only | `profiles.py`, `backend/profiles/*.yaml` (6 types) | `test_profiles.py` incl. `test_new_type_is_onboarded_by_profile_alone` | PASS |
| A18 | Voters: one vote, only on contested items, capped, disagreement holds, text as untrusted data | `voters.py`, engine `_vote_*` | `test_voters.py` (8 tests) | PASS |
| A19 | Identifiers masked in evidence and output | `evidence.mask` | `test_identifiers_are_masked_in_evidence_refs`, `test_no_raw_identifiers_in_the_inventory` | PASS |
| A20 | Embedded instructions are data only, reported | evidence `_INSTRUCTION` | CLS-0022 | PASS |
| A21 | Scenario harness: data-only scenarios, partial expectations, one test ID each, scored by edge-case ID | `scenarios.py`, `tests/classification/test_scenarios.py` | 28 scenarios pass; `test_catalog.py` | PASS |
| A22 | Eval: eight metrics + AMBIGUOUS rate, hold rate, silent-wrong rate, dataset version/size, disclaimer | `eval.py`, `python -m intakeflow.classification eval classify` | `test_eval.py` | PASS |
| A23 | Sealed test set never used for tuning | `sealed` flag supported | none exists yet | NOT VERIFIED (user's scenarios will be the first independent set) |
| A24 | Incremental (chunked) processing with carried context | whole-package API only | none | NOT VERIFIED (not built) |

## Prompt 14: frontend console (Track C, 2026-10-26)

Scope: console shell and all 12 pages against the design contract (doc 04). Since M12 every page reads the real API and nothing is mocked; the dev mock layer (`src/mocks/handlers.ts`) is empty. Evidence: vitest (78 tests in `frontend/src/**/*.test.tsx`, run against stand-ins that follow the server rules), and Playwright runs in Chromium against the real API and worker, recorded in the update paragraphs below and in the M14 interaction audit.

| Requirement | Evidence | Status |
|---|---|---|
| 1 Overview dashboard | `pages/OverviewPage.tsx`; live system status + metrics + review queue; `shell.test.tsx` "labels mocked sections and leaves live sections unlabelled" | PASS, live: metrics from `GET /operations/metrics` (24h) unlabelled, with firing alerts and human review / processing completion rates (M12); hidden without `operations:read` |
| 2 Document inbox (filter, pagination, upload) | `DocumentInboxPage.tsx`; `documents.test.tsx` pagination, filter/empty state, separate state badges, upload with Idempotency-Key and failure path | PASS, live: Chromium against the real M04 API (list, filters, upload as intake operator) |
| 3 Document detail and processing timeline | `DocumentDetailPage.tsx`; `documents.test.tsx` timeline/attempts/reprocess/archive with required reason; M05 results card (six grades as levels, routing, field confidence with its source, invalid fields flagged, classification run) from `GET /documents/{id}/results` and `/classification`; `documents.test.tsx` "shows extraction results…" | PASS, live: Chromium against the real API showed a processed synthetic claim form with 9 fields, grades and timeline |
| 4 Extraction and review workbench | `ReviewQueuePage.tsx`, `ReviewWorkbenchPage.tsx` on the real M07 API: preview, fields with findings, labelled confidence (synthetic flagged), evidence/page refs, confirm vs correct (reason when the schema requires it), extracted value kept beside the correction, blockers with override hints, approve (with per-blocker override reasons when permitted) / reject / request correction with reason code, reload on 409 and 422 `not_eligible`, history; `review.test.tsx` (8 tests) against a stand-in following the server rules | PASS, live: Chromium against the real API: claim, refused correction without reason (422 `reason_required` shown inline), corrections, approve; claim/release; reject with reason code; senior reviewer approve with overrides |
| 5 Schema and validation configuration | `SchemasPage.tsx`: version picker, fields with constraints and critical flags, rules, review policy, JSON draft editor (create/PUT), confirmed activation, dry run; `schemasAuditUsers.test.tsx` | PASS, live: Chromium showed the 6 seeded types from `GET /schemas` and `/schemas/{id}/versions/{n}` |
| 6 Integration partner configuration | `PartnersPage.tsx` on `GET /integrations`: webhook endpoint, delivery endpoint, rate limit, secrets as references only. The API has no partner write endpoints, so the console offers no add/edit/enable (said on the page); `events.test.tsx` | PASS (read), live: Chromium listed the seeded partner with its secret reference. Editing NOT BUILT (backend) |
| 7 Webhook and event explorer | `EventsPage.tsx`, `EventDetailPage.tsx` on the real M08 API: every delivery incl. rejected/duplicate/conflict with HTTP status and auth outcome, filters (state, partner, type, event ID), duplicate ↔ original links, state history, job, payload only with `events:read_payload` (viewing audited), retention note, replay (dead-lettered + retained payload) and resolve with reason and `expected_version`; `events.test.tsx` (8 tests) | PASS, live: Chromium on real signed webhooks (202 new, 200 duplicate, 401 forged, 401 stale, 409 conflict, ping), resolved a processed event |
| 8 Delivery operations dashboard | `DeliveryOpsPage.tsx`: metrics with explicit window and definitions, deliveries table (filters: state, document), reconciliation run + findings | PASS, live: deliveries (M09), metrics with window 1h/24h/7d and per-metric definitions, partner health, queues, latency p50/p95, error categories and retry distribution (M11), reconciliation runs queued and followed to completion, findings filtered by resolution (incl. all), kind and document; M12 alerts, workflow rates and timings, provider failures, usage by kind and offline evaluation with disclaimers |
| 9 Failed events and DLQ | `FailuresPage.tsx`; test lists dead-lettered deliveries and failed event kinds | Failed inbound events PASS, live (Chromium listed real rejected events); dead-lettered deliveries PASS, live (Chromium listed a real dead-lettered delivery after a partner outage) |
| 10 Delivery attempt detail and replay | `DeliveryDetailPage.tsx`: attempts, HTTP status, error category, next retry, correlation ID, idempotency key ref, eligibility + reason, history and operator actions from the detail response (M12, no `audit:read` needed), masked fields listed; replay test asserts one request and one key on double click and no toast before the server answers; 409 `not_replayable`/`not_eligible` reload the page; polls every 2 s while in progress | PASS, live: replay of a real dead letter delivered with the same idempotency key; commit-then-timeout showed attempt 1 unknown (ReadTimeout), attempt 2 success, no duplicate claim |
| 11 Audit log | `AuditLogPage.tsx`: filters by entity, actor, action, outcome, correlation ID; actor names resolved via `/users` when permitted; `schemasAuditUsers.test.tsx` | PASS, live: Chromium showed real upload, download, denied and schema events |
| 12 Settings and demo scenarios | `SettingsPage.tsx`: session/permissions, theme, environment, users and roles (PUT with reason), simulated-partner scenario switch + receipts via a server-side proxy; tests for role change, permission hiding and scenario switch | Users/roles PASS, live. Demo scenarios PASS, live: scenario switch with mode options (Retry-After, status code, response delay), partner request counts and duplicate check through the M09 server-side proxy, and a watch list that follows new deliveries |
| Real auth wiring | `auth/AuthContext.tsx`; sign-in, refused sign-in, 401 → sign-in tests; Chromium run signed in through the real `/auth/dev-token` and `/me`, and a forged stored token returned to sign-in | PASS |
| Tables with filtering and cursor pagination | `components/DataTable.tsx`, `hooks/useCursorPager.ts`, filters in the URL | PASS |
| Loading, empty, error states | `components/States.tsx`; refresh keeps last data and flags refresh failure (`useResource`) | PASS |
| Accessible dialogs and forms, keyboard navigation | `ConfirmDialog.test.tsx` (focus in, Tab/Shift+Tab trap, Escape, focus restore, reason minimum); `shell.test.tsx` skip link + Tab/Enter navigation, mobile menu `aria-expanded` | PASS |
| Prevent repeated submissions | `useMutation` ref guard; `useMutation.test.tsx`; replay double-click test | PASS |
| Confirm consequential actions | ConfirmDialog on reprocess, approve/reject/request correction, schema activation, partner enable/disable, replay, reconciliation, partner scenario | PASS |
| No success before server confirms | toasts only from resolved responses; asserted in upload, reprocess, review reject, replay tests | PASS |
| Distinguish processing/review/delivery states | `StatusBadge` per machine with text label; test sees "Review: Approved" and "Delivery: Retry scheduled" in one row | PASS |
| Refresh after actions, handle stale data | every mutation refreshes; 409 `conflict_stale_version` reloads and explains (reprocess, field edit, partner tests) | PASS |
| Server enforces authorization regardless of UI | permissions only hide controls (`can()`); 403 shown as refusal (reject test) | PASS for UI behaviour; server side is M03 |
| No fake buttons / hardcoded live metrics; seeded data identified | every control calls a contract endpoint; mock responses carry `X-IntakeFlow-Data-Source: mock` and render a banner; live sections never show it (test + Chromium: 0 banners in live mode); production bundle checked for mock code (none) | PASS |
| Responsive, light/dark, contrast | M14 live run: all 14 routes at 1280px and 390px with 0px horizontal overflow (wide tables scroll inside a focusable region); axe-core 4.10 (WCAG 2.0/2.1 A and AA rules, including colour contrast) 0 violations on every route; dark theme screenshot | PASS |

Known limitations (2026-10-26): the PDF preview iframe renders blank in headless Chromium (no PDF viewer), so preview was checked in tests only; partner configuration is read-only because the API has no partner write endpoints; contrast is covered by axe's automated check (0 violations), not a manual audit of every state; in vitest the multipart upload success path is answered without parsing the body (jsdom FormData), and the real multipart path is covered by the live upload runs.

Live wiring update (Track C, 2026-10-26, branch `track-c-live-wiring`): types and pages for `/me`, users/roles, audit-events, documents, schemas and the M05 results/classification endpoints now follow the served API, and their mock handlers are deleted; tests use live stand-ins without the mock header (`frontend/src/test/liveApi.ts`). Vitest 49/49, lint, typecheck and build clean. Chromium run against the real API (Postgres, migrations, seed, API and worker) with the mock layer off: no 4xx/5xx from the live pages; the only 404s were from unbuilt endpoints (overview metrics, reviews, demo proxy), which the pages report honestly. Fixed along the way: the confirm dialog cleared a typed reason whenever its parent re-rendered (e.g. after a 403), so a retry was impossible. Remaining limitations: the PDF preview iframe renders blank in headless Chromium (no PDF viewer), so preview was not visually checked; mock deliveries reference document ids that do not exist live, so their document links 404 honestly.

Review wiring update (Track C, 2026-10-26, branch `track-c-review-wiring`): review types, queue, workbench and the overview review list follow the M07 API, and the review mocks are deleted. The test stand-in `frontend/src/test/liveReviews.ts` follows the server rules (versions, claim/assignee checks, confirmation vs correction, blockers, permission-checked overrides, reason codes). Vitest 54/54, lint, typecheck and build clean. In Chromium against the real API and worker, reviewer@ claimed a synthetic claim with an invalid amount and policy number. The server refused a correction without a reason, the reviewer corrected both fields with reasons, and approved. The reviewer then claimed and released a second task, and rejected it with a reason code. senior.reviewer@ approved a third task with an override reason per failed validation. Added along the way: the sign-in page now lists the seeded senior reviewer, the only seeded role with `reviews:override_validation`. Reason codes for reject and request correction are a console-side list, because the API accepts any `^[a-z][a-z0-9_]{1,63}$` code.

Events and partners wiring update (Track C, 2026-10-26, branch `track-c-events-wiring`): the event explorer, event detail, the failed-events list and the partner list follow the M08 API, and their mocks are deleted. The test stand-in `frontend/src/test/liveIntegrations.ts` follows the server rules (replay only dead-lettered with a retained payload, resolve dead-lettered or processed, version-guarded, payload only with `events:read_payload`). Vitest 61/61, lint, typecheck and build clean. Chromium against the real API and worker (`--queues processing,inbound`): real HMAC-signed webhooks gave 202 new, 200 duplicate, 401 forged, 401 stale timestamp, 409 conflict and a ping, all six shown in the explorer; a processed event was resolved with a reason. Replay of a dead-lettered event was checked in tests only; producing a dead letter live needs repeated processing failures. Fixed along the way: the overview no longer requests the review queue for users without `reviews:read` (it got 403 for integration operators).

Delivery wiring update (Track C, 2026-10-26, branch `track-c-delivery-wiring`): the delivery list, DLQ, delivery detail and replay follow the M09 API, and the Settings failure lab uses the live `/demo/partner-status` and `/demo/partner-scenario` proxy. Their mocks are deleted; only operations metrics and reconciliation (M11/M12) remain mocked. The test stand-in `frontend/src/test/liveDeliveries.ts` follows the server rules (replay only dead-lettered and still approved, optional Idempotency-Key, 409 `not_replayable`/`not_eligible`, `deliveries:replay` permission, 404 when fault injection is off). Vitest 68/68, lint, typecheck and build clean. Chromium against the real API and worker (`INTAKEFLOW_DELIVERY_MAX_ATTEMPTS=3`): admin@ set the partner to outage in the failure lab and a claim was approved; the watch list showed the delivery retrying and then dead-lettered without a reload; the partner was switched back to success; integrations@ replayed it from the DLQ with a reason and the detail page polled until delivered. The partner recorded 2 claims from 8 requests (6 faults) and no duplicates. Commit-then-timeout with a 12 s delay (above the 10 s read timeout): attempt 1 unknown (ReadTimeout), attempt 2 success with the same key, the partner answered it as a replay, and no duplicate claim. Fixed along the way: the watch list only polled while a known delivery was in progress, so a delivery created afterwards never appeared; it now watches for 3 minutes after a scenario change and has a manual "Watch for 3 minutes" button. Screenshots: `/mnt/project-files/track-c/screenshots-live/` (`lab_watching.png`, `lab_dead_lettered.png`, `delivery_replayed.png`, `delivery_commit_then_timeout.png`).

Operations wiring update (Track C, 2026-10-26, branch `track-c-ops-wiring`): the operations page and the overview metrics follow the M11 API, and the last mocks are deleted, so the dev mock layer is now empty. Metrics show the server's definition next to every number. The overview shows a subset and is hidden without `operations:read`. Reconciliation is queued with `POST /operations/reconciliation`, followed by polling until completed or failed, and a 409 `reconciliation_running` shows the active run instead of starting another. Findings are listed with severity, entity links, evidence, recommended action, seen count and resolution. The API returns open findings when no resolution is given, so the filter offers Open, Cleared and Auto resolved. The test stand-in `frontend/src/test/liveOperations.ts` follows these rules. Vitest 72/72, lint, typecheck and build clean. Chromium run against the real API and worker:

M12 wiring update (Track C, 2026-10-26, branch `track-c-m12-wiring`): the console shows everything M12 added, read from the API.

M14 interaction audit (Track C, 2026-10-26, branch `track-c-m14-polish`). Live run in Chromium against the real API and worker (M13 backend), mock layer off, seeded users. Each route was loaded as a user who may use it, at 1280px and 390px wide. For each route the run recorded: axe-core violations (WCAG 2.0/2.1 A and AA rules), horizontal overflow, mock banners, and API 4xx/5xx or page errors. Screenshots are in `/mnt/project-files/track-c/m14/`, named `<page>-desktop.png` and `<page>-phone.png`; the raw results are in `audit.json`.

| Page (route, user) | axe violations | Overflow at 1280 / 390 px | Mock banners | API errors | Page-specific interaction evidence |
|---|---|---|---|---|---|
| 1 Overview (`/`, admin@) | 0 | 0 / 0 | 0 | none | loading and error states per section; firing alerts; sections hidden without permission (`shell.test.tsx`) |
| 2 Document inbox (`/documents`, admin@) | 0 | 0 / 0 | 0 | none | live: loading state with a 1.5 s API delay; search filter in the URL leading to the empty state "No documents match"; state badges distinct (Processing, Review, Delivery, Possible duplicate); cursor pagination and upload in `documents.test.tsx` |
| 3 Document detail (`/documents/{id}`, admin@ / intake@) | 0 | 0 / 0 | 0 | none | live: Reprocess opened from the keyboard, focus moves into the dialog, Tab stays inside it, confirm disabled until a reason is given, Escape returns focus to the button; a missing document shows the error state with a reference and Try again; trace section; M13 resubmission notice (test) |
| 4 Review queue and workbench (`/reviews`, `/reviews/{id}`, reviewer@) | 0 | 0 / 0 | 0 | none | confirm vs correct, approve/reject/request correction with confirmation, reload on 409 (`review.test.tsx`, 8 tests) |
| 5 Schemas (`/schemas`, admin@) | 0 | 0 / 0 | 0 | none | activation confirmed, dry run (`schemasAuditUsers.test.tsx`) |
| 6 Partners (`/partners`, integrations@) | 0 (1 before the fix) | 0 / 0 | 0 | none | read-only, said on the page |
| 7 Events and event detail (`/events`, `/events/{id}`, integrations@) | 0 | 0 / 0 | 0 | none | filters, replay/resolve with reason and version, stale reload (`events.test.tsx`) |
| 8 Delivery operations (`/deliveries`, integrations@) | 0 | 0 / 0 (142 px on the phone before the fix) | 0 | none | live: Run reconciliation opens a confirmation first (0 requests before confirm); two clicks on Start run in the same frame sent 1 POST; with a 1.5 s delay the button showed Working… and no success toast appeared until the 202; the latest run updated afterwards without a reload |
| 9 Failed events and DLQ (`/failures`, integrations@) | 0 | 0 / 0 | 0 | none | dead-lettered deliveries and failed event kinds (`integrations.test.tsx`) |
| 10 Delivery detail (`/deliveries/{id}`, integrations@) | 0 | 0 / 0 (71 px on the phone before the fix) | 0 | none | replay sends one key on double click; polls while in progress; history without `audit:read`; explanation for a cancelled delivery (M13) |
| 11 Audit log (`/audit`, admin@) | 0 | 0 / 0 (282 px on the phone before the fix) | 0 | none | live: Next showed page 2 with different rows, Previous returned to page 1; the action filter `document.uploaded` (in the URL) returned 12 rows, all matching |
| 12 Settings (`/settings`, admin@) | 0 | 0 / 0 (55 px on the phone before the fix) | 0 | none | role change with reason, scenario switch with confirmation, watch list (tests and the M09 live run) |

Cross-page checks, live:
- The first Tab reaches "Skip to content", and Enter moves focus to `#main`.
- The focused control shows a 3px solid outline.
- The sign-in page and the top bar ("Demo environment · synthetic data") identify the data as seeded and synthetic.
- Dark theme screenshot: `theme-dark-deliveries.png`.

Fixed in M14:
- Tables written by hand (16, across 8 files) were not in a scroll container, and screen-reader-only text inside tables escaped the clipping. On phones this widened the page by up to 282 px. They now use a shared `TableWrap` (a scroll region with `position: relative`).
- Scrollable table regions, including DataTable, were not keyboard-focusable (axe `scrollable-region-focusable`). They are now a labelled region with `tabindex=0`; there is a test for this.
- A 404 `not_found` now says the record does not exist, belongs to another tenant, or the link is wrong. Sign-in says no user has that email.

M13 values:
- A delivery cancelled with cause `superseded_by_new_approval` explains that the newer approval replaced it.
- Document detail explains `delivery.resubmission_blocked`.
- `resubmission_blocked` is in the findings kind filter.
- Both explanations have tests.

Checks: vitest 78/78, lint, typecheck and build clean.
- **Operations page:** alerts (firing first, with the note that nothing notifies anyone); workflow rates, each with its numerator and denominator; review turnaround, queue wait and partner latency p50/p95; provider failures; open review tasks; provider usage in three separate tables (actual, estimated, synthetic), never added up, with synthetic costs labelled "local, no bill"; the latest offline evaluation of each suite, always with its disclaimer. The findings filter now offers "All resolutions".
- **Overview:** firing alerts, plus the human review and processing completion rates.
- **Document detail:** a Trace section listing every stored step with its state, correlation ID (linked to the audit log) and identifier links, with gaps flagged.
- **Delivery detail:** history and operator actions from the detail response, so it works without `audit:read`, plus the list of masked payload fields.

Checks: vitest 75/75, lint, typecheck and build clean.

Chromium run against the real API and worker, after `python -m intakeflow.evaluation run` and a newly approved claim:
- the trace showed 10 steps, no gaps and 2 correlation IDs;
- one alert was firing (lowest partner availability, 30.4% against 95%, from earlier fault drills);
- workflow rates showed their counts, for example upload acceptance 12 of 12;
- usage showed three synthetic rows at 0.000000 USD, labelled local with no bill;
- both evaluation suites showed their disclaimers;
- a replayed delivery's history showed the retries, the dead letter, `delivery.replayed` by the operator, delivery and reconciliation;
- the payload showed `claimant_name` as `[REDACTED]`.

Screenshots: `m12_overview.png`, `m12_trace.png`, `m12_ops.png`, `m12_delivery_history.png`.
- Metrics on both pages carried no mock banner.
- A commit-then-timeout with 3 failures dead-lettered a delivery while the partner held the claim.
- integrations@ ran reconciliation: one new `receiver_accepted_missing_local` finding, seen 1×.
- A rerun added no new finding and raised it to 2×.
- integrations@ replayed it from the finding's delivery link.
- The next run cleared it as `auto_resolved` and marked the operation reconciled.
- The partner reported no duplicate claims.

Two `missing_outbox` findings for documents approved before M09 stayed open, which is correct. Screenshots: `ops_overview.png`, `ops_health.png`, `ops_finding_open.png`, `ops_finding_resolved.png` in `/mnt/project-files/track-c/screenshots-live/`. Prompt 11 metrics not served by M11 (human review rate, processing completion) are not shown, since the API does not provide them yet.

## Prompt 08: inbound webhooks and event normalization (Track D, 2026-10-26)

Branch `track-d-webhooks`. Code: `backend/src/intakeflow/integrations/`, migration `d001` (after `0007`). Contract and operating guide: [docs/integrations/webhooks.md](integrations/webhooks.md). Tests: `backend/tests/integrations/` (56 tests). Full backend suite on the branch after merging main (M07): 451 passed; ruff, ruff format and mypy `--strict` clean.

| Requirement | Code | Tests | Status |
|---|---|---|---|
| Inbound webhook contract defined | `integrations/contract.py`, docs/integrations/webhooks.md | `test_valid_webhook_is_persisted_and_queued_before_202` | PASS |
| Payload structure and size validated | `router._read_body` (chunked cut-off), `service._parse` (envelope, per-type model, strict base64, optional sha256, decoded size) | `test_missing_required_fields`, `test_missing_envelope_fields`, `test_invalid_event_contents` (5 cases), `test_malformed_json`, `test_oversized_payload`, `test_oversized_attached_document` | PASS |
| HMAC signature (documented demo scheme) | `integrations/signing.py`: HMAC-SHA256 over `timestamp.body`, constant-time, `v1=` rotation | `test_invalid_signature_is_rejected_and_recorded`, `test_tampered_body_fails_signature`, `test_missing_signature_headers`, `test_rotation_accepts_any_valid_v1_entry` | PASS |
| Timestamp / replay window | `WebhookSettings.timestamp_tolerance_s` (300 s, both directions) | `test_replay_outside_time_window_is_rejected` (−301, +301, −3600), `test_replayed_old_request_with_original_signature_is_rejected` | PASS |
| Partner and event type identified; secrets as references | `partners` table, `inbound_hmac_secret_ref` → env; weak/missing secret → 503 | `test_unknown_partner_is_404_and_not_stored`, `test_disabled_partner_is_refused`, `test_missing_or_weak_secret_is_a_503_not_an_accept` (3), `test_partner_list_shows_secret_references_only` | PASS |
| Event ID and delivery metadata recorded | `inbound_events`: `partner_event_id`, `delivery_metadata`, `delivery_count`, `last_delivery_at`, `http_status` | `test_duplicate_event_returns_original_and_queues_once`, `test_detail_lists_repeat_deliveries` | PASS |
| Supported event types normalized | `service.normalize`: `claim.document_submitted` → document via `documents.service.ingest`/`add_version` (`source=webhook`, `inbound_event_id`); `partner.ping` → acknowledged | `test_processing_creates_a_webhook_document_with_provenance`, `test_ping_is_acknowledged_without_a_document` | PASS |
| Persist before acknowledging | own transaction committed in `router._persist` before the response | `test_database_failure_before_ack_returns_503_and_stores_nothing`, `test_commit_failure_is_not_acknowledged` | PASS |
| Asynchronous processing queued | job `process_inbound_event` (queue `inbound`) in the same transaction; worker default queues `processing,inbound` | `test_valid_webhook_is_persisted_and_queued_before_202`, `test_worker_unavailable_after_durable_acceptance` | PASS |
| Appropriate HTTP status codes | 202/200/401/403/404/409/413/422/503 table in webhooks.md | all of the above | PASS |
| Payload trust fields ignored | tenant from partner row only; `verified`/`tenant_id`/`source` have no effect | `test_payload_claims_of_trust_are_ignored` | PASS |
| Dedupe key documented and scoped | `(partner_id, partner_event_id)`, partial unique index over accepted states | `test_duplicate_event_returns_original_and_queues_once`, `test_concurrent_identical_deliveries_accept_exactly_once`, `test_rejected_delivery_does_not_block_a_valid_retry` | PASS |
| Same event twice | 200 + original, one job | `test_duplicate_event_returns_original_and_queues_once` | PASS |
| Same ID, different payload | 409 `event_id_conflict`, recorded, audited, original untouched | `test_same_event_id_different_content_is_409` | PASS |
| Two events, same business object | advisory lock on `(partner, claim_reference)`; created / new_version / linked_existing | `test_two_events_for_the_same_claim_link_to_one_document`, `test_replay_never_duplicates_the_business_record` | PASS |
| Sender retries after timeout | same body, new timestamp → 200 duplicate | `test_sender_retry_after_timeout_is_a_duplicate` | PASS |
| Signature failure | 401, rejected row without body, audit `denied` | `test_invalid_signature_is_rejected_and_recorded` | PASS |
| Webhook dedupe not conflated with business duplicates | dedupe in `receive`; linking in `normalize`; M04 hash flag unchanged | `test_two_events_for_the_same_claim_link_to_one_document` | PASS |
| Event state: received time, auth outcome, payload hash, state, attempts, correlation ID | `inbound_events` columns + `lifecycle_events` (machine `inbound_event`) | `test_valid_webhook_is_persisted_and_queued_before_202`, `test_payload_visible_only_with_read_payload_and_audited` | PASS |
| Raw payload retention limited and access-controlled | no body on rejected rows; base64 dropped after success; `purge_payloads`; payload only with `events:read_payload`, views audited | `test_processing_creates_a_webhook_document_with_provenance`, `test_payload_purge_respects_retention_and_keeps_dead_letters`, `test_payload_visible_only_with_read_payload_and_audited` | PASS (purge has no scheduler yet) |
| Transient vs permanent processing failures, bounded retries, dead letter | `integrations/handler.py` | `test_transient_failure_retries_then_succeeds`, `test_retries_are_bounded_then_dead_lettered`, `test_permanent_content_failure_is_dead_lettered_visibly` | PASS |
| Stale worker cannot overwrite (I9) | claim-token fencing on both transactions | `test_stale_worker_cannot_overwrite_newer_state` | PASS |
| Event explorer list/detail; replay gated by `events:replay` with reason | `router.events_router`, `service.replay` / `resolve` | `test_list_and_filter_events`, `test_events_require_permission`, `test_replay_requires_permission_and_reason`, `test_replay_requeues_and_preserves_history`, `test_replay_with_stale_version_is_409`, `test_concurrent_replays_only_one_wins`, `test_manual_resolution`, `test_other_tenant_cannot_see_events` | PASS |
| Secrets not logged | logs carry slugs/IDs only | `test_secrets_and_signatures_are_not_logged`; live run: secret not in API log | PASS |
| Migration round-trip and model registry | `d001` | `test_upgrade_downgrade_upgrade_on_empty_database`, `test_model_registry_covers_every_migrated_table` | PASS |
| Live run | uvicorn with the three routers mounted + `python -m intakeflow.worker --once` on a fresh migrated, seeded database | new → 202 queued; same again → 200 duplicate; forged → 401; worker → `processed`/`created_document`, `delivery_count` 2 | PASS (scratch app; `main.py` mount pending merge) |

Edge-case IDs: Prompt 10 demonstration 5 ("same webhook arrives multiple times") is covered at the receipt and processing level by the dedupe tests above. The full end-to-end demonstration through delivery still needs M09.

**Not built in this track:** `POST/PATCH /integrations` (partner editing), per-partner inbound rate limiting, a scheduler for `purge_payloads`.
