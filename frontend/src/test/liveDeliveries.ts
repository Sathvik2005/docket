// Test stand-in for the LIVE delivery API and demo proxy (M09). It follows the server's
// rules: replay only dead-lettered operations that are still eligible, an Idempotency-Key
// returns the first replay again, and the proxy relays the simulated partner's scenario.
// Responses carry no mock header, like the real API.

import { http, HttpResponse } from "msw";
import type { DeliveryAttempt, DeliveryDetail, DeliveryOperation, DeliveryOpState, SimScenarioRequest, SimStatus } from "../api/types";
import { problem, TEST_TOKEN, testMe } from "./liveApi";

const AT = "2026-10-25T12:00:00.000Z";
const KEY = "4b1d6c2a-9e0f-4a51-8c33-2f0d1e7a9b10";

function attempt(n: number, outcome: string, status: number | null, extra: Partial<DeliveryAttempt> = {}): DeliveryAttempt {
  return {
    attempt_number: n, started_at: AT, finished_at: AT, request_sent: status !== null, status_code: status, outcome,
    retry_after_s: outcome === "rate_limited" ? 2 : null, latency_ms: status ? 120 + n : null,
    error_category: outcome === "success" ? null : outcome, error_code: outcome === "success" ? null : `http_${status ?? "none"}`,
    response_excerpt: status ? `{"error":"synthetic","authorization":"[REDACTED]"}` : null, worker_id: "vm:1",
    ...extra,
  };
}

function op(n: number, state: DeliveryOpState, attempts: DeliveryAttempt[], why: string | null = null): DeliveryDetail & { why: string | null } {
  const last = attempts[attempts.length - 1];
  const operation: DeliveryOperation = {
    id: `del-${n}`, document_id: `doc-${n}`, result_id: `res-${n}`, decision_id: `dec-${n}`, partner_slug: "northwind-claims-system",
    operation_kind: "create_claim", idempotency_key: KEY.replace(/.$/, String(n)), state, attempts: attempts.length, max_attempts: 8,
    max_age_s: 86400, first_attempt_at: attempts.length ? AT : null, next_attempt_at: state === "retry_scheduled" ? AT : null,
    last_status_code: last?.status_code ?? null, last_outcome: last?.outcome ?? null, last_error_category: last?.error_category ?? null,
    last_error_code: last?.error_code ?? null, receipt_reference: state === "delivered" ? `NW-CLM-900${n}` : null, replay_count: 0,
    delivered_at: state === "delivered" ? AT : null, dead_lettered_at: state === "dead_lettered" ? AT : null,
    correlation_id: `corr-del-${n}`, created_at: AT, updated_at: AT,
  };
  return {
    operation,
    // The server masks claimant_name for display (M12) and says so in redacted_fields.
    payload: { claim_reference: `CLM-2026-00${4800 + n}`, claimant_name: "[REDACTED]", claim_amount: "1274.40", currency: "USD" },
    redacted_fields: ["claimant_name"],
    receipt: state === "delivered" ? { claim_number: `NW-CLM-900${n}` } : null,
    replay: { eligible: false, reason: null },
    attempts,
    history: [
      { at: AT, kind: "transition", from_state: null, to_state: "ready", cause: "outbox_published", actor_type: "system", actor_id: null, correlation_id: null },
      ...(state === "ready" ? [] : [{ at: AT, kind: "transition" as const, from_state: "ready", to_state: state, cause: "worker_claimed", actor_type: "system", actor_id: "delivery-worker", correlation_id: `corr-del-${n}` }]),
    ],
    why,
  };
}

const initial = () => {
  const failures = [1, 2, 3, 4, 5, 6, 7, 8].map((i) => attempt(i, i % 2 ? "transient" : "rate_limited", i % 2 ? 503 : 429));
  return {
    ops: [
      op(1, "delivered", [attempt(1, "rate_limited", 429), attempt(2, "success", 201)]),
      op(2, "dead_lettered", failures),
      op(3, "retry_scheduled", [attempt(1, "transient", 503)]),
      op(4, "dead_lettered", failures, "approval_superseded"),
    ],
    replays: new Map<string, string>(),
    sim: {
      fault_injection_enabled: true, scenario: null, claims_total: 1, duplicate_external_document_ids: [],
      receipts: [{ claim_number: "NW-CLM-9001", external_document_id: "doc-1", idempotency_key: KEY, received_at: AT, correlation_id: "corr-del-1" }],
      requests_total: 2, requests_by_outcome: { rate_limited: 1, accepted: 1 },
    } as SimStatus,
  };
};
let st = initial();
export function resetLiveDeliveries() {
  st = initial();
}

const authed = (r: Request) => r.headers.get("authorization") === `Bearer ${TEST_TOKEN}`;
const unauth = () => problem(401, "unauthenticated", "Authentication required");
const can = (p: string) => testMe.current.permissions.includes(p);
const forbidden = () => problem(403, "forbidden", "You do not have permission to perform this action");
const API = "*/api/v1";

function detail(o: (typeof st.ops)[number]): DeliveryDetail {
  const replayable = o.operation.state === "dead_lettered" && o.why === null;
  const { why: _w, ...rest } = o;
  return {
    ...rest,
    operation: { ...o.operation },
    replay: { eligible: replayable, reason: replayable ? null : (o.why ?? `only dead-lettered deliveries can be replayed (${o.operation.state})`) },
  };
}

export const deliveryHandlers = [
  http.get(`${API}/deliveries`, ({ request }) => {
    if (!authed(request)) return unauth();
    const u = new URL(request.url).searchParams;
    const items = st.ops
      .map((o) => o.operation)
      .filter((o) => (!u.get("state") || o.state === u.get("state")) && (!u.get("document_id") || o.document_id === u.get("document_id")))
      .slice(0, Number(u.get("limit") ?? 50));
    return HttpResponse.json({ items, next_cursor: null });
  }),
  http.get(`${API}/deliveries/:id`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const o = st.ops.find((x) => x.operation.id === params.id);
    return o ? HttpResponse.json(detail(o)) : problem(404, "not_found", "Not found");
  }),
  http.post(`${API}/deliveries/:id/replay`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    if (!can("deliveries:replay")) return forbidden();
    const o = st.ops.find((x) => x.operation.id === params.id);
    if (!o) return problem(404, "not_found", "Not found");
    const body = (await request.json()) as { reason?: string };
    if (!body.reason || body.reason.length < 3) return problem(422, "validation_failed", "Request validation failed");
    const key = request.headers.get("idempotency-key");
    if (key && st.replays.get(key) === o.operation.id) return HttpResponse.json({ operation: o.operation, replayed: true }, { status: 202 });
    if (o.operation.state !== "dead_lettered") return problem(409, "not_replayable", `Only dead-lettered deliveries can be replayed (${o.operation.state})`);
    if (o.why) return problem(409, "not_eligible", "This delivery is no longer eligible", o.why);
    Object.assign(o.operation, { state: "ready", replay_count: o.operation.replay_count + 1, next_attempt_at: AT, dead_lettered_at: null });
    o.history.push(
      { at: AT, kind: "operator_action", action: "delivery.replayed", outcome: "success", actor_type: "user", actor_id: testMe.current.user_id, reason_code: null, correlation_id: "corr-replay" },
      { at: AT, kind: "transition", from_state: "dead_lettered", to_state: "ready", cause: "operator_replay", actor_type: "user", actor_id: testMe.current.user_id, correlation_id: "corr-replay" },
    );
    if (key) st.replays.set(key, o.operation.id);
    return HttpResponse.json({ operation: o.operation, replayed: false }, { status: 202 });
  }),

  http.get(`${API}/demo/partner-status`, ({ request }) => {
    if (!authed(request)) return unauth();
    return can("demo:manage") ? HttpResponse.json(st.sim) : forbidden();
  }),
  http.put(`${API}/demo/partner-scenario`, async ({ request }) => {
    if (!authed(request)) return unauth();
    if (!can("demo:manage")) return forbidden();
    if (!st.sim.fault_injection_enabled) return problem(404, "fault_injection_disabled", "Fault injection is not enabled");
    const b = (await request.json()) as SimScenarioRequest;
    st.sim.scenario =
      b.mode === "success" && !b.fail_count
        ? null
        : { mode: b.mode, config: { retry_after_s: b.retry_after_s ?? 2, status_code: b.status_code ?? 500 }, remaining_failures: b.fail_count ?? null, expires_at: null, active: true };
    return HttpResponse.json(st.sim.scenario);
  }),
];
