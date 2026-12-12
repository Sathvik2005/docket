// Test stand-ins for endpoints that are LIVE on the backend (identity, users, documents,
// schemas, audit). Shapes follow the served OpenAPI. Responses carry no mock data-source
// header, exactly like the real API, so the UI must treat them as live data.

import { http, HttpResponse } from "msw";
import type { AuditEvent, ClassificationOut, DocumentOut, Me, ResultOut, SchemaSpec, SchemaVersionOut, TimelineEntry, UserOut, VersionOut } from "../api/types";

export const ALL_PERMISSIONS = [
  "documents:read", "documents:upload", "documents:download", "documents:reprocess", "documents:archive",
  "improvement:read", "improvement:propose", "improvement:approve", "ai:read", "ai:build_datasets", "ai:export_data", "cases:read", "cases:manage", "rules:read", "rules:author", "rules:approve", "workflows:execute", "knowledge:manage", "mortgage_events:record", "mortgage_events:verify", "knowledge:read", "reviews:read", "reviews:decide", "reviews:override_validation", "schemas:read", "schemas:manage", "integrations:read", "integrations:manage",
  "events:read", "events:read_payload", "events:replay", "deliveries:read", "deliveries:replay",
  "operations:read", "operations:reconcile", "audit:read", "users:read", "users:manage", "demo:manage",
];

export const defaultMe = (): Me => ({
  user_id: "u-reviewer",
  email: "reviewer@acme.example",
  display_name: "Riley Reviewer",
  tenant_id: "t-acme",
  roles: ["test_everything"],
  permissions: [...ALL_PERMISSIONS],
});

export const testMe: { current: Me } = { current: defaultMe() };

// base64url({"sub":"u-reviewer","exp":...}).sig, shaped like a real dev token.
export const TEST_TOKEN = `${btoa(JSON.stringify({ sub: "u-reviewer", exp: 4102444800 })).replace(/=+$/, "")}.sig`;

const T0 = Date.parse("2026-10-25T09:00:00Z");
const iso = (min: number) => new Date(T0 + min * 60_000).toISOString();
export const problem = (status: number, code: string, title: string, detail: string | null = null, extra: Record<string, unknown> = {}) =>
  HttpResponse.json({ type: `https://intakeflow.local/problems/${code}`, title, status, code, detail, correlation_id: "req-test", ...extra }, { status });

type Shape = Pick<DocumentOut, "status" | "processing_state" | "review_state" | "delivery_state">;
const SHAPES: Shape[] = [
  { status: "queued", processing_state: "queued", review_state: "not_started", delivery_state: "not_ready" },
  { status: "processing", processing_state: "processing", review_state: "not_started", delivery_state: "not_ready" },
  { status: "processed", processing_state: "processed", review_state: "not_started", delivery_state: "not_ready" },
  { status: "failed", processing_state: "failed", review_state: "not_started", delivery_state: "not_ready" },
  { status: "ready_for_delivery", processing_state: "processed", review_state: "approved", delivery_state: "retry_scheduled" },
];

function version(n: number, v: number, state: VersionOut["processing_state"]): VersionOut {
  return {
    id: `v-${n}-${v}`,
    version_number: v,
    processing_state: state,
    source: "upload",
    created_at: iso(n * 10 + v),
    file: { sha256: "ab".repeat(32), size_bytes: 20_480, mime_type: "application/pdf", original_filename: `claim-${n}.pdf`, page_count: 2 },
  };
}

function makeDoc(n: number): DocumentOut {
  const shape = SHAPES[n % SHAPES.length];
  return {
    id: `doc-${n}`,
    ...shape,
    title: `claim-${n}.pdf`,
    external_reference: `BRK-${1000 + n}`,
    possible_duplicate_of: n === 7 ? "doc-2" : null,
    archived_at: null,
    created_at: iso(-n * 30),
    updated_at: iso(-n * 30 + 5),
    correlation_id: `req-doc-${n}`,
    current_version: version(n, 1, shape.processing_state),
  };
}

const CLAIM_SPEC: SchemaSpec = {
  document_type: "claim_form",
  description: "Claim form (fictional)",
  fields: [
    { name: "claim_reference", label: "Claim Reference", type: "reference", required: true, critical: true, pattern: "CLM-\\d{4}-\\d{6}" },
    { name: "claim_amount", label: "Claim Amount", type: "money", required: true, min_value: "0.01" },
    { name: "currency", label: "Currency", type: "currency", required: true, allowed_values: ["USD", "EUR", "GBP"] },
  ],
  cross_field_rules: [],
  business_rules: [{ id: "amount_limit", kind: "max_amount", field: "claim_amount", limits: { "*": "250000" }, message: "Amount exceeds the limit" }],
  review_policy: { default_threshold: 0.85, require_human_approval: true },
};

interface State {
  docs: DocumentOut[];
  versions: Record<string, VersionOut[]>;
  schemas: { id: string; versions: SchemaVersionOut[] }[];
  audit: AuditEvent[];
  users: UserOut[];
  idempotency: Map<string, DocumentOut>;
}

function initial(): State {
  const docs = Array.from({ length: 30 }, (_, i) => makeDoc(i + 1));
  const versions = Object.fromEntries(
    docs.map((d) => [
      d.id,
      [
        {
          ...d.current_version!,
          attempts: d.processing_state === "queued" ? [] : [
            { id: `a-${d.id}`, attempt_number: 1, status: d.processing_state === "failed" ? "failed" : "succeeded", processing_version: "pipeline-0.4.0", stage_reached: d.processing_state === "failed" ? "ocr" : "stored", error_category: d.processing_state === "failed" ? "permanent" : null, error_code: d.processing_state === "failed" ? "unreadable_document" : null, error_detail_safe: d.processing_state === "failed" ? "No text on any page" : null, started_at: d.created_at, finished_at: d.updated_at },
          ],
        },
      ],
    ]),
  );
  const v = (n: number, status: string, spec: SchemaSpec): SchemaVersionOut => ({
    id: `sv-${n}`, document_type: "claim_form", version_number: n, status, config_hash: `${n}`.repeat(64), definition: spec,
    activated_at: status === "draft" ? null : iso(-1000 + n), retired_at: status === "retired" ? iso(-500) : null, created_at: iso(-1100 + n),
  });
  return {
    docs,
    versions,
    schemas: [{ id: "schema-claim", versions: [v(1, "retired", CLAIM_SPEC), v(2, "active", CLAIM_SPEC), v(3, "draft", { ...CLAIM_SPEC, description: "Draft with stricter limit" })] }],
    audit: [
      { id: "au-1", created_at: iso(-20), actor_type: "user", actor_id: "u-admin", action: "schema.activated", entity_type: "schema_version", entity_id: "sv-2", outcome: "success", from_state: "draft", to_state: "active", reason_code: null, correlation_id: "req-au-1", details: {} },
      { id: "au-2", created_at: iso(-10), actor_type: "user", actor_id: "u-reviewer", action: "users.roles_changed", entity_type: "user", entity_id: "u-intake", outcome: "denied", from_state: null, to_state: null, reason_code: "missing_permission", correlation_id: "req-au-2", details: {} },
    ],
    users: [
      { id: "u-admin", email: "admin@acme.example", display_name: "Avery Admin", is_active: true, roles: ["administrator"] },
      { id: "u-reviewer", email: "reviewer@acme.example", display_name: "Riley Reviewer", is_active: true, roles: ["reviewer"] },
      { id: "u-intake", email: "intake@acme.example", display_name: "Indra Intake", is_active: true, roles: ["intake_operator"] },
    ],
    idempotency: new Map(),
  };
}

let st = initial();
export function resetLiveApi() {
  st = initial();
}

const authed = (r: Request) => r.headers.get("authorization") === `Bearer ${TEST_TOKEN}`;
const unauth = () => problem(401, "unauthenticated", "Authentication required");
const API = "*/api/v1";

export const liveHandlers = [
  http.post(`${API}/auth/dev-token`, async ({ request }) => {
    const body = (await request.json()) as { email: string };
    if (body.email === "nobody@acme.example") return problem(401, "unauthenticated", "Unknown user");
    return HttpResponse.json({ access_token: TEST_TOKEN, token_type: "bearer", expires_in: 3600 });
  }),
  http.get(`${API}/me`, ({ request }) => (authed(request) ? HttpResponse.json(testMe.current) : unauth())),
  http.get(`${API}/health`, () => HttpResponse.json({ status: "ok", version: "0.6.0" })),
  http.get(`${API}/ready`, () => HttpResponse.json({ status: "ok", checks: { database: { status: "ok", required: true } } })),

  http.get(`${API}/users`, ({ request }) => (authed(request) ? HttpResponse.json(st.users) : unauth())),
  http.get(`${API}/roles`, ({ request }) =>
    authed(request)
      ? HttpResponse.json([
          { name: "administrator", description: "Configures the system" },
          { name: "reviewer", description: "Corrects and approves records" },
          { name: "intake_operator", description: "Submits documents" },
        ])
      : unauth(),
  ),
  http.put(`${API}/users/:id/roles`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    const body = (await request.json()) as { roles: string[]; reason: string };
    const u = st.users.find((x) => x.id === params.id);
    if (!u) return problem(404, "not_found", "Not found");
    u.roles = body.roles;
    return HttpResponse.json(u);
  }),

  http.get(`${API}/audit-events`, ({ request }) => {
    if (!authed(request)) return unauth();
    const url = new URL(request.url);
    const f = (k: keyof AuditEvent) => url.searchParams.get(k as string);
    const rows = st.audit.filter((a) => (["entity_type", "entity_id", "action", "outcome", "actor_id", "correlation_id"] as const).every((k) => !f(k) || a[k] === f(k)));
    return HttpResponse.json({ items: rows, next_cursor: null });
  }),

  http.get(`${API}/documents`, ({ request }) => {
    if (!authed(request)) return unauth();
    const url = new URL(request.url);
    const status = url.searchParams.get("status");
    const q = url.searchParams.get("q")?.toLowerCase();
    const rows = st.docs.filter(
      (d) => (url.searchParams.get("include_archived") === "true" || !d.archived_at) && (!status || d.status === status) && (!q || d.title.includes(q) || (d.external_reference ?? "").toLowerCase().includes(q)),
    );
    const limit = Number(url.searchParams.get("limit") ?? 50);
    const offset = Number(url.searchParams.get("cursor") ?? 0);
    return HttpResponse.json({ items: rows.slice(offset, offset + limit), next_cursor: offset + limit < rows.length ? String(offset + limit) : null });
  }),
  http.post(`${API}/documents`, ({ request }) => {
    if (!authed(request)) return unauth();
    const key = request.headers.get("idempotency-key");
    if (key && st.idempotency.has(key)) return HttpResponse.json(st.idempotency.get(key), { status: 200 });
    // jsdom's FormData cannot be parsed by the Node fetch stack; the body is not inspected here.
    const d = { ...makeDoc(99), id: "doc-new", title: "new-claim.pdf", ...SHAPES[0], current_version: version(99, 1, "queued") };
    st.docs.unshift(d);
    st.versions[d.id] = [{ ...d.current_version, attempts: [] }];
    if (key) st.idempotency.set(key, d);
    return HttpResponse.json(d, { status: 202 });
  }),
  http.get(`${API}/documents/:id`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const d = st.docs.find((x) => x.id === params.id);
    return d ? HttpResponse.json(d) : problem(404, "not_found", "Not found");
  }),
  http.get(`${API}/documents/:id/versions`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const v = st.versions[params.id as string];
    return v ? HttpResponse.json(v) : problem(404, "not_found", "Not found");
  }),
  // M12 trace: identifiers and states only. doc-2 reports a gap so the console's warning is exercised.
  http.get(`${API}/documents/:id/trace`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const d = st.docs.find((x) => x.id === params.id);
    if (!d) return problem(404, "not_found", "Not found");
    const corr = d.correlation_id ?? "corr-upload";
    const steps = [
      { stage: "document", entity_type: "document", entity_id: d.id, at: d.created_at, state: null, correlation_id: corr, links: { review_state: d.review_state } },
      { stage: "processing_attempt", entity_type: "processing_attempt", entity_id: `pa-${d.id}`, at: d.created_at, state: "succeeded", correlation_id: corr, links: { attempt_number: 1, usage_record_ids: ["u1", "u2", "u3"], error_code: null } },
      { stage: "review_task", entity_type: "review_task", entity_id: `rt-${d.id}`, at: d.created_at, state: "approved", correlation_id: "corr-review", links: {} },
    ];
    return HttpResponse.json({ document_id: d.id, steps, correlation_ids: [corr, "corr-review"], gaps: d.id === "doc-2" ? ["approved but no outbox event"] : [] });
  }),
  http.get(`${API}/documents/:id/timeline`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const d = st.docs.find((x) => x.id === params.id);
    if (!d) return problem(404, "not_found", "Not found");
    const rows: TimelineEntry[] = [
      { at: d.created_at, kind: "lifecycle", entity_type: "document_version", entity_id: d.current_version!.id, machine: "processing", from_state: "received", to_state: "queued", cause: "job_committed", actor_type: "user", actor_id: "u-intake", correlation_id: d.correlation_id },
      { at: d.created_at, kind: "audit", entity_type: "document", entity_id: d.id, action: "document.uploaded", from_state: null, to_state: null, cause: null, actor_type: "user", actor_id: "u-intake", correlation_id: d.correlation_id, outcome: "success" },
    ];
    return HttpResponse.json(rows);
  }),
  http.get(`${API}/documents/:id/results`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const d = st.docs.find((x) => x.id === params.id);
    if (!d) return problem(404, "not_found", "Not found");
    return HttpResponse.json(d.processing_state === "processed" ? [resultFor(d)] : []);
  }),
  http.get(`${API}/documents/:id/classification`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const d = st.docs.find((x) => x.id === params.id);
    if (!d) return problem(404, "not_found", "Not found");
    if (d.processing_state !== "processed") return problem(404, "not_found", "No classification yet");
    const c: ClassificationOut = {
      attempt_id: `att-${d.id}`,
      engine_version: "classification-engine-1.0.0",
      config_hash: "44acdb7a8cf5673836c66cbf69e320bc6c0c2b1a03d696e92a1af094807950e5",
      hold_rate: 0,
      hold_rate_alarm: false,
      inventory: { holds: [], anomalies: [{ code: "false_split_risk_avoided", message: "Heading did not split the document.", severity: "info", pages: [1, 2] }] },
    };
    return HttpResponse.json(c);
  }),
  http.get(`${API}/documents/:id/versions/:vid/content`, ({ request }) =>
    authed(request) ? new HttpResponse("%PDF-1.4 synthetic", { headers: { "content-type": "application/pdf" } }) : unauth(),
  ),
  http.post(`${API}/documents/:id/process`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    const body = (await request.json()) as { reason?: string };
    if (!body.reason || body.reason.length < 3) return problem(422, "validation_failed", "Request validation failed");
    const d = st.docs.find((x) => x.id === params.id);
    if (!d) return problem(404, "not_found", "Not found");
    Object.assign(d, SHAPES[0]);
    return HttpResponse.json(d, { status: 202 });
  }),
  http.post(`${API}/documents/:id/archive`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    const d = st.docs.find((x) => x.id === params.id);
    if (!d) return problem(404, "not_found", "Not found");
    d.archived_at = iso(0);
    d.status = "archived";
    return HttpResponse.json(d);
  }),

  http.get(`${API}/schemas`, ({ request }) =>
    authed(request)
      ? HttpResponse.json(
          st.schemas.map((s) => ({
            id: s.id,
            document_type: s.versions[0].document_type,
            active_version: s.versions.find((v) => v.status === "active")?.version_number ?? null,
            versions: s.versions.map((v) => v.version_number),
          })),
        )
      : unauth(),
  ),
  http.get(`${API}/schemas/:id/versions/:n`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const v = st.schemas.find((s) => s.id === params.id)?.versions.find((x) => x.version_number === Number(params.n));
    return v ? HttpResponse.json(v) : problem(404, "not_found", "Not found");
  }),
  http.post(`${API}/schemas`, async ({ request }) => {
    if (!authed(request)) return unauth();
    const { definition } = (await request.json()) as { definition: SchemaSpec };
    if (!definition.fields?.length) return problem(422, "invalid_schema", "Schema configuration is invalid", "fields: List should have at least 1 item");
    let s = st.schemas.find((x) => x.versions[0].document_type === definition.document_type);
    if (!s) {
      s = { id: `schema-${definition.document_type}`, versions: [] };
      st.schemas.push(s);
    }
    const v: SchemaVersionOut = { id: `sv-new-${s.versions.length + 1}`, document_type: definition.document_type, version_number: s.versions.length + 1, status: "draft", config_hash: "f".repeat(64), definition, activated_at: null, retired_at: null, created_at: iso(0) };
    s.versions.push(v);
    return HttpResponse.json(v, { status: 201 });
  }),
  http.put(`${API}/schemas/:id/versions/:n`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    const v = st.schemas.find((s) => s.id === params.id)?.versions.find((x) => x.version_number === Number(params.n));
    if (!v) return problem(404, "not_found", "Not found");
    if (v.status !== "draft") return problem(409, "schema_not_draft", "Only drafts can be edited");
    v.definition = ((await request.json()) as { definition: SchemaSpec }).definition;
    return HttpResponse.json(v);
  }),
  http.post(`${API}/schemas/:id/versions/:n/activate`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const s = st.schemas.find((x) => x.id === params.id);
    const v = s?.versions.find((x) => x.version_number === Number(params.n));
    if (!s || !v) return problem(404, "not_found", "Not found");
    s.versions.forEach((x) => {
      if (x.status === "active") Object.assign(x, { status: "retired", retired_at: iso(0) });
    });
    Object.assign(v, { status: "active", activated_at: iso(0) });
    return HttpResponse.json(v);
  }),
  http.post(`${API}/schemas/dry-run`, async ({ request }) => {
    if (!authed(request)) return unauth();
    const { values } = (await request.json()) as { values: Record<string, string | null> };
    const amount = values.claim_amount;
    const amountOk = amount !== null && /^\d+(\.\d{1,2})?$/.test(amount ?? "");
    return HttpResponse.json({
      is_valid: amountOk && !!values.claim_reference && !!values.currency,
      fields: {
        claim_reference: values.claim_reference ? { status: "valid", normalized_value: values.claim_reference, findings: [] } : { status: "missing", normalized_value: null, findings: [{ layer: "structural", code: "required", message: "Required field is missing", fields: ["claim_reference"], rule_id: null }] },
        claim_amount: amountOk ? { status: "valid", normalized_value: amount, findings: [] } : { status: "invalid", normalized_value: null, findings: [{ layer: "field", code: "invalid_money", message: "Not a valid amount", fields: ["claim_amount"], rule_id: null }] },
        currency: values.currency ? { status: "valid", normalized_value: values.currency, findings: [] } : { status: "missing", normalized_value: null, findings: [] },
      },
      record_findings: [],
    });
  }),
];

function resultFor(d: DocumentOut): ResultOut {
  const field = (name: string, value: string, extra: Partial<ResultOut["fields"][number]> = {}): ResultOut["fields"][number] => ({
    id: `f-${d.id}-${name}`, name, raw_value: value, normalized_value: value, confidence: 0.97, confidence_source: "synthetic",
    page: 1, bbox: null, source_text: `${name}: ${value}`, method: "label_match:text_layer", validation_status: "valid",
    validation_messages: [], review_required: false, review_reasons: [], ...extra,
  });
  return {
    id: `res-${d.id}`, document_version_id: d.current_version!.id, attempt_id: `att-${d.id}`, processing_version: "pipeline-0.5.0",
    instance_id: "inst-001", document_type: "claim_form", identity_state: "EXACT", pages: [1, 2],
    grades: { boundary: "HIGH", identity: "HIGH", instance: "HIGH", sequence: "HIGH", completeness: "HIGH", missing_page: "MEDIUM" },
    routing: "proceed_with_flag", hold_reasons: [], completeness: "COMPLETE", schema_version_id: "sv-2", schema_version_number: 2,
    extractor_version: "label-extractor-1.0", confidence_source: "synthetic", record_findings: [], review_required: true,
    review_reasons: ["policy_requires_approval"], is_current: true, created_at: d.updated_at,
    fields: [
      field("claim_reference", "CLM-2026-004821"),
      field("loss_date", "2026-13-40", { normalized_value: null, validation_status: "invalid", validation_messages: [{ code: "invalid_date", message: "Not a valid date" }], review_required: true, review_reasons: ["validation_failed"] }),
    ],
  };
}
