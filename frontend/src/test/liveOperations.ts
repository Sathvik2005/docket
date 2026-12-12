// Test stand-in for the LIVE operations API (M11). It follows the server's rules: metrics
// carry definitions and reject unknown windows, a reconciliation run is queued and finished
// by the worker (here: after the run has been read twice), only one run may be queued or
// running (409 reconciliation_running with run_id), and findings filter by resolution, kind
// and document. Responses carry no mock header, like the real API.

import { http, HttpResponse } from "msw";
import type { OperationsMetrics, ReconciliationFinding, ReconciliationRun } from "../api/types";
import { problem, TEST_TOKEN, testMe } from "./liveApi";

const AT = "2026-10-25T12:00:00.000Z";
const metric = (value: number, unit: string, definition: string) => ({ value, unit, definition });
const rate = (numerator: number, denominator: number, definition: string) => ({ value: denominator ? Math.round((numerator / denominator) * 10000) / 10000 : null, numerator, denominator, unit: "ratio", definition });

export function makeMetrics(window: OperationsMetrics["window"]): OperationsMetrics {
  return {
    window,
    since: "2026-10-24T12:00:00.000Z",
    until: AT,
    deliveries: {
      pending: metric(1, "operations", "Current operations in ready or in_flight (not windowed)."),
      retry_scheduled: metric(1, "operations", "Current operations waiting for a retry (not windowed)."),
      dead_lettered: metric(2, "operations", "Current operations in the dead-letter queue (not windowed)."),
      delivered: metric(5, "operations", "Current operations delivered or reconciled (not windowed)."),
      delivered_in_window: metric(window === "1h" ? 1 : 4, "operations", "Operations whose delivered_at is in the window."),
      dead_lettered_in_window: metric(1, "operations", "Operations whose dead_lettered_at is in the window."),
      by_state: { delivered: 4, reconciled: 1, dead_lettered: 2, retry_scheduled: 1, ready: 1 },
    },
    webhooks: {
      failed: metric(3, "events", "Inbound events received in the window that were rejected or are dead-lettered."),
      rejected: 2, dead_lettered: 1, received: 9, by_state: { processed: 5, rejected: 2, dead_lettered: 1, duplicate: 1 },
    },
    queues: {
      definition: "Jobs due now (queued with run_after <= now) per queue and the age of the oldest due job. Not windowed.",
      due: [{ queue: "processing", due: 2, oldest_due_age_s: 4.5 }, { queue: "delivery_operations", due: 1, oldest_due_age_s: 61.2 }],
      leased: { processing: 1 },
      scheduled_later: 3,
    },
    error_categories: {
      definition: "Delivery attempts started in the window by error category; processing jobs and inbound events updated or received in the window by last error category.",
      delivery: { transient: 6, unknown: 1 }, processing: {}, inbound: { permanent: 1 },
    },
    latency_ms: {
      delivery_attempt: { p50: 87, p95: 90.6, samples: 5, definition: "HTTP round trip of successful delivery attempts started in the window." },
      approval_to_delivery: { p50: 12256.5, p95: 39921.2, samples: 4, definition: "Operation created (approval) to delivered_at, for operations delivered in the window." },
      end_to_end: { p50: null, p95: null, samples: 0, definition: "Document upload (created_at) to delivered_at, for operations delivered in the window. Includes human review time." },
    },
    retry_distribution: { definition: "Attempts used by operations that reached delivered or dead_lettered in the window: {attempts: operations}.", histogram: { "1": 3, "2": 1, "3": 1 } },
    partners: {
      definition: "Finished delivery attempts started in the window. availability = attempts that got a non-5xx HTTP response / attempts (429 counts as available).",
      items: [{ partner: "northwind-claims-system", attempts: 10, success: 3, http_429: 0, http_5xx: 6, no_response: 1, availability: 0.3 }],
    },
    workflow: {
      upload_acceptance_rate: rate(11, 12, "Uploads accepted / uploads accepted or rejected by validation, in the window."),
      processing_completion_rate: rate(11, 11, "Processing attempts that finished in the window and succeeded / all that finished."),
      validation_failure_rate: rate(2, 11, "Extraction results created in the window with at least one field invalid or missing / results that had a schema."),
      human_review_rate: rate(11, 11, "Extraction results created in the window that require human review / all results."),
      delivery_success_rate: rate(6, 6, "Operations delivered in the window / operations delivered or dead-lettered in it."),
      retry_recovery_rate: rate(1, 1, "Of operations that needed more than one attempt and ended in the window, the share delivered."),
      dead_letter_rate: rate(0, 6, "Operations dead-lettered in the window / operations delivered or dead-lettered in it."),
      review_turnaround_s: { p50: 1, p95: 54.1, samples: 9, unit: "s", definition: "Review task created to decision, for decisions made in the window." },
      queue_wait_ms: { p50: 888.6, p95: 1859.1, samples: 11, unit: "ms", definition: "Processing job created to its first attempt starting." },
      partner_response_latency_ms: { p50: 82.5, p95: 121.3, samples: 12, unit: "ms", definition: "All delivery attempts started in the window that got an HTTP response." },
      provider_failures: { by_error_code: { ocr_timeout: 2 }, timeouts: 2, definition: "Failed processing attempts that finished in the window, by error code." },
      open_review_tasks: { value: 1, unit: "tasks", definition: "Review tasks open or claimed now (not windowed)." },
    },
    usage: {
      definition: "Provider usage recorded per pipeline stage, kept apart by kind. Kinds are never summed together.",
      by_kind: {
        actual: [],
        estimated: [{ provider: "hosted_ocr", records: 2, estimated_input_tokens: 900, estimated_cost: "0.004200", currency: "USD", pricing_version: "local-2026-10-26" }],
        synthetic: [{ provider: "pdf_text_layer", records: 3, estimated_input_tokens: 495, estimated_cost: "0.000000", currency: "USD", pricing_version: "local-2026-10-26" }],
      },
    },
    evaluation: {
      definition: "Latest offline evaluation on labelled synthetic fixtures. Not production accuracy and not windowed.",
      classification: {
        run_id: "eval-1", created_at: AT, dataset: "scenarios", dataset_version: "classification-scenarios-v1", system_version: "classification-engine-1.0.0",
        metrics: { size: { pages: 69, scenarios: 28 }, "1_page_identity_accuracy": { num: 59, den: 59, value: 1 }, "4_false_split_count": 0 },
        disclaimer: "Synthetic fixture results written by the same team as the rules; they describe these fixtures only.",
      },
      fields: null,
    },
    alerts: [
      { name: "partner_availability", value: 0.3, threshold: 0.95, firing: true, definition: "Lowest partner availability in the window below the minimum." },
      { name: "dead_letters", value: 2, threshold: 5, firing: false, definition: "Current dead-lettered deliveries above the maximum." },
    ],
  };
}

function finding(n: number, kind: string, severity: string, resolution: ReconciliationFinding["resolution"], extra: Partial<ReconciliationFinding> = {}): ReconciliationFinding {
  return {
    id: `fnd-${n}`, kind, severity, entity_type: "delivery_operation", entity_id: `del-${n}`, document_id: `doc-${n}`,
    evidence: { local_state: "dead_lettered", partner_claim_number: `SIM-${n}` }, recommended_action: "Replay the operation; the partner returns its stored claim number.",
    resolution, seen_count: 2, first_seen_at: AT, last_seen_at: AT, resolved_at: resolution === "open" ? null : AT,
    first_run_id: "run-1", last_run_id: "run-1", ...extra,
  };
}

const initial = () => ({
  runs: [
    { id: "run-1", triggered_by: "user:u-integrations", status: "completed", started_at: AT, finished_at: AT, correlation_id: "corr-run-1",
      stats: { findings: 1, new_findings: 1, cleared_findings: 0, reconciled_operations: 1, receipt_lookups: 4, receipts: "checked" } },
  ] as ReconciliationRun[],
  findings: [
    finding(2, "receiver_accepted_missing_local", "warning", "open"),
    finding(3, "stuck_delivery", "warning", "cleared"),
  ],
  reads: 0,
});
let st = initial();
export function resetLiveOperations() {
  st = initial();
}

const authed = (r: Request) => r.headers.get("authorization") === `Bearer ${TEST_TOKEN}`;
const unauth = () => problem(401, "unauthenticated", "Authentication required");
const can = (p: string) => testMe.current.permissions.includes(p);
const forbidden = () => problem(403, "forbidden", "You do not have permission to perform this action");
const API = "*/api/v1";

/** The worker finishes a queued run after it has been read twice; the open finding is seen again. */
function advance() {
  const run = st.runs[0];
  if (run.status !== "queued" && run.status !== "running") return;
  st.reads += 1;
  if (st.reads === 1) run.status = "running";
  if (st.reads >= 2) {
    Object.assign(run, { status: "completed", finished_at: AT, stats: { findings: 1, new_findings: 0, cleared_findings: 0, reconciled_operations: 0, receipt_lookups: 4, receipts: "checked" } });
    st.findings = st.findings.map((f) => (f.resolution === "open" ? { ...f, seen_count: f.seen_count + 1, last_run_id: run.id } : f));
  }
}

export const operationsHandlers = [
  http.get(`${API}/operations/metrics`, ({ request }) => {
    if (!authed(request)) return unauth();
    if (!can("operations:read")) return forbidden();
    const window = new URL(request.url).searchParams.get("window") ?? "24h";
    if (!["1h", "24h", "7d"].includes(window)) return problem(422, "validation_failed", "Request validation failed");
    return HttpResponse.json(makeMetrics(window as OperationsMetrics["window"]));
  }),
  http.get(`${API}/operations/reconciliation/runs`, ({ request }) => {
    if (!authed(request)) return unauth();
    if (!can("operations:read")) return forbidden();
    advance();
    return HttpResponse.json({ items: st.runs.map((r) => ({ ...r })), next_cursor: null });
  }),
  http.get(`${API}/operations/reconciliation/runs/:id`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const run = st.runs.find((r) => r.id === params.id);
    if (!run) return problem(404, "not_found", "Not found");
    return HttpResponse.json({ run, findings: st.findings.filter((f) => f.last_run_id === run.id) });
  }),
  http.get(`${API}/operations/reconciliation/findings`, ({ request }) => {
    if (!authed(request)) return unauth();
    if (!can("operations:read")) return forbidden();
    const q = new URL(request.url).searchParams;
    const resolution = q.get("resolution") ?? "open";
    if (!["open", "cleared", "auto_resolved", "all"].includes(resolution)) return problem(422, "validation_failed", "Request validation failed");
    const items = st.findings.filter(
      (f) => (resolution === "all" || f.resolution === resolution) && (!q.get("kind") || f.kind === q.get("kind")) && (!q.get("document_id") || f.document_id === q.get("document_id")),
    );
    return HttpResponse.json({ items });
  }),
  http.post(`${API}/operations/reconciliation`, ({ request }) => {
    if (!authed(request)) return unauth();
    if (!can("operations:reconcile")) return forbidden();
    const active = st.runs.find((r) => r.status === "queued" || r.status === "running");
    if (active) return problem(409, "reconciliation_running", "A reconciliation run is already in progress", null, { run_id: active.id });
    const run: ReconciliationRun = { id: `run-${st.runs.length + 1}`, triggered_by: `user:${testMe.current.user_id}`, status: "queued", started_at: AT, finished_at: null, stats: {}, correlation_id: "corr-run-new" };
    st.runs.unshift(run);
    st.reads = 0;
    return HttpResponse.json({ run }, { status: 202 });
  }),
];
