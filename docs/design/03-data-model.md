# 03 — Data Model

All tables have `id uuid pk`, `created_at timestamptz` (UTC). Mutable aggregates have `updated_at` and an integer `version` column for optimistic concurrency. Tenant-scoped tables carry `tenant_id` and every query goes through a tenant-scoped repository helper.

```mermaid
erDiagram
  TENANT ||--o{ USER : has
  USER ||--o{ USER_ROLE : has
  ROLE ||--o{ USER_ROLE : grants
  ROLE ||--o{ ROLE_PERMISSION : includes

  TENANT ||--o{ DOCUMENT : owns
  DOCUMENT ||--o{ DOCUMENT_VERSION : "uploaded as"
  DOCUMENT_VERSION ||--|| STORED_FILE : "bytes in"
  DOCUMENT_VERSION ||--o{ PROCESSING_JOB : "processed by"
  PROCESSING_JOB ||--o{ PROCESSING_ATTEMPT : tries
  PROCESSING_ATTEMPT ||--o| EXTRACTION_RESULT : produces
  EXTRACTION_RESULT }o--|| SCHEMA_VERSION : "validated against"
  EXTRACTION_RESULT ||--o{ EXTRACTED_FIELD : contains
  EXTRACTED_FIELD ||--o{ FIELD_CORRECTION : "corrected by"
  DOCUMENT ||--o{ REVIEW_TASK : "reviewed in"
  REVIEW_TASK }o--|| EXTRACTION_RESULT : "reviews"
  REVIEW_TASK ||--o{ REVIEW_DECISION : records
  DOCUMENT ||--o{ LIFECYCLE_EVENT : history

  SCHEMA_DEFINITION ||--o{ SCHEMA_VERSION : versions

  PARTNER ||--o{ INBOUND_EVENT : sends
  INBOUND_EVENT }o--o| DOCUMENT : "creates/links"
  DOCUMENT ||--o{ OUTBOX_MESSAGE : emits
  OUTBOX_MESSAGE ||--|| DELIVERY_OPERATION : "materializes"
  PARTNER ||--o{ DELIVERY_OPERATION : "destination of"
  DELIVERY_OPERATION ||--o{ DELIVERY_ATTEMPT : tries

  RECONCILIATION_RUN ||--o{ RECONCILIATION_FINDING : finds
  AUDIT_EVENT }o--o| USER : "actor"

  SIM_IDEMPOTENCY_RECORD ||--o| SIM_CLAIM : "created"
```

## Key tables

**identity.** `tenants(slug unique)`, `users(tenant_id, email unique per tenant, display_name, is_active)`, `roles(name)`, `permissions(code)`, `role_permissions`, `user_roles`. Permissions are codes such as `documents:upload`, `reviews:decide`, `deliveries:replay`, `schemas:manage`. Authorization checks permissions, never role names.

**documents.**
- `documents`: `tenant_id`, `external_reference` (broker's reference, nullable), `review_state`, `delivery_state`, `current_version_id`, `current_result_id`, `possible_duplicate_of_id`, `archived_at`, `version`, `correlation_id`.
- `document_versions`: `document_id`, `version_number` (unique per document), `stored_file_id`, `processing_state`, `source` (`upload` | `webhook`), `inbound_event_id`.
- `stored_files`: `storage_backend`, `storage_key`, `sha256`, `size_bytes`, `mime_type` (detected from magic bytes), `declared_mime_type`, `original_filename` (sanitized). Index on `(tenant_id, sha256)` for the duplicate-flag policy.

**processing.**
- `processing_jobs`: generic durable job table used by all queues. `queue`, `kind`, `payload jsonb` (IDs only, no document content), `status` (`queued|leased|succeeded|failed|dead`), `attempts`, `max_attempts`, `run_after`, `lease_owner`, `lease_expires_at`, `claim_token bigint`, `last_error_category`, `correlation_id`. Partial index on `(queue, run_after) where status='queued'`.
- `processing_attempts`: `document_version_id`, `job_id`, `attempt_number`, `processing_version` (pipeline code version + provider versions), `status`, `stage_reached`, `error_category`, `error_detail_safe`, `started_at`, `finished_at`, `provider_usage jsonb` (labelled `synthetic` in local mode).
- `classification_runs`: one per successful attempt: `engine_version`, `config_hash`, `profile_versions`, `hold_rate`, and the masked six-decision `inventory`.
- `extraction_results`: one row **per classified instance** (a package can hold a claim form and an invoice): `attempt_id`, `document_version_id`, `instance_id`, `document_type`, `identity_state`, `pages`, six `grades` (levels, never a blended score), `routing`, `hold_reasons`, `completeness`, `schema_version_id`, `confidence_source` (`synthetic` | `provider_reported`), `record_findings`, `review_required`, `review_reasons`, `is_current`. Results are append-only (trigger; only `is_current` may change); "current" moves only when a newer attempt succeeds. Because there can be several current results per version, `documents.current_result_id` is replaced by `is_current` on the results of the current version.
- `extracted_fields`: `result_id`, `name`, `raw_value`, `normalized_value jsonb`, `confidence`, `page`, `bbox jsonb`, `source_text` (access-controlled; never logged), `method`, `validation_status` (`valid|invalid|missing|not_checked`), `validation_messages jsonb`, `review_required bool`, `review_reasons jsonb`. Append-only (trigger); corrections are separate rows (M07).

**schemas.** `schema_definitions(tenant_id, document_type)`, `schema_versions(definition_id, version_number, status draft|active|retired, definition jsonb, activated_by, activated_at)`. Partial unique index: at most one `active` version per definition. Active versions are immutable (DB trigger rejects updates to `definition` when status ≠ draft).

**reviews.** `review_tasks(document_id, result_id, status open|claimed|completed|cancelled, assignee_id, claimed_at, version)`, `field_corrections(task_id, field_id, original_value, corrected_value, reason, corrected_by, revalidation jsonb)`, `review_decisions(task_id, decision approve|reject|request_correction, reason_code, comment, decided_by, result_version_seen)`. A decision includes the `version` the reviewer saw; mismatches return 409.

**integrations.**
- `partners(tenant_id, slug, base_url, auth_secret_ref, inbound_hmac_secret_ref, rate_limit_per_sec, is_enabled)`. Secrets are stored as references to env/secret store keys, never values.
- `inbound_events(partner_id, partner_event_id, event_type, payload_sha256, signature_valid, timestamp_skew_s, state, rejection_reason, attempts, payload jsonb nullable` (retained only for accepted events, purged after retention), `correlation_id)`. Unique `(partner_id, partner_event_id)` where accepted.
- `outbox_messages(aggregate_type, aggregate_id, kind, payload jsonb, published_at, correlation_id)`: written in the approval transaction.
- `delivery_operations(document_id, result_id, partner_id, operation_kind, idempotency_key unique, state, attempts, max_attempts, max_age_s, first_attempt_at, next_attempt_at, lease_owner, lease_expires_at, claim_token, last_status_code, last_error_category, receipt_reference, replay_of_id)`.
  `idempotency_key = sha256(tenant_id | partner_id | operation_kind | document_id | result_id)`. Same business operation ⇒ same key, across retries and replays. A deliberate new delivery (e.g. corrected record after re-approval) has a new `result_id`, hence a new key.
- `delivery_attempts(operation_id, attempt_number, claim_token, started_at, finished_at, request_sent bool, status_code, outcome success|transient|rate_limited|permanent|auth|unknown, retry_after_s, latency_ms, error_category, response_excerpt_redacted)`.

**operations.** `reconciliation_runs(started_at, finished_at, triggered_by, stats jsonb)`, `reconciliation_findings(run_id, kind, entity_type, entity_id, evidence jsonb, resolution, fingerprint)` with unique `(tenant_id, kind, entity_id, fingerprint)` so reruns don't duplicate findings; findings keep `first_run_id`, `last_run_id`, `seen_count`, `resolution` (open, cleared, auto_resolved).

**audit.** `audit_events(tenant_id, actor_type user|system|partner, actor_id, action, entity_type, entity_id, outcome success|denied|failed, from_state, to_state, reason_code, correlation_id, metadata jsonb)`. Insert-only (app role has no UPDATE/DELETE grant in production setup; in dev a trigger blocks it).

`lifecycle_events` record every state-machine transition (`entity_type, entity_id, machine, from_state, to_state, cause, correlation_id`) and are written in the same transaction as the transition.

**usage.** `provider_usage_records(attempt_id, document_version_id, stage, provider, provider_version, usage_kind actual|estimated|synthetic, units jsonb, estimated_input_tokens, estimated_cost, currency, cost_basis, pricing_version, correlation_id)`: one row per pipeline stage per attempt, including failed attempts.

**evaluation.** `evaluation_runs(suite, dataset, dataset_version, system_version, metrics jsonb, report jsonb, disclaimer)`: offline results on labelled synthetic fixtures; not tenant data.

**partner_sim.** `sim_idempotency_records(idempotency_key pk, request_sha256, response_status, response_body jsonb, claim_id, created_at)`, `sim_claims(claim_number unique, external_document_id (not unique, so duplicates are detectable), idempotency_key unique, payload, correlation_id, received_at)`, `sim_scenarios(name, mode, config jsonb, remaining_failures, expires_at)`, `sim_request_log(idempotency_key, request_sha256, outcome, status_code, scenario_mode, claim_number, correlation_id, received_at)`: one row per claim submission the partner saw, never the body (evidence for attempt counts). Details: [docs/partner-sim.md](../partner-sim.md). Separate prefix; the main app never reads them except through the sim's HTTP status endpoint (reconciliation).
