import { useState } from "react";
import { Link, useParams } from "react-router";
import { getEvent, replayEvent, resolveEvent } from "../api/endpoints";
import type { InboundEventDetail } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { RefreshButton } from "../components/DataTable";
import { fmtBytes, shortId, stateLabel } from "../components/format";
import { PageHeader } from "../components/PageHeader";
import { ReplayAction } from "../components/ReplayAction";
import { ErrorState, Loading } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";

// The server's rules (integrations/service.py): replay needs dead_lettered and a retained
// payload; resolve closes a dead-lettered or processed event without reprocessing it.
function replayReason(e: InboundEventDetail): string {
  if (e.replay_eligible) return "Dead-lettered and the payload is still retained.";
  if (e.state === "dead_lettered") return "The payload is no longer retained, so there is nothing to replay. Resolve it instead.";
  return `Only dead-lettered events can be replayed; this one is ${stateLabel(e.state).toLowerCase()}.`;
}

export function EventDetailPage() {
  const { eventId = "" } = useParams();
  const { can } = useAuth();
  const notify = useToast();
  const ev = useResource(() => getEvent(eventId), [eventId]);
  const resolve = useMutation(resolveEvent);
  const [resolving, setResolving] = useState(false);
  if (ev.state.kind === "loading") return <Loading />;
  if (ev.state.kind === "error")
    return (
      <>
        <PageHeader title="Inbound event" />
        <ErrorState message={ev.state.message} correlationId={ev.state.correlationId} onRetry={ev.refresh} />
      </>
    );
  const e = ev.state.data;
  const resolvable = e.state === "dead_lettered" || e.state === "processed";

  async function confirmResolve(reason: string) {
    const res = await resolve.run(e.id, reason, e.version);
    if (!res.ok) {
      if (res.error?.code === "conflict_stale_version" || res.error?.code === "invalid_transition") ev.refresh();
      return;
    }
    setResolving(false);
    notify("Event resolved", "Closed without reprocessing. The reason is in the audit log.");
    ev.refresh();
  }

  return (
    <>
      <PageHeader
        breadcrumb={[{ label: "Webhook & event explorer", to: "/events" }]}
        title={e.partner_event_id ? `Event ${e.partner_event_id}` : `Unreadable delivery ${shortId(e.id)}`}
        description={
          <>
            From {e.partner_slug}
            {e.event_type && <> · <code>{e.event_type}</code></>}
            {e.business_reference && <> · claim {e.business_reference}</>}
          </>
        }
        actions={<RefreshButton resource={ev} />}
      />
      <DataSourceBanner sources={[ev.state.source]} endpoint="GET /events/{id}" milestone="M08" />
      {ev.refreshError && <div role="alert" className="alert small">Refresh failed: {ev.refreshError}</div>}
      <section className="card">
        <dl className="kv">
          <dt>State</dt>
          <dd><StatusBadge machine="event" value={e.state} /></dd>
          <dt>Answered</dt>
          <dd>HTTP {e.http_status}{e.rejection_reason && <> · {stateLabel(e.rejection_reason)}</>}</dd>
          <dt>Authentication</dt>
          <dd>
            {stateLabel(e.auth_outcome)}
            {e.timestamp_skew_s !== null && <span className="muted"> · timestamp skew {e.timestamp_skew_s}s</span>}
          </dd>
          <dt>Deliveries of this event</dt>
          <dd>
            {e.delivery_count}
            {e.last_delivery_at && <span className="muted"> · last <Time iso={e.last_delivery_at} /></span>}
          </dd>
          {e.duplicate_of_id && (
            <>
              <dt>Duplicate of</dt>
              <dd><Link to={`/events/${e.duplicate_of_id}`}>{shortId(e.duplicate_of_id)}</Link> (the original was answered again; nothing was queued twice)</dd>
            </>
          )}
          <dt>Outcome</dt>
          <dd>{e.normalized_outcome ? stateLabel(e.normalized_outcome) : "—"}</dd>
          <dt>Document</dt>
          <dd>{e.document_id ? <Link to={`/documents/${e.document_id}`}>{shortId(e.document_id)}</Link> : "None"}</dd>
          <dt>Processing attempts</dt>
          <dd>
            {e.attempts}
            {e.last_error_category && <> · last error {e.last_error_category}{e.last_error_code && ` (${e.last_error_code})`}</>}
            {e.replay_count > 0 && <> · replayed {e.replay_count}×</>}
          </dd>
          {e.job && (
            <>
              <dt>Job</dt>
              <dd>
                <StatusBadge machine="attempt" value={e.job.status} /> {e.job.attempts} of {e.job.max_attempts} attempts · next run <Time iso={e.job.run_after} />
              </dd>
            </>
          )}
          <dt>Payload</dt>
          <dd>
            {e.payload_size_bytes !== null ? fmtBytes(e.payload_size_bytes) : "—"}
            {e.payload_sha256 && <> · SHA-256 <code>{e.payload_sha256.slice(0, 16)}…</code></>}
          </dd>
          <dt>Received</dt>
          <dd><Time iso={e.received_at} /></dd>
          <dt>Processed</dt>
          <dd><Time iso={e.processed_at} /></dd>
          <dt>Correlation ID</dt>
          <dd>
            {e.correlation_id ? (
              <Link to={`/audit?correlation_id=${encodeURIComponent(e.correlation_id)}`}><code>{e.correlation_id}</code></Link>
            ) : (
              "—"
            )}
          </dd>
        </dl>
      </section>
      <section className="card" aria-labelledby="ev-history">
        <h2 id="ev-history">State history</h2>
        {e.history.length === 0 ? (
          <p className="muted">No transitions recorded.</p>
        ) : (
          <ol className="timeline">
            {e.history.map((h, i) => (
              <li key={`${h.created_at}-${i}`}>
                <Time iso={h.created_at} /> {h.from_state ?? "∅"} → <strong>{h.to_state}</strong> <span className="muted">({h.cause}, {h.actor_type})</span>
              </li>
            ))}
          </ol>
        )}
        {e.repeat_deliveries.length > 0 && (
          <>
            <h3>Repeat deliveries</h3>
            <ul className="plain-list">
              {e.repeat_deliveries.map((r) => (
                <li key={r.id}>
                  <Link to={`/events/${r.id}`}>{shortId(r.id)}</Link> <StatusBadge machine="event" value={r.state} /> HTTP {r.http_status} · <Time iso={r.received_at} />
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
      <section className="card" aria-labelledby="ev-payload">
        <h2 id="ev-payload">Payload</h2>
        {!e.payload_visible ? (
          <p className="muted">Hidden: viewing payloads needs the events:read_payload permission.</p>
        ) : e.payload ? (
          <>
            <p className="muted small">Viewing the payload is recorded in the audit log.</p>
            <pre className="payload">{JSON.stringify(e.payload, null, 2)}</pre>
          </>
        ) : (
          <p className="muted">
            Not retained.{" "}
            {e.payload_purged_at ? (
              <>Removed by retention on <Time iso={e.payload_purged_at} />; only the hash is kept.</>
            ) : (
              "Rejected deliveries keep only the hash and metadata."
            )}
          </p>
        )}
        {Object.keys(e.delivery_metadata).length > 0 && (
          <details>
            <summary>Delivery metadata</summary>
            <pre className="payload">{JSON.stringify(e.delivery_metadata, null, 2)}</pre>
          </details>
        )}
      </section>
      {can("events:replay") && (
        <section className="card" aria-labelledby="ev-replay">
          <h2 id="ev-replay">Replay or resolve</h2>
          <ReplayAction
            what="Event"
            eligible={e.replay_eligible}
            eligibilityReason={replayReason(e)}
            explanation="The stored event is queued for processing again. Earlier attempts stay in history, and the business-level duplicate checks still apply."
            replay={(reason) => replayEvent(e.id, reason, e.version)}
            doneDetail="Queued for processing again. Watch the state history for the outcome."
            onDone={ev.refresh}
          />
          <p>
            <button type="button" disabled={!resolvable || resolve.pending} onClick={() => { resolve.reset(); setResolving(true); }}>
              Resolve…
            </button>{" "}
            <span className="muted small">
              {resolvable ? "Close this event without processing it again." : "Only dead-lettered or processed events can be resolved."}
            </span>
          </p>
          <ConfirmDialog
            open={resolving}
            title="Resolve this event?"
            confirmLabel="Resolve"
            reason={{ label: "Reason", minLength: 3 }}
            pending={resolve.pending}
            error={resolve.error?.message}
            onConfirm={(r) => void confirmResolve(r)}
            onCancel={() => setResolving(false)}
          >
            <p>The event is marked resolved and is not processed again. Use this after handling it outside IntakeFlow.</p>
          </ConfirmDialog>
        </section>
      )}
    </>
  );
}
