// Table columns shared between list pages.
import { Link } from "react-router";
import type { DeliveryOperation, DeliveryOpState, EventState, InboundEvent } from "../api/types";
import type { Column } from "../components/DataTable";
import { shortId, stateLabel } from "../components/format";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";

export const EVENT_STATES: EventState[] = [
  "received", "rejected", "authenticated", "duplicate", "conflict", "accepted", "queued",
  "processing", "processed", "retry_scheduled", "dead_lettered", "replayed", "resolved",
];

export const eventColumns: Column<InboundEvent>[] = [
  {
    header: "Event",
    primary: true,
    render: (e) => (
      <>
        <Link className="nowrap" to={`/events/${e.id}`}>{e.partner_event_id ?? `Unreadable delivery ${shortId(e.id)}`}</Link>
        {e.business_reference && <div className="muted small">{e.business_reference}</div>}
      </>
    ),
  },
  { header: "Partner", render: (e) => e.partner_slug },
  { header: "Type", secondary: true, render: (e) => (e.event_type ? <code>{e.event_type}</code> : "—") },
  { header: "State", render: (e) => <StatusBadge machine="event" value={e.state} /> },
  { header: "Response", secondary: true, render: (e) => <span className="nowrap">HTTP {e.http_status}</span> },
  {
    header: "Authentication",
    secondary: true,
    render: (e) => (e.auth_outcome === "verified" ? "Verified" : <span className="badge badge-fail">{stateLabel(e.auth_outcome)}</span>),
  },
  { header: "Reason", secondary: true, render: (e) => e.rejection_reason ?? e.last_error_code ?? "—" },
  { header: "Deliveries", secondary: true, numeric: true, render: (e) => e.delivery_count },
  { header: "Received", render: (e) => <span className="nowrap"><Time iso={e.received_at} /></span> },
];

/** States in which the worker still owns a delivery, so pages keep watching it. */
export const IN_PROGRESS: DeliveryOpState[] = ["ready", "in_flight", "retry_scheduled"];

export const deliveryColumns: Column<DeliveryOperation>[] = [
  {
    header: "Delivery",
    primary: true,
    render: (d) => (
      <>
        <Link className="nowrap" to={`/deliveries/${d.id}`}>Document {shortId(d.document_id)}</Link>
        <div className="muted small">{d.operation_kind}</div>
      </>
    ),
  },
  { header: "Partner", render: (d) => d.partner_slug },
  { header: "State", render: (d) => <StatusBadge machine="delivery" value={d.state} /> },
  { header: "Attempts", numeric: true, render: (d) => `${d.attempts} / ${d.max_attempts}` },
  {
    header: "Last result",
    secondary: true,
    render: (d) => (d.last_status_code ? `HTTP ${d.last_status_code}` : "—") + (d.last_outcome ? ` · ${stateLabel(d.last_outcome).toLowerCase()}` : "") + (d.last_error_code ? ` · ${d.last_error_code}` : ""),
  },
  { header: "Receipt", secondary: true, render: (d) => d.receipt_reference ?? "—" },
  { header: "Next attempt", render: (d) => (d.next_attempt_at ? <span className="nowrap"><Time iso={d.next_attempt_at} /></span> : "—") },
];
