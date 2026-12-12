// Test stand-in for the LIVE partner list and inbound event API (M08). It follows the
// server's rules: replay only for dead-lettered events with a retained payload, resolve
// for dead-lettered or processed ones, both guarded by the event version; payloads only
// with events:read_payload. Responses carry no mock header, like the real API.

import { http, HttpResponse } from "msw";
import type { EventState, InboundEventDetail, Partner } from "../api/types";
import { problem, TEST_TOKEN, testMe } from "./liveApi";

const AT = "2026-10-25T11:00:00.000Z";

const PARTNERS: Partner[] = [
  { id: "p-harbor", slug: "harbor-brokers", name: "Harbor Brokers (fictional)", base_url: null, auth_secret_ref: null, inbound_hmac_secret_ref: "HARBOR_WEBHOOK_HMAC", rate_limit_per_sec: null, is_enabled: true, version: 1, webhook_url: "/api/v1/webhooks/harbor-brokers" },
  { id: "p-northwind", slug: "northwind-claims", name: "Northwind Claims System (simulated)", base_url: "http://localhost:8000/sim/partner", auth_secret_ref: "NORTHWIND_API_TOKEN", inbound_hmac_secret_ref: null, rate_limit_per_sec: 10, is_enabled: true, version: 4, webhook_url: "/api/v1/webhooks/northwind-claims" },
];

function event(n: number, state: EventState, extra: Partial<InboundEventDetail> = {}): InboundEventDetail {
  const accepted = !["rejected", "duplicate", "conflict"].includes(state);
  return {
    id: `evt-${n}`, partner_id: "p-harbor", partner_slug: "harbor-brokers", partner_event_id: `hb-evt-${5100 + n}`,
    event_type: "claim.document_submitted", state, auth_outcome: "verified", signature_valid: true, timestamp_skew_s: 2,
    payload_sha256: `${n}`.padStart(64, "a"), payload_size_bytes: 2048, payload_retained: accepted, rejection_reason: null,
    http_status: accepted ? 202 : 200, duplicate_of_id: null, delivery_count: 1, last_delivery_at: AT,
    business_reference: `CLM-2026-00${4800 + n}`, document_id: state === "processed" ? "doc-2" : null, document_version_id: null,
    normalized_outcome: state === "processed" ? "created" : null, attempts: state === "processed" ? 1 : 0,
    last_error_category: null, last_error_code: null, replay_count: 0, replay_eligible: false, correlation_id: `corr-evt-${n}`,
    received_at: AT, processed_at: state === "processed" ? AT : null, version: 1,
    delivery_metadata: { user_agent: "harbor-sender/1.0" }, payload_visible: true,
    payload: accepted ? { event_id: `hb-evt-${5100 + n}`, event_type: "claim.document_submitted", claim_reference: `CLM-2026-00${4800 + n}` } : null,
    payload_purged_at: null, job: null,
    history: [{ from_state: null, to_state: "received", cause: "http_request", actor_type: "partner", actor_id: "harbor-brokers", correlation_id: `corr-evt-${n}`, created_at: AT }],
    repeat_deliveries: [],
    ...extra,
  };
}

const initial = () => {
  const events = [
    event(1, "processed", { repeat_deliveries: [{ id: "evt-2", state: "duplicate", http_status: 200, received_at: AT }] }),
    event(2, "duplicate", { duplicate_of_id: "evt-1", partner_event_id: "hb-evt-5101", http_status: 200 }),
    event(3, "rejected", { auth_outcome: "invalid_signature", signature_valid: false, http_status: 401, rejection_reason: "invalid_signature", business_reference: null }),
    event(4, "rejected", { auth_outcome: "stale_timestamp", http_status: 401, rejection_reason: "stale_timestamp", timestamp_skew_s: 912, business_reference: null }),
    event(5, "conflict", { http_status: 409, rejection_reason: "event_id_conflict" }),
    event(6, "dead_lettered", { attempts: 5, last_error_category: "permanent", last_error_code: "document_unreadable" }),
    event(7, "dead_lettered", { attempts: 5, payload: null, payload_retained: false, payload_purged_at: AT, last_error_category: "transient", last_error_code: "storage_unavailable" }),
  ];
  for (const e of events) e.replay_eligible = e.state === "dead_lettered" && e.payload !== null;
  return { events };
};
let st = initial();
export function resetLiveIntegrations() {
  st = initial();
}

const authed = (r: Request) => r.headers.get("authorization") === `Bearer ${TEST_TOKEN}`;
const unauth = () => problem(401, "unauthenticated", "Authentication required");
const can = (p: string) => testMe.current.permissions.includes(p);
const API = "*/api/v1";

function view(e: InboundEventDetail): InboundEventDetail {
  return can("events:read_payload") ? { ...e } : { ...e, payload: null, payload_visible: false };
}

function move(e: InboundEventDetail, to: EventState, cause: string) {
  e.history.push({ from_state: e.state, to_state: to, cause, actor_type: "user", actor_id: testMe.current.user_id, correlation_id: "req-test", created_at: AT });
  e.state = to;
}

async function action(request: Request, id: unknown) {
  const e = st.events.find((x) => x.id === id);
  if (!e) return { refused: problem(404, "not_found", "Not found") };
  const body = (await request.json()) as { reason?: string; expected_version?: number | null };
  if (!body.reason || body.reason.length < 3) return { refused: problem(422, "validation_failed", "Request validation failed") };
  if (body.expected_version != null && body.expected_version !== e.version) return { refused: problem(409, "conflict_stale_version", "The event changed; reload and retry") };
  return { e };
}

export const integrationHandlers = [
  http.get(`${API}/integrations`, ({ request }) => (authed(request) ? HttpResponse.json(PARTNERS) : unauth())),
  http.get(`${API}/events`, ({ request }) => {
    if (!authed(request)) return unauth();
    const u = new URL(request.url).searchParams;
    const items = st.events
      .filter((e) => (!u.get("state") || e.state === u.get("state")) && (!u.get("partner") || e.partner_slug === u.get("partner")) && (!u.get("event_type") || e.event_type === u.get("event_type")) && (!u.get("q") || e.partner_event_id === u.get("q")))
      .map(({ delivery_metadata: _m, payload_visible: _v, payload: _p, payload_purged_at: _x, job: _j, history: _h, repeat_deliveries: _r, ...summary }) => summary);
    return HttpResponse.json({ items, next_cursor: null });
  }),
  http.get(`${API}/events/:id`, ({ request, params }) => {
    if (!authed(request)) return unauth();
    const e = st.events.find((x) => x.id === params.id);
    return e ? HttpResponse.json(view(e)) : problem(404, "not_found", "Not found");
  }),
  http.post(`${API}/events/:id/replay`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    if (!can("events:replay")) return problem(403, "forbidden", "You do not have permission to perform this action");
    const { e, refused } = await action(request, params.id);
    if (refused) return refused;
    if (e.state !== "dead_lettered") return problem(409, "not_eligible", "Only dead-lettered events can be replayed", `state: ${e.state}`);
    if (!e.payload) return problem(409, "payload_purged", "The payload is no longer retained");
    move(e, "replayed", "operator_replay");
    move(e, "queued", "job_created:replay");
    Object.assign(e, { replay_count: e.replay_count + 1, replay_eligible: false, version: e.version + 1 });
    return HttpResponse.json(view(e), { status: 202 });
  }),
  http.post(`${API}/events/:id/resolve`, async ({ request, params }) => {
    if (!authed(request)) return unauth();
    if (!can("events:replay")) return problem(403, "forbidden", "You do not have permission to perform this action");
    const { e, refused } = await action(request, params.id);
    if (refused) return refused;
    if (e.state !== "dead_lettered" && e.state !== "processed") return problem(409, "invalid_transition", "Invalid state transition");
    move(e, "resolved", "operator_resolve");
    Object.assign(e, { replay_eligible: false, version: e.version + 1 });
    return HttpResponse.json(view(e));
  }),
];
