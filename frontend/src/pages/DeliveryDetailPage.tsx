import { Link, useParams } from "react-router";
import { getDelivery, replayDelivery } from "../api/endpoints";
import type { DeliveryHistoryEntry } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { RefreshButton } from "../components/DataTable";
import { fmtDuration, shortId, stateLabel } from "../components/format";
import { PageHeader } from "../components/PageHeader";
import { ReplayAction } from "../components/ReplayAction";
import { ErrorState, Loading } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { usePolling } from "../hooks/usePolling";
import { useResource } from "../hooks/useResource";
import { useUserNames } from "../hooks/useUserNames";
import { IN_PROGRESS } from "./columns";
import { TableWrap } from "../components/TableWrap";

export function DeliveryDetailPage() {
  const { deliveryId = "" } = useParams();
  const { can } = useAuth();
  const del = useResource(() => getDelivery(deliveryId), [deliveryId]);
  const canAudit = can("audit:read");
  const userName = useUserNames();
  const watching = del.state.kind === "loaded" && IN_PROGRESS.includes(del.state.data.operation.state);
  usePolling(del.refresh, watching);

  if (del.state.kind === "loading") return <Loading />;
  if (del.state.kind === "error")
    return (
      <>
        <PageHeader title="Delivery" />
        <ErrorState message={del.state.message} correlationId={del.state.correlationId} onRetry={del.refresh} />
      </>
    );
  const { operation: d, attempts, replay, payload, receipt, history, redacted_fields } = del.state.data;
  return (
    <>
      <PageHeader
        title={`Delivery to ${d.partner_slug}`}
        breadcrumb={[{ label: "Delivery operations", to: "/deliveries" }]}
        description={
          <>
            For document <Link to={`/documents/${d.document_id}`}>{shortId(d.document_id)}</Link> · {d.operation_kind}
          </>
        }
        actions={<RefreshButton resource={del} />}
      />
      <DataSourceBanner sources={[del.state.source]} endpoint="GET /deliveries/{id}" milestone="M09" />
      {del.refreshError && <div role="alert" className="alert small">Refresh failed: {del.refreshError}</div>}
      {watching && (
        <p className="notice" role="status">
          The worker is still handling this delivery. This page refreshes every 2 seconds until it settles.
        </p>
      )}
      {d.state === "cancelled" && (
        <p className="notice" role="status">
          {cancelCause(history) === "superseded_by_new_approval"
            ? "Cancelled: the claim was approved again before the partner could have received this delivery, so the newer approval replaced it. It will not be sent."
            : "Cancelled: this delivery will not be sent."}
        </p>
      )}
      <section className="card">
        <dl className="kv">
          <dt>State</dt>
          <dd><StatusBadge machine="delivery" value={d.state} /></dd>
          <dt>Attempts</dt>
          <dd>
            {d.attempts} of max {d.max_attempts}, retry window {fmtDuration(d.max_age_s)}
            {d.replay_count > 0 && <> · replayed {d.replay_count}×</>}
          </dd>
          <dt>First attempt</dt>
          <dd><Time iso={d.first_attempt_at} /></dd>
          <dt>Next attempt</dt>
          <dd>{d.next_attempt_at ? <Time iso={d.next_attempt_at} /> : "None scheduled"}</dd>
          <dt>Last result</dt>
          <dd>
            {d.last_status_code ? `HTTP ${d.last_status_code}` : "—"}
            {d.last_outcome && <> · <StatusBadge machine="outcome" value={d.last_outcome} /></>}
            {d.last_error_code && <> · {d.last_error_code}</>}
          </dd>
          <dt>Receipt</dt>
          <dd>{d.receipt_reference ?? "None yet"}</dd>
          {d.delivered_at && (
            <>
              <dt>Delivered</dt>
              <dd><Time iso={d.delivered_at} /></dd>
            </>
          )}
          {d.dead_lettered_at && (
            <>
              <dt>Dead-lettered</dt>
              <dd><Time iso={d.dead_lettered_at} /></dd>
            </>
          )}
          <dt>Idempotency key</dt>
          <dd>
            <code>{d.idempotency_key.slice(0, 12)}…</code> <span className="muted small">(same key on every retry and replay of this operation)</span>
          </dd>
          <dt>Correlation ID</dt>
          <dd>
            {d.correlation_id ? (
              <Link to={`/audit?correlation_id=${encodeURIComponent(d.correlation_id)}`}><code>{d.correlation_id}</code></Link>
            ) : (
              "—"
            )}
          </dd>
        </dl>
      </section>
      <section className="card" aria-labelledby="dl-attempts">
        <h2 id="dl-attempts">Attempt history</h2>
        {attempts.length === 0 ? (
          <p className="muted">No attempts yet.</p>
        ) : (
          <TableWrap label="Delivery attempts table">
            <table>
              <caption className="sr-only">Delivery attempts</caption>
              <thead>
                <tr>
                  <th scope="col">#</th>
                  <th scope="col">Started</th>
                  <th scope="col">Outcome</th>
                  <th scope="col">HTTP</th>
                  <th scope="col" className="secondary">Request sent</th>
                  <th scope="col" className="secondary">Latency</th>
                  <th scope="col">Error</th>
                  <th scope="col" className="secondary">Response (redacted)</th>
                </tr>
              </thead>
              <tbody>
                {attempts.map((a) => (
                  <tr key={a.attempt_number}>
                    <td>{a.attempt_number}</td>
                    <td className="nowrap"><Time iso={a.started_at} /></td>
                    <td>
                      <StatusBadge machine="outcome" value={a.outcome} />
                      {a.retry_after_s !== null && <span className="muted small"> Retry-After {a.retry_after_s}s</span>}
                    </td>
                    <td>{a.status_code ?? "—"}</td>
                    <td className="secondary">{a.request_sent ? "Yes" : "No"}</td>
                    <td className="secondary">{a.latency_ms !== null ? `${a.latency_ms} ms` : "—"}</td>
                    <td>
                      {a.error_category ?? "—"}
                      {a.error_code && <div className="muted small">{a.error_code}</div>}
                    </td>
                    <td className="secondary small"><code>{a.response_excerpt ?? ""}</code></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
        )}
        <p className="muted small">
          An <strong>unknown</strong> outcome means the partner may have committed the claim before the response was lost. The retry reuses the same
          idempotency key, so the partner returns the original receipt instead of creating a second claim.
        </p>
      </section>
      {can("deliveries:replay") && (
        <section className="card" aria-labelledby="dl-replay">
          <h2 id="dl-replay">Replay</h2>
          <ReplayAction
            what="Delivery"
            eligible={replay.eligible}
            eligibilityReason={replay.eligible ? "Dead-lettered, and the document is still approved." : (replay.reason ?? "Not eligible.")}
            explanation="The server re-checks that the document is still approved, keeps every earlier attempt, and re-sends with the same idempotency key, so the partner cannot record a duplicate claim."
            replay={(reason, key) => replayDelivery(d.id, reason, key)}
            onDone={del.refresh}
          />
        </section>
      )}
      <section className="card" aria-labelledby="dl-payload">
        <h2 id="dl-payload">What was sent</h2>
        <p className="muted small">The approved record only: normalized values after review, never document text.</p>
        {redacted_fields.length > 0 && (
          <p className="muted small">
            Masked here for privacy: <code>{redacted_fields.join(", ")}</code>. The partner received the real values.
          </p>
        )}
        {payload ? <pre className="payload">{JSON.stringify(payload, null, 2)}</pre> : <p className="muted">No payload recorded.</p>}
        {receipt && (
          <details>
            <summary>Partner receipt</summary>
            <pre className="payload">{JSON.stringify(receipt, null, 2)}</pre>
          </details>
        )}
      </section>
      <section className="card" aria-labelledby="dl-history">
        <h2 id="dl-history">History and operator actions</h2>
        {history.length === 0 ? (
          <p className="muted">No history recorded.</p>
        ) : (
          <ol className="timeline">
            {history.map((h, i) => (
              <li key={`${h.at}-${i}`}>
                <Time iso={h.at} />{" "}
                {h.kind === "transition" ? (
                  <>
                    {h.from_state ? stateLabel(h.from_state) : "∅"} → <strong>{stateLabel(h.to_state)}</strong>
                    {h.cause && <span className="muted"> ({stateLabel(h.cause)})</span>}
                  </>
                ) : (
                  <>
                    <strong>{h.action}</strong> <StatusBadge machine="outcome" value={h.outcome} />
                    {h.reason_code && <span className="muted"> · {h.reason_code}</span>}
                  </>
                )}{" "}
                <span className="muted small">
                  by {h.actor_type === "user" ? userName(h.actor_id) : h.actor_id ?? stateLabel(h.actor_type)}
                </span>
                {h.correlation_id && (
                  <span className="muted small">
                    {" "}· <code>{h.correlation_id}</code>
                  </span>
                )}
              </li>
            ))}
          </ol>
        )}
        {canAudit && (
          <p className="small">
            <Link to={`/audit?entity_type=delivery_operation&entity_id=${encodeURIComponent(d.id)}`}>Full audit log for this delivery →</Link>
          </p>
        )}
      </section>
    </>
  );
}

/** The cause of the latest transition into cancelled, from the delivery's own history. */
function cancelCause(history: DeliveryHistoryEntry[]): string | null {
  const last = [...history].reverse().find((h) => h.kind === "transition" && h.to_state === "cancelled");
  return last && last.kind === "transition" ? last.cause : null;
}
