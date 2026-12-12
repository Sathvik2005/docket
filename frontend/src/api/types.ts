// Response and request shapes for /api/v1.
//
// LIVE (reconciled with the served OpenAPI, /api/v1/openapi.json, on 2026-10-26):
//   identity (/me, /auth/dev-token, /users, /roles), audit-events, documents, results,
//   reviews, schemas, integrations (list), inbound events, deliveries, the demo proxy,
//   operations metrics and reconciliation (M11), and the M12 additions (workflow metrics,
//   usage, evaluation, alerts, document trace, delivery history and redaction).

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

// ---- identity (live, M03) ----

export interface Me {
  user_id: string;
  email: string;
  display_name: string;
  tenant_id: string;
  roles: string[];
  permissions: string[];
}

export interface DevTokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface UserOut {
  id: string;
  email: string;
  display_name: string;
  is_active: boolean;
  roles: string[];
}

export interface RoleOut {
  name: string;
  description: string;
}

// ---- lifecycle states (design 02) ----

export type ProcessingState = "received" | "queued" | "processing" | "processed" | "failed";
export type ReviewState = "not_started" | "review_required" | "auto_approvable" | "in_review" | "approved" | "rejected";
export type DeliveryState =
  | "not_ready"
  | "ready"
  | "in_flight"
  | "retry_scheduled"
  | "delivered"
  | "dead_lettered"
  | "reconciled";
/** Derived by the server from the three states above; never stored. */
export type DocumentStatus =
  | "received"
  | "queued"
  | "processing"
  | "review_required"
  | "approved"
  | "rejected"
  | "processed"
  | "ready_for_delivery"
  | "delivered"
  | "failed"
  | "archived";
export type EventState =
  | "received"
  | "rejected"
  | "authenticated"
  | "duplicate"
  | "conflict"
  | "accepted"
  | "queued"
  | "processing"
  | "processed"
  | "retry_scheduled"
  | "dead_lettered"
  | "replayed"
  | "resolved";

// ---- documents (live, M04) ----

export interface FileOut {
  sha256: string;
  size_bytes: number;
  mime_type: string;
  original_filename: string;
  page_count: number;
}

export interface AttemptOut {
  id: string;
  attempt_number: number;
  status: string;
  processing_version: string;
  stage_reached: string | null;
  error_category: string | null;
  error_code: string | null;
  error_detail_safe: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface VersionOut {
  id: string;
  version_number: number;
  processing_state: ProcessingState;
  source: string;
  created_at: string;
  file: FileOut;
  /** Included by GET /documents/{id}/versions; omitted on the document itself. */
  attempts?: AttemptOut[] | null;
}

export interface DocumentOut {
  id: string;
  /** Derived by the server from the three states (documents/states.py display_status); never stored. */
  status: DocumentStatus;
  processing_state: ProcessingState;
  review_state: ReviewState;
  delivery_state: DeliveryState;
  title: string;
  external_reference: string | null;
  possible_duplicate_of: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  correlation_id: string | null;
  current_version: VersionOut | null;
}

// --- Results (LIVE: GET /documents/{id}/results, /classification; M05) ---
export type GradeLevel = "HIGH" | "MEDIUM" | "LOW";
export type Routing = "proceed" | "proceed_with_flag" | "hold";
export type IdentityState = "EXACT" | "KNOWN_UNSUPPORTED" | "CLOSEST" | "UNKNOWN";
export type Completeness = "COMPLETE" | "INCOMPLETE" | "PARTIAL_EXCERPT" | "INDETERMINATE";
/** The six classification decisions, graded separately. Grades are never shown as a confidence. */
export const GRADE_DECISIONS = ["boundary", "identity", "instance", "sequence", "completeness", "missing_page"] as const;

export interface FieldOut {
  id: string;
  name: string;
  raw_value: string | null;
  normalized_value: unknown;
  confidence: number | null;
  confidence_source: string | null;
  page: number | null;
  bbox: number[] | null;
  /** Null unless the caller has documents:download. */
  source_text: string | null;
  method: string;
  validation_status: string;
  validation_messages: { code?: string; message?: string; [k: string]: unknown }[];
  review_required: boolean;
  review_reasons: string[];
}

export interface ResultOut {
  id: string;
  document_version_id: string;
  attempt_id: string;
  processing_version: string;
  instance_id: string;
  document_type: string;
  identity_state: IdentityState;
  pages: number[];
  grades: Partial<Record<(typeof GRADE_DECISIONS)[number], GradeLevel>>;
  routing: Routing;
  hold_reasons: string[];
  completeness: Completeness;
  schema_version_id: string | null;
  schema_version_number: number | null;
  extractor_version: string | null;
  confidence_source: string | null;
  record_findings: { code?: string; message?: string; [k: string]: unknown }[];
  review_required: boolean;
  review_reasons: string[];
  is_current: boolean;
  created_at: string;
  fields: FieldOut[];
}

export interface ClassificationAnomaly {
  code: string;
  message: string;
  severity: string;
  pages: number[];
}

export interface ClassificationOut {
  attempt_id: string;
  engine_version: string;
  config_hash: string;
  hold_rate: number;
  hold_rate_alarm: boolean;
  /** The full six-decision inventory; evidence is masked by the server. Only parts are typed. */
  inventory: { anomalies?: ClassificationAnomaly[]; holds?: unknown[]; [k: string]: unknown };
}

export interface TimelineEntry {
  at: string;
  kind: "lifecycle" | "audit" | string;
  entity_type: string | null;
  entity_id: string | null;
  machine?: string | null;
  action?: string | null;
  from_state: string | null;
  to_state: string | null;
  cause: string | null;
  actor_type: string;
  actor_id: string | null;
  correlation_id: string | null;
  outcome?: string | null;
  details?: Record<string, unknown> | null;
}

// ---- reviews (LIVE, M07) ----

export type ReviewTaskStatus = "open" | "claimed" | "completed" | "cancelled";
/** "active" is open or claimed; it is the server's default. */
export type ReviewStatusFilter = "active" | ReviewTaskStatus;
export type ValidationStatus = "valid" | "invalid" | "missing" | "not_checked";
export type ReviewDecisionKind = "approve" | "reject" | "request_correction";

export interface ReviewTaskSummary {
  id: string;
  document_id: string;
  document_title: string;
  external_reference: string | null;
  status: ReviewTaskStatus;
  /** The decision, or "superseded" / "archived" when cancelled. */
  outcome: string | null;
  reasons: string[];
  assignee_id: string | null;
  version: number;
  created_at: string;
  claimed_at: string | null;
  completed_at: string | null;
}

export interface ReviewBlocker {
  key: string;
  code: "no_instances" | "classification_hold" | "no_schema" | "missing_required" | "validation_failed" | "unconfirmed_field" | "cross_field_contradiction" | "business_rule" | string;
  message: string;
  instance_id: string | null;
  field_id: string | null;
  overridable: boolean;
  override_permission: string | null;
  /** Set on a 422 not_eligible when an override was sent without the permission. */
  override_denied?: boolean;
}

export interface ValidationFinding {
  layer: string;
  code: string;
  message: string;
  fields: string[];
  rule_id: string | null;
}

export interface ReviewField {
  field_id: string;
  name: string;
  extracted_value: string | null;
  current_value: string | null;
  corrected: boolean;
  /** True after any reviewer action on the field: a correction or a confirmation. */
  confirmed: boolean;
  normalized_value: unknown;
  status: ValidationStatus;
  findings: ValidationFinding[];
  confidence: number | null;
  page: number | null;
  bbox: number[] | null;
  /** Null without documents:download. */
  source_text: string | null;
  method: string;
  review_reasons: string[];
}

export interface ReviewResult {
  result_id: string;
  instance_id: string;
  document_type: string;
  pages: number[];
  grades: Partial<Record<(typeof GRADE_DECISIONS)[number], GradeLevel>>;
  routing: Routing;
  hold_reasons: string[];
  completeness: Completeness;
  schema_version_id: string | null;
  confidence_source: string | null;
  record_findings: ValidationFinding[];
  fields: ReviewField[];
}

export interface FieldCorrectionOut {
  id: string;
  field_id: string;
  kind: "correction" | "confirmation";
  original_value: string | null;
  corrected_value: string | null;
  reason: string | null;
  corrected_by: string;
  revalidation: unknown;
  created_at: string;
}

export interface ReviewDecisionOut {
  id: string;
  decision: ReviewDecisionKind;
  reason_code: string | null;
  comment: string | null;
  overrides: { key: string; code: string; reason: string }[];
  decided_by: string;
  task_version_seen: number;
  created_at: string;
}

export interface ReviewTaskDetail {
  task: ReviewTaskSummary;
  eligible: boolean;
  blockers: ReviewBlocker[];
  results: ReviewResult[];
  history: { corrections: FieldCorrectionOut[]; decisions: ReviewDecisionOut[] };
}

export interface ReviewOverride {
  key: string;
  reason: string;
}

// ---- schemas (live, M06) ----

export type SchemaFieldType = "string" | "reference" | "name" | "date" | "money" | "currency" | "integer" | "enum";

/** One field of a schema spec (backend schemas/spec.py FieldSpec). */
export interface SchemaFieldSpec {
  name: string;
  label: string;
  type: SchemaFieldType;
  required?: boolean;
  critical?: boolean;
  pattern?: string | null;
  allowed_values?: string[] | null;
  min_value?: string | number | null;
  max_value?: string | number | null;
  min_length?: number | null;
  max_length?: number | null;
  review_threshold?: number | null;
  labels?: string[];
}

export interface SchemaRule {
  id: string;
  kind: "compare" | "required_if" | "max_amount" | "date_window";
  message: string;
  [key: string]: unknown;
}

/** The full definition a draft is created from (backend SchemaSpec); validated server side. */
export interface SchemaSpec {
  document_type: string;
  description?: string;
  fields: SchemaFieldSpec[];
  cross_field_rules?: SchemaRule[];
  business_rules?: SchemaRule[];
  review_policy?: { default_threshold?: number; require_human_approval?: boolean; reason_required_fields?: string[] };
}

export interface SchemaSummary {
  id: string;
  document_type: string;
  active_version: number | null;
  versions: number[];
}

export interface SchemaVersionOut {
  id: string;
  document_type: string;
  version_number: number;
  status: "draft" | "active" | "retired" | string;
  config_hash: string;
  definition: SchemaSpec;
  activated_at: string | null;
  retired_at: string | null;
  created_at: string;
}

export interface DryRunFinding {
  layer: string;
  code: string;
  message: string;
  fields: string[];
  rule_id: string | null;
}

export interface DryRunResult {
  is_valid: boolean;
  fields: Record<string, { status: "valid" | "invalid" | "missing" | "not_provided"; normalized_value: unknown; findings: DryRunFinding[] }>;
  record_findings: DryRunFinding[];
}

// ---- integrations (LIVE, M08: list only; partner editing is not built yet) ----

export interface Partner {
  id: string;
  slug: string;
  name: string;
  base_url: string | null;
  /** Names of secrets in the secret store; values are never returned. */
  auth_secret_ref: string | null;
  inbound_hmac_secret_ref: string | null;
  rate_limit_per_sec: number | null;
  is_enabled: boolean;
  version: number;
  /** Path partners post webhooks to, e.g. /api/v1/webhooks/{slug}. */
  webhook_url: string;
}

// ---- inbound events (LIVE, M08) ----

export interface InboundEvent {
  id: string;
  partner_id: string;
  partner_slug: string;
  /** Null when the delivery was rejected before its envelope could be read. */
  partner_event_id: string | null;
  event_type: string | null;
  state: EventState;
  auth_outcome: string;
  signature_valid: boolean;
  timestamp_skew_s: number | null;
  payload_sha256: string | null;
  payload_size_bytes: number | null;
  payload_retained: boolean;
  rejection_reason: string | null;
  http_status: number;
  duplicate_of_id: string | null;
  delivery_count: number;
  last_delivery_at: string | null;
  business_reference: string | null;
  document_id: string | null;
  document_version_id: string | null;
  normalized_outcome: string | null;
  attempts: number;
  last_error_category: string | null;
  last_error_code: string | null;
  replay_count: number;
  replay_eligible: boolean;
  correlation_id: string | null;
  received_at: string;
  processed_at: string | null;
  version: number;
}

export interface InboundEventDetail extends InboundEvent {
  delivery_metadata: Record<string, unknown>;
  /** True when the viewer holds events:read_payload; payload is then set while retained. */
  payload_visible: boolean;
  payload: Record<string, unknown> | null;
  payload_purged_at: string | null;
  job: {
    id: string;
    status: string;
    attempts: number;
    max_attempts: number;
    run_after: string;
    last_error_category: string | null;
    last_error_code: string | null;
  } | null;
  history: { from_state: string | null; to_state: string; cause: string; actor_type: string; actor_id: string | null; correlation_id: string | null; created_at: string }[];
  repeat_deliveries: { id: string; state: EventState; http_status: number; received_at: string }[];
}

// ---- deliveries (LIVE, M09) ----

/** State of one delivery operation (not the document-level delivery_state). */
export type DeliveryOpState = "ready" | "in_flight" | "retry_scheduled" | "delivered" | "dead_lettered" | "cancelled" | "reconciled";
export type AttemptOutcome = "success" | "transient" | "rate_limited" | "permanent" | "unknown" | "running" | "abandoned" | "stale" | string;

export interface DeliveryOperation {
  id: string;
  document_id: string;
  result_id: string;
  decision_id: string;
  partner_slug: string;
  operation_kind: string;
  /** Sent on every attempt and replay of this operation, so the partner can deduplicate. */
  idempotency_key: string;
  state: DeliveryOpState;
  attempts: number;
  max_attempts: number;
  max_age_s: number;
  first_attempt_at: string | null;
  /** Null unless the operation is waiting (ready or retry_scheduled). */
  next_attempt_at: string | null;
  last_status_code: number | null;
  last_outcome: AttemptOutcome | null;
  last_error_category: string | null;
  last_error_code: string | null;
  receipt_reference: string | null;
  replay_count: number;
  delivered_at: string | null;
  dead_lettered_at: string | null;
  correlation_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface DeliveryAttempt {
  attempt_number: number;
  started_at: string;
  finished_at: string | null;
  request_sent: boolean;
  status_code: number | null;
  outcome: AttemptOutcome;
  retry_after_s: number | null;
  latency_ms: number | null;
  error_category: string | null;
  error_code: string | null;
  /** Redacted by the server. */
  response_excerpt: string | null;
  worker_id: string | null;
}

export interface DeliveryDetail {
  operation: DeliveryOperation;
  /** The exact record sent to the partner: approved values only. */
  payload: Record<string, unknown> | null;
  receipt: Record<string, unknown> | null;
  /** Payload keys masked for display (M12); the partner still receives the real values. */
  redacted_fields: string[];
  replay: { eligible: boolean; reason: string | null };
  attempts: DeliveryAttempt[];
  /** Transitions and operator actions, readable without audit:read (M12). */
  history: DeliveryHistoryEntry[];
}

export type DeliveryHistoryEntry =
  | { at: string; kind: "transition"; from_state: string | null; to_state: string; cause: string | null; actor_type: string; actor_id: string | null; correlation_id: string | null }
  | { at: string; kind: "operator_action"; action: string; outcome: string; actor_type: string; actor_id: string | null; reason_code: string | null; correlation_id: string | null };

/** Live (M03). Actors are referenced by id only; resolve names via /users when permitted. */
export interface AuditEvent {
  id: string;
  created_at: string;
  actor_type: "user" | "system" | "partner" | string;
  actor_id: string | null;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  outcome: "success" | "denied" | "failed" | string;
  from_state: string | null;
  to_state: string | null;
  reason_code: string | null;
  correlation_id: string | null;
  details: Record<string, unknown>;
}

// ---- operations (live, M11) ----
// Shapes follow api/operations.py and operations/metrics.py. Every number carries its definition.

/** A single number with its unit and how it is calculated (Prompt 11). */
export interface MetricValue {
  value: number | null;
  unit: string | null;
  definition: string;
}

export interface LatencyStat {
  p50: number | null;
  p95: number | null;
  samples: number;
  definition: string;
}

export interface PartnerHealth {
  partner: string;
  attempts: number;
  success: number;
  http_429: number;
  http_5xx: number;
  no_response: number;
  /** Fraction 0..1 of attempts that got a non-5xx response; null with no attempts. */
  availability: number | null;
}

export interface OperationsMetrics {
  window: "1h" | "24h" | "7d";
  since: string;
  until: string;
  deliveries: {
    pending: MetricValue;
    retry_scheduled: MetricValue;
    dead_lettered: MetricValue;
    delivered: MetricValue;
    delivered_in_window: MetricValue;
    dead_lettered_in_window: MetricValue;
    by_state: Record<string, number>;
  };
  webhooks: { failed: MetricValue; rejected: number; dead_lettered: number; received: number; by_state: Record<string, number> };
  queues: {
    definition: string;
    due: { queue: string; due: number; oldest_due_age_s: number | null }[];
    leased: Record<string, number>;
    scheduled_later: number;
  };
  error_categories: { definition: string; delivery: Record<string, number>; processing: Record<string, number>; inbound: Record<string, number> };
  latency_ms: { delivery_attempt: LatencyStat; approval_to_delivery: LatencyStat; end_to_end: LatencyStat };
  retry_distribution: { definition: string; histogram: Record<string, number> };
  partners: { definition: string; items: PartnerHealth[] };
  workflow: WorkflowMetrics;
  usage: { definition: string; by_kind: Record<UsageKind, UsageRow[]> };
  evaluation: { definition: string; classification: EvaluationRun | null; fields: EvaluationRun | null };
  alerts: Alert[];
}

/** A rate with the counts it was computed from (M12). value is a 0..1 ratio, null with no denominator. */
export interface RateMetric {
  value: number | null;
  numerator: number;
  denominator: number;
  unit: string;
  definition: string;
}

export interface Percentiles {
  p50: number | null;
  p95: number | null;
  samples: number;
  unit: string;
  definition: string;
}

export interface WorkflowMetrics {
  upload_acceptance_rate: RateMetric;
  processing_completion_rate: RateMetric;
  validation_failure_rate: RateMetric;
  human_review_rate: RateMetric;
  delivery_success_rate: RateMetric;
  retry_recovery_rate: RateMetric;
  dead_letter_rate: RateMetric;
  review_turnaround_s: Percentiles;
  queue_wait_ms: Percentiles;
  partner_response_latency_ms: Percentiles;
  provider_failures: { by_error_code: Record<string, number>; timeouts: number; definition: string };
  open_review_tasks: MetricValue;
}

/** actual: provider-reported; estimated: our estimate for a hosted provider; synthetic: local, no bill. Never summed together. */
export type UsageKind = "actual" | "estimated" | "synthetic";

export interface UsageRow {
  provider: string;
  records: number;
  estimated_input_tokens: number;
  /** Decimal string from the versioned pricing file, never a provider invoice. */
  estimated_cost: string | null;
  currency: string;
  pricing_version: string | null;
}

export interface EvaluationRun {
  run_id: string;
  created_at: string;
  dataset: string;
  dataset_version: string;
  system_version: string;
  metrics: Record<string, unknown>;
  disclaimer: string;
}

export interface Alert {
  name: string;
  value: number | null;
  threshold: number;
  firing: boolean;
  definition: string;
}

export const FINDING_KINDS = [
  "missing_outbox", "outbox_not_published", "no_destination", "missing_delivery_operation", "stuck_delivery",
  "expired_delivery_lease", "expired_job_lease", "stale_job", "local_success_without_receipt",
  "receiver_accepted_missing_local", "duplicate_business_operation", "resubmission_blocked",
] as const;
export type FindingResolution = "open" | "cleared" | "auto_resolved";

// ---- document trace (live, M12) ----

export interface TraceStep {
  stage: string;
  entity_type: string;
  entity_id: string;
  at: string;
  state: string | null;
  correlation_id: string | null;
  /** Foreign keys and identifiers linking this step to earlier ones; never field values. */
  links: Record<string, unknown>;
}

export interface DocumentTrace {
  document_id: string;
  steps: TraceStep[];
  correlation_ids: string[];
  gaps: string[];
}

export interface ReconciliationFinding {
  id: string;
  kind: string;
  severity: string;
  entity_type: string;
  entity_id: string;
  document_id: string | null;
  evidence: Record<string, unknown>;
  recommended_action: string;
  resolution: FindingResolution;
  seen_count: number;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  first_run_id: string;
  last_run_id: string;
}

export type ReconciliationStatus = "queued" | "running" | "completed" | "failed";

export interface ReconciliationRun {
  id: string;
  /** "user:<id>" or another actor type and id. */
  triggered_by: string;
  status: ReconciliationStatus;
  started_at: string;
  finished_at: string | null;
  stats: Record<string, unknown>;
  correlation_id: string | null;
}

export interface ReconciliationRunDetail {
  run: ReconciliationRun;
  findings: ReconciliationFinding[];
}

// ---- simulated partner demo controls ----
// Shapes match the Track B router (partner_sim/schemas.py ScenarioRequest / StatusView).
// The browser cannot call /sim/partner directly: it requires the partner's API token, a
// secret the console must not hold. It uses the LIVE /api/v1/demo proxy (M09, demo:manage).

export const SIM_MODES = [
  "success",
  "rate_limited",
  "server_error",
  "slow",
  "connection_reset",
  "invalid_response",
  "auth_failure",
  "outage",
  "commit_then_timeout",
] as const;
export type SimMode = (typeof SIM_MODES)[number];

export interface SimScenarioRequest {
  mode: SimMode;
  fail_count?: number | null;
  duration_s?: number | null;
  retry_after_s?: number;
  status_code?: 500 | 502 | 503 | 504;
  delay_ms?: number;
}

export interface SimScenarioView {
  mode: SimMode;
  config: Record<string, unknown>;
  remaining_failures: number | null;
  expires_at: string | null;
  active: boolean;
}

export interface SimStatus {
  fault_injection_enabled: boolean;
  scenario: SimScenarioView | null;
  claims_total: number;
  duplicate_external_document_ids: string[];
  receipts: { claim_number: string; external_document_id: string; idempotency_key: string; received_at: string; correlation_id: string | null }[];
  requests_total: number;
  requests_by_outcome: Record<string, number>;
}
