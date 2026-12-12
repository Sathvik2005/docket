// Test stand-in for the LIVE review API (M07). It follows the server's rules closely
// enough to exercise the workbench: claims and versions, confirmation vs correction,
// revalidation, approval blockers with permission-checked overrides, reason codes.
// Responses carry no mock header, like the real API.

import { http, HttpResponse } from "msw";
import type { ReviewBlocker, ReviewField, ReviewTaskDetail, ReviewTaskSummary } from "../api/types";
import { problem, TEST_TOKEN, testMe } from "./liveApi";

interface FieldState {
  id: string;
  name: string;
  extracted: string | null;
  current: string | null;
  kind: "correction" | "confirmation" | null;
  confidence: number | null;
  page: number | null;
  reasons: string[];
}

interface TaskState {
  summary: ReviewTaskSummary;
  fields: FieldState[];
  corrections: ReviewTaskDetail["history"]["corrections"];
  decisions: ReviewTaskDetail["history"]["decisions"];
}

const AT = "2026-10-25T10:00:00.000Z";
const ME = () => testMe.current.user_id;

function task(id: string, docId: string, title: string, assignee: string | null): TaskState {
  return {
    summary: {
      id, document_id: docId, document_title: title, external_reference: "CLM-2026-004821",
      status: assignee ? "claimed" : "open", outcome: null, reasons: ["validation_failed", "low_confidence"],
      assignee_id: assignee, version: 1, created_at: AT, claimed_at: assignee ? AT : null, completed_at: null,
    },
    fields: [
      { id: `${id}-f1`, name: "claim_reference", extracted: "CLM-2026-004821", current: "CLM-2026-004821", kind: null, confidence: 0.97, page: 1, reasons: [] },
      { id: `${id}-f2`, name: "claim_amount", extracted: "4,8l0.00", current: "4,8l0.00", kind: null, confidence: 0.41, page: 2, reasons: ["validation_failed"] },
      { id: `${id}-f3`, name: "claimant_name", extracted: null, current: null, kind: null, confidence: null, page: null, reasons: ["required_missing"] },
      { id: `${id}-f4`, name: "incident_date", extracted: "2026-09-14", current: "2026-09-14", kind: null, confidence: 0.55, page: 1, reasons: ["low_confidence"] },
    ],
    corrections: [],
    decisions: [],
  };
}

const initial = () => ({
  tasks: [task("rev-1", "doc-2", "claim-2.pdf", null), task("rev-2", "doc-7", "claim-7.pdf", "u-senior")],
});
let st = initial();
export function resetLiveReviews() {
  st = initial();
}

function validate(f: FieldState): Pick<ReviewField, "status" | "findings" | "normalized_value"> {
  const v = f.current;
  if (v === null || v.trim() === "") {
    return f.name === "claimant_name"
      ? { status: "missing", normalized_value: null, findings: [{ layer: "structural", code: "required", message: "claimant_name is required", fields: [f.name], rule_id: null }] }
      : { status: "not_checked", normalized_value: null, findings: [] };
  }
  if (f.name === "claim_amount") {
    const n = Number(v.replace(/,/g, ""));
    return /^[\d,]+(\.\d{1,2})?$/.test(v) && n > 0
      ? { status: "valid", normalized_value: n.toFixed(2), findings: [] }
      : { status: "invalid", normalized_value: null, findings: [{ layer: "field", code: "invalid_money", message: "Not a valid amount", fields: [f.name], rule_id: null }] };
  }
  return { status: "valid", normalized_value: v.trim(), findings: [] };
}

function blockers(t: TaskState): ReviewBlocker[] {
  const out: ReviewBlocker[] = [];
  for (const f of t.fields) {
    const v = validate(f);
    const base = { instance_id: "inst-001", field_id: f.id };
    if (v.status === "missing") out.push({ ...base, key: `inst-001:${f.name}:missing`, code: "missing_required", message: `${f.name} is required`, overridable: false, override_permission: null });
    else if (v.status === "invalid") out.push({ ...base, key: `inst-001:${f.name}:invalid`, code: "validation_failed", message: v.findings.map((x) => x.message).join("; "), overridable: true, override_permission: "reviews:override_validation" });
    if (f.reasons.includes("low_confidence") && f.kind === null)
      out.push({ ...base, key: `inst-001:${f.name}:unconfirmed`, code: "unconfirmed_field", message: `${f.name} needs a reviewer to confirm or correct it`, overridable: false, override_permission: null });
  }
  return out;
}

function detail(t: TaskState): ReviewTaskDetail {
  const b = blockers(t);
  return {
    task: { ...t.summary },
    eligible: b.length === 0,
    blockers: b,
    results: [
      {
        result_id: `res-${t.summary.document_id}`, instance_id: "inst-001", document_type: "claim_form", pages: [1, 2],
        grades: { boundary: "HIGH", identity: "HIGH", instance: "HIGH", sequence: "HIGH", completeness: "HIGH", missing_page: "HIGH" },
        routing: "proceed", hold_reasons: [], completeness: "COMPLETE", schema_version_id: "sv-2", confidence_source: "synthetic", record_findings: [],
        fields: t.fields.map((f) => ({
          field_id: f.id, name: f.name, extracted_value: f.extracted, current_value: f.current,
          corrected: f.kind === "correction", confirmed: f.kind !== null, ...validate(f),
          confidence: f.confidence, page: f.page, bbox: null,
          source_text: testMe.current.permissions.includes("documents:download") && f.extracted ? `${f.name}: ${f.extracted}` : null,
          method: "label_match:text_layer", review_reasons: f.reasons,
        })),
      },
    ],
    history: { corrections: t.corrections, decisions: t.decisions },
  };
}

const authed = (r: Request) => r.headers.get("authorization") === `Bearer ${TEST_TOKEN}`;
const unauth = () => problem(401, "unauthenticated", "Authentication required");
const find = (id: unknown) => st.tasks.find((t) => t.summary.id === id);
const API = "*/api/v1";

/** The server's lock_task: task exists, version matches, task still active. */
function lock(t: TaskState | undefined, expected: number) {
  if (!t) return problem(404, "not_found", "Not found");
  if (t.summary.version !== expected) return problem(409, "conflict_stale_version", "The record was changed by someone else");
  if (t.summary.status === "completed" || t.summary.status === "cancelled") return problem(409, "task_not_active", `The review task is ${t.summary.status}`);
  return null;
}
const assigneeOnly = (t: TaskState) =>
  t.summary.status !== "claimed" || t.summary.assignee_id !== ME() ? problem(409, "not_assignee", "Claim the review task before changing it") : null;

export const reviewHandlers = [
  http.get(`${API}/reviews`, ({ request }) => {
    if (!authed(request)) return unauth();
    const url = new URL(request.url);
    const status = url.searchParams.get("status") ?? "active";
    const mine = url.searchParams.get("assignee") === "me";
    const items = st.tasks
      .map((t) => t.summary)
      .filter((s) => (status === "active" ? s.status === "open" || s.status === "claimed" : s.status === status) && (!mine || s.assignee_id === ME()));
    return HttpResponse.json({ items, next_cursor: null });
  }),
  http.get(`${API}/reviews/:id`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const t = find(params.id);
    return t ? HttpResponse.json(detail(t)) : problem(404, "not_found", "Not found");
  }),
  http.post(`${API}/reviews/:id/claim`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    const t = find(params.id);
    const body = (await request.json()) as { expected_version: number };
    const refused = lock(t, body.expected_version);
    if (refused) return refused;
    if (t!.summary.status === "claimed") return problem(409, "already_claimed", "Another reviewer has claimed this task");
    Object.assign(t!.summary, { status: "claimed", assignee_id: ME(), claimed_at: AT, version: t!.summary.version + 1 });
    return HttpResponse.json(detail(t!));
  }),
  http.post(`${API}/reviews/:id/release`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    const t = find(params.id);
    const body = (await request.json()) as { expected_version: number };
    const refused = lock(t, body.expected_version) ?? assigneeOnly(t!);
    if (refused) return refused;
    Object.assign(t!.summary, { status: "open", assignee_id: null, claimed_at: null, version: t!.summary.version + 1 });
    return HttpResponse.json(detail(t!));
  }),
  http.patch(`${API}/reviews/:id/fields/:fieldId`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    const t = find(params.id);
    const body = (await request.json()) as { value: string | null; reason: string | null; expected_version: number };
    const refused = lock(t, body.expected_version) ?? assigneeOnly(t!);
    if (refused) return refused;
    const f = t!.fields.find((x) => x.id === params.fieldId);
    if (!f) return problem(404, "not_found", "Not found");
    const kind = body.value === f.extracted ? "confirmation" : "correction";
    // The seeded claim_form schema lists claim_amount under reason_required_fields.
    if (kind === "correction" && f.name === "claim_amount" && !body.reason) return problem(422, "reason_required", "A reason is required when correcting claim_amount");
    t!.corrections.push({ id: `${t!.summary.id}-c${t!.corrections.length + 1}`, field_id: f.id, kind, original_value: f.extracted, corrected_value: body.value, reason: body.reason, corrected_by: ME(), revalidation: null, created_at: AT });
    Object.assign(f, { current: body.value, kind });
    t!.summary.version += 1;
    return HttpResponse.json(detail(t!));
  }),
  http.post(`${API}/reviews/:id/decision`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    const t = find(params.id);
    const body = (await request.json()) as { decision: "approve" | "reject" | "request_correction"; reason_code: string | null; comment: string | null; overrides: { key: string; reason: string }[]; expected_version: number };
    const refused = lock(t, body.expected_version) ?? assigneeOnly(t!);
    if (refused) return refused;
    const used: { key: string; code: string; reason: string }[] = [];
    if (body.decision === "approve") {
      const given = new Map(body.overrides.map((o) => [o.key, o.reason]));
      const open = blockers(t!).filter((b) => {
        const reason = given.get(b.key);
        if (reason && b.override_permission && testMe.current.permissions.includes(b.override_permission)) {
          used.push({ key: b.key, code: b.code, reason });
          return false;
        }
        return true;
      });
      if (open.length > 0) return problem(422, "not_eligible", "Approval is blocked by unresolved conditions", null, { blockers: open });
    } else if (!body.reason_code) {
      return problem(422, "reason_required", "A reason code is required");
    }
    t!.decisions.push({ id: `${t!.summary.id}-d1`, decision: body.decision, reason_code: body.reason_code, comment: body.comment, overrides: used, decided_by: ME(), task_version_seen: t!.summary.version, created_at: AT });
    Object.assign(t!.summary, { status: "completed", outcome: body.decision, completed_at: AT, version: t!.summary.version + 1 });
    const approved = body.decision === "approve" ? { instances: [{ instance_id: "inst-001", values: Object.fromEntries(t!.fields.map((f) => [f.name, validate(f).normalized_value])) }] } : null;
    return HttpResponse.json({ ...detail(t!), decision: { id: `${t!.summary.id}-d1`, approved_record: approved } });
  }),
];
