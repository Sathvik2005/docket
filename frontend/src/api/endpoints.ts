// Typed functions for every /api/v1 operation the console uses.
// Groups marked "live" match the served OpenAPI. The rest are wired to their design-04
// contract paths and fall through to the dev mock layer (src/mocks) until the backend
// milestone noted beside each group lands.

import { apiRequest, type Query } from "./client";
import type {
  AuditEvent,
  DeliveryDetail,
  DeliveryOperation,
  DevTokenResponse,
  DocumentOut,
  DryRunResult,
  InboundEvent,
  InboundEventDetail,
  Me,
  DocumentTrace,
  OperationsMetrics,
  Page,
  Partner,
  ReconciliationFinding,
  ReconciliationRun,
  ReconciliationRunDetail,
  ReviewDecisionKind,
  ReviewOverride,
  ReviewTaskDetail,
  ReviewTaskSummary,
  RoleOut,
  SchemaSpec,
  SchemaSummary,
  SchemaVersionOut,
  SimScenarioRequest,
  SimScenarioView,
  SimStatus,
  TimelineEntry,
  ResultOut,
  ClassificationOut,
  UserOut,
  VersionOut,
} from "./types";

const enc = encodeURIComponent;

// ---- identity (live, M02/M03) ----
export const getMe = () => apiRequest<Me>("GET", "/me");
export const devToken = (tenant: string, email: string) =>
  apiRequest<DevTokenResponse>("POST", "/auth/dev-token", { body: { tenant, email } });
export const listUsers = () => apiRequest<UserOut[]>("GET", "/users");
export const listRoles = () => apiRequest<RoleOut[]>("GET", "/roles");
export const setUserRoles = (userId: string, roles: string[], reason: string) =>
  apiRequest<UserOut>("PUT", `/users/${enc(userId)}/roles`, { body: { roles, reason } });

// ---- documents (live, M04) ----
export const listDocuments = (q: Query) => apiRequest<Page<DocumentOut>>("GET", "/documents", { query: q });
export const getDocument = (id: string) => apiRequest<DocumentOut>("GET", `/documents/${enc(id)}`);
export const listVersions = (id: string) => apiRequest<VersionOut[]>("GET", `/documents/${enc(id)}/versions`);
export const getTimeline = (id: string) => apiRequest<TimelineEntry[]>("GET", `/documents/${enc(id)}/timeline`);
export const getResults = (id: string) => apiRequest<ResultOut[]>("GET", `/documents/${enc(id)}/results`);
export const getClassification = (id: string) => apiRequest<ClassificationOut>("GET", `/documents/${enc(id)}/classification`);
/** 202 = durably recorded and queued; 200 = the same Idempotency-Key was already accepted. */
export const uploadDocument = (file: File, externalReference: string, idempotencyKey: string) => {
  const form = new FormData();
  form.set("file", file);
  if (externalReference) form.set("external_reference", externalReference);
  return apiRequest<DocumentOut>("POST", "/documents", { body: form, idempotencyKey });
};
export const uploadVersion = (id: string, file: File) => {
  const form = new FormData();
  form.set("file", file);
  return apiRequest<DocumentOut>("POST", `/documents/${enc(id)}/versions`, { body: form });
};
export const reprocessDocument = (id: string, reason: string, versionId?: string) =>
  apiRequest<DocumentOut>("POST", `/documents/${enc(id)}/process`, { body: { reason, version_id: versionId ?? null } });
export const archiveDocument = (id: string, reason: string) =>
  apiRequest<DocumentOut>("POST", `/documents/${enc(id)}/archive`, { body: { reason } });
export const versionContentPath = (docId: string, versionId: string) =>
  `/documents/${enc(docId)}/versions/${enc(versionId)}/content`;

// ---- reviews (live, M07). Every mutation returns the refreshed task detail. ----
export const listReviews = (q: Query) => apiRequest<Page<ReviewTaskSummary>>("GET", "/reviews", { query: q });
export const getReview = (id: string) => apiRequest<ReviewTaskDetail>("GET", `/reviews/${enc(id)}`);
export const claimReview = (id: string, expectedVersion: number) =>
  apiRequest<ReviewTaskDetail>("POST", `/reviews/${enc(id)}/claim`, { body: { expected_version: expectedVersion } });
export const releaseReview = (id: string, expectedVersion: number) =>
  apiRequest<ReviewTaskDetail>("POST", `/reviews/${enc(id)}/release`, { body: { expected_version: expectedVersion } });
/** Sending the extracted value unchanged records a confirmation; anything else is a correction. */
export const correctField = (id: string, fieldId: string, value: string | null, reason: string, expectedVersion: number) =>
  apiRequest<ReviewTaskDetail>("PATCH", `/reviews/${enc(id)}/fields/${enc(fieldId)}`, {
    body: { value, reason: reason || null, expected_version: expectedVersion },
  });
export const decideReview = (
  id: string,
  decision: ReviewDecisionKind,
  reasonCode: string | null,
  comment: string,
  overrides: ReviewOverride[],
  expectedVersion: number,
) =>
  apiRequest<ReviewTaskDetail & { decision: { id: string; approved_record: unknown } }>("POST", `/reviews/${enc(id)}/decision`, {
    body: { decision, reason_code: reasonCode, comment: comment || null, overrides, expected_version: expectedVersion },
  });

// ---- schemas (live, M06) ----
export const listSchemas = () => apiRequest<SchemaSummary[]>("GET", "/schemas");
export const getSchemaVersion = (id: string, n: number) =>
  apiRequest<SchemaVersionOut>("GET", `/schemas/${enc(id)}/versions/${n}`);
/** Creates the next draft version (and the definition for a new document_type). */
export const createSchemaDraft = (definition: SchemaSpec) =>
  apiRequest<SchemaVersionOut>("POST", "/schemas", { body: { definition } });
export const updateSchemaDraft = (id: string, n: number, definition: SchemaSpec) =>
  apiRequest<SchemaVersionOut>("PUT", `/schemas/${enc(id)}/versions/${n}`, { body: { definition } });
export const activateSchemaVersion = (id: string, n: number) =>
  apiRequest<SchemaVersionOut>("POST", `/schemas/${enc(id)}/versions/${n}/activate`);
export const dryRunSchema = (definition: SchemaSpec, values: Record<string, string | null>, receivedOn?: string) =>
  apiRequest<DryRunResult>("POST", "/schemas/dry-run", { body: { definition, values, received_on: receivedOn || null } });

// ---- integrations (M08/M09) ----
export const listPartners = () => apiRequest<Partner[]>("GET", "/integrations");

// ---- inbound events (M08) ----
export const listEvents = (q: Query) => apiRequest<Page<InboundEvent>>("GET", "/events", { query: q });
export const getEvent = (id: string) => apiRequest<InboundEventDetail>("GET", `/events/${enc(id)}`);
// The event's version guards both actions, so a double click or a stale page gets 409, not a second replay.
export const replayEvent = (id: string, reason: string, expectedVersion: number) =>
  apiRequest<InboundEventDetail>("POST", `/events/${enc(id)}/replay`, { body: { reason, expected_version: expectedVersion } });
export const resolveEvent = (id: string, reason: string, expectedVersion: number) =>
  apiRequest<InboundEventDetail>("POST", `/events/${enc(id)}/resolve`, { body: { reason, expected_version: expectedVersion } });

// ---- deliveries (live, M09) ----
export const listDeliveries = (q: Query) => apiRequest<Page<DeliveryOperation>>("GET", "/deliveries", { query: q });
export const getDelivery = (id: string) => apiRequest<DeliveryDetail>("GET", `/deliveries/${enc(id)}`);
/** The Idempotency-Key makes a retried click return the first replay instead of a second one. */
export const replayDelivery = (id: string, reason: string, idempotencyKey: string) =>
  apiRequest<{ operation: DeliveryOperation; replayed: boolean }>("POST", `/deliveries/${enc(id)}/replay`, { body: { reason }, idempotencyKey });

export const getDocumentTrace = (id: string) => apiRequest<DocumentTrace>("GET", `/documents/${enc(id)}/trace`);

// ---- operations (live, M11) ----
export const getMetrics = (window: string) =>
  apiRequest<OperationsMetrics>("GET", "/operations/metrics", { query: { window } });
export const listReconciliationRuns = (limit = 5) =>
  apiRequest<Page<ReconciliationRun>>("GET", "/operations/reconciliation/runs", { query: { limit } });
export const getReconciliationRun = (id: string) =>
  apiRequest<ReconciliationRunDetail>("GET", `/operations/reconciliation/runs/${enc(id)}`);
export const listFindings = (q: Query) =>
  apiRequest<{ items: ReconciliationFinding[] }>("GET", "/operations/reconciliation/findings", { query: q });
/** Queues a run. The server allows one queued or running run per tenant (409 reconciliation_running). */
export const startReconciliation = () =>
  apiRequest<{ run: ReconciliationRun }>("POST", "/operations/reconciliation");

// ---- audit (live, M03) ----
export const listAuditEvents = (q: Query) => apiRequest<Page<AuditEvent>>("GET", "/audit-events", { query: q });

// ---- demo scenario controls (proxy to the simulated partner; NOT BUILT, mocked) ----
// Expected: GET/PUT /api/v1/demo/partner-scenario and GET /api/v1/demo/partner-status,
// guarded by demo:manage, forwarding to /sim/partner with the server-held partner token.
export const getSimStatus = () => apiRequest<SimStatus>("GET", "/demo/partner-status");
export const setSimScenario = (s: SimScenarioRequest) =>
  apiRequest<SimScenarioView | null>("PUT", "/demo/partner-scenario", { body: s });
