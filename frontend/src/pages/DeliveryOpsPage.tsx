import { useCursorPager } from "../hooks/useCursorPager";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { getMetrics, listDeliveries, listFindings, listReconciliationRuns, startReconciliation } from "../api/endpoints";
import { FINDING_KINDS, type DeliveryOpState, type OperationsMetrics, type ReconciliationRun } from "../api/types";
import { deliveryColumns } from "./columns";
import { useAuth } from "../auth/AuthContext";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { DataTable, FilterBar, RefreshButton } from "../components/DataTable";
import { MetricsGrid } from "../components/MetricsGrid";
import { AlertsPanel, EvaluationPanel, UsagePanel, WorkflowPanel } from "../components/ObservabilityPanels";
import { DELIVERY_TILES, fmtMs } from "../components/metricTiles";
import { PageHeader } from "../components/PageHeader";
import { Empty, ErrorState, Loading } from "../components/States";
import { shortId, stateLabel } from "../components/format";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useFilters } from "../hooks/useFilters";
import { useMutation } from "../hooks/useMutation";
import { usePolling } from "../hooks/usePolling";
import { useResource } from "../hooks/useResource";
import { useUserNames } from "../hooks/useUserNames";
import { TableWrap } from "../components/TableWrap";

const STATES: DeliveryOpState[] = ["ready", "in_flight", "retry_scheduled", "delivered", "dead_lettered", "cancelled", "reconciled"];
const WINDOWS = ["1h", "24h", "7d"];

export function DeliveryOpsPage() {
  const { can } = useAuth();
  const [window, setWindow] = useState("24h");
  const metrics = useResource(() => getMetrics(window), [window]);
  const filters = useFilters(["state", "document_id"]);
  const pager = useCursorPager(filters.key);
  const deliveries = useResource(() => listDeliveries({ ...filters.values, cursor: pager.cursor, limit: 25 }), [filters.key, pager.cursor]);
  return (
    <>
      <PageHeader
        title="Delivery operations"
        description="Outbound delivery of approved claims to partner systems, with retry, dead-letter and reconciliation state."
        actions={<RefreshButton resource={deliveries} />}
      />
      <section className="card" aria-labelledby="do-metrics">
        <div className="card-header">
          <h2 id="do-metrics">Health</h2>
          <RefreshButton resource={metrics} />
          <label className="inline-label">
            Window{" "}
            <select value={window} onChange={(e) => setWindow(e.target.value)}>
              {WINDOWS.map((w) => (
                <option key={w} value={w}>
                  {w}
                </option>
              ))}
            </select>
          </label>
        </div>
        <DataSourceBanner sources={[metrics.state.kind === "loaded" ? metrics.state.source : undefined]} endpoint="GET /operations/metrics" milestone="M11" />
        {metrics.refreshError && <div role="alert" className="alert small">Refresh failed: {metrics.refreshError}</div>}
        {metrics.state.kind === "loading" && <Loading />}
        {metrics.state.kind === "error" && <ErrorState message={metrics.state.message} correlationId={metrics.state.correlationId} onRetry={metrics.refresh} />}
        {metrics.state.kind === "loaded" && (
          <>
            <AlertsPanel alerts={metrics.state.data.alerts} />
            <MetricsGrid report={metrics.state.data} only={DELIVERY_TILES} />
            <HealthDetail m={metrics.state.data} />
          </>
        )}
      </section>
      {metrics.state.kind === "loaded" && (
        <>
          <section className="card" aria-labelledby="do-workflow">
            <h2 id="do-workflow">Workflow ({metrics.state.data.window})</h2>
            <WorkflowPanel m={metrics.state.data} />
          </section>
          <section className="card" aria-labelledby="do-usage">
            <h2 id="do-usage">Provider usage and cost ({metrics.state.data.window})</h2>
            <UsagePanel m={metrics.state.data} />
          </section>
          <section className="card" aria-labelledby="do-eval">
            <h2 id="do-eval">Offline evaluation</h2>
            <EvaluationPanel m={metrics.state.data} />
          </section>
        </>
      )}
      <section className="card" aria-labelledby="do-list">
        <h2 id="do-list">Delivery operations</h2>
        <DataSourceBanner sources={[deliveries.state.kind === "loaded" ? deliveries.state.source : undefined]} endpoint="GET /deliveries" milestone="M09" />
        <FilterBar
          values={filters.values}
          onApply={filters.apply}
          fields={[
            { name: "state", label: "State", type: "select", options: STATES.map((s) => ({ value: s, label: stateLabel(s) })) },
            { name: "document_id", label: "Document ID", type: "text" },
          ]}
        />
        <DataTable caption="Delivery operations" resource={deliveries} columns={deliveryColumns} rowKey={(d) => d.id} pager={pager} emptyTitle="No deliveries match" />
      </section>
      <Reconciliation canRun={can("operations:reconcile")} />
    </>
  );
}

const pct = (v: number | null) => (v === null ? "No data" : `${(v * 100).toFixed(1)}%`);
const entries = (r: Record<string, number>) => Object.entries(r).sort((a, b) => b[1] - a[1]);

function CountList({ title, counts }: { title: string; counts: Record<string, number> }) {
  const rows = entries(counts);
  return (
    <div>
      <h4>{title}</h4>
      {rows.length === 0 ? (
        <p className="muted small">None</p>
      ) : (
        <ul className="plain-list small">
          {rows.map(([k, n]) => (
            <li key={k}>
              {stateLabel(k)}: {n}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Queues, partners, latency, error categories and retries, each with the server's definition. */
function HealthDetail({ m }: { m: OperationsMetrics }) {
  const latency = [
    ["Delivery attempt", m.latency_ms.delivery_attempt],
    ["Approval to delivery", m.latency_ms.approval_to_delivery],
    ["Upload to delivery", m.latency_ms.end_to_end],
  ] as const;
  const retries = Object.entries(m.retry_distribution.histogram).sort((a, b) => Number(a[0]) - Number(b[0]));
  return (
    <>
      <h3>Partners</h3>
      <p className="muted small">{m.partners.definition}</p>
      <TableWrap label="Partner health table">
        <table>
          <caption className="sr-only">Partner health</caption>
          <thead>
            <tr>
              <th scope="col">Partner</th>
              <th scope="col">Attempts</th>
              <th scope="col">Success</th>
              <th scope="col">HTTP 429</th>
              <th scope="col">HTTP 5xx</th>
              <th scope="col">No response</th>
              <th scope="col">Availability</th>
            </tr>
          </thead>
          <tbody>
            {m.partners.items.map((p) => (
              <tr key={p.partner}>
                <td>{p.partner}</td>
                <td>{p.attempts}</td>
                <td>{p.success}</td>
                <td>{p.http_429}</td>
                <td>{p.http_5xx}</td>
                <td>{p.no_response}</td>
                <td>{pct(p.availability)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableWrap>
      <h3>Queues</h3>
      <p className="muted small">{m.queues.definition}</p>
      <TableWrap label="Queues table">
        <table>
          <caption className="sr-only">Queues</caption>
          <thead>
            <tr>
              <th scope="col">Queue</th>
              <th scope="col">Due now</th>
              <th scope="col">Oldest due</th>
              <th scope="col">Leased</th>
            </tr>
          </thead>
          <tbody>
            {m.queues.due.map((q) => (
              <tr key={q.queue}>
                <td>{q.queue === "delivery_operations" ? "delivery (operations)" : q.queue}</td>
                <td>{q.due}</td>
                <td>{q.oldest_due_age_s === null ? "—" : `${q.oldest_due_age_s.toFixed(1)} s`}</td>
                <td>{m.queues.leased[q.queue] ?? 0}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableWrap>
      <p className="muted small">Jobs scheduled for later: {m.queues.scheduled_later}. Queues with nothing due are not listed.</p>
      <h3>Latency</h3>
      <TableWrap label="Latency table">
        <table>
          <caption className="sr-only">Latency</caption>
          <thead>
            <tr>
              <th scope="col">Measure</th>
              <th scope="col">p50</th>
              <th scope="col">p95</th>
              <th scope="col">Samples</th>
              <th scope="col" className="secondary">Definition</th>
            </tr>
          </thead>
          <tbody>
            {latency.map(([label, l]) => (
              <tr key={label}>
                <td>{label}</td>
                <td className="nowrap">{fmtMs(l.p50)}</td>
                <td className="nowrap">{fmtMs(l.p95)}</td>
                <td>{l.samples}</td>
                <td className="secondary small">{l.definition}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableWrap>
      <h3>Errors and retries</h3>
      <p className="muted small">{m.error_categories.definition}</p>
      <div className="grid-3">
        <CountList title="Delivery" counts={m.error_categories.delivery} />
        <CountList title="Processing" counts={m.error_categories.processing} />
        <CountList title="Inbound" counts={m.error_categories.inbound} />
      </div>
      <p className="muted small">{m.retry_distribution.definition}</p>
      {retries.length === 0 ? (
        <p className="muted small">No finished operations in this window.</p>
      ) : (
        <ul className="plain-list small" aria-label="Retry distribution">
          {retries.map(([attempts, ops]) => (
            <li key={attempts}>
              {attempts} attempt{attempts === "1" ? "" : "s"}: {ops} operation{ops === 1 ? "" : "s"}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

const ACTIVE = ["queued", "running"];
const STAT_LABELS: [string, string][] = [
  ["findings", "findings"],
  ["new_findings", "new"],
  ["cleared_findings", "cleared"],
  ["reconciled_operations", "operations reconciled"],
  ["receipt_lookups", "receipt lookups"],
  ["approved_documents_checked", "approved documents checked"],
];

function RunSummary({ run }: { run: ReconciliationRun }) {
  const s = run.stats;
  if (run.status === "failed") return <>Failed{typeof s.error_type === "string" && <> ({s.error_type})</>}. The next run is not blocked.</>;
  if (run.status !== "completed") return <>{run.status === "queued" ? "Waiting for the worker." : "Running."}</>;
  const parts = STAT_LABELS.filter(([k]) => typeof s[k] === "number").map(([k, label]) => `${s[k] as number} ${label}`);
  return (
    <>
      {parts.join(", ")}
      {s.receipts === "unavailable" && <strong> · Partner receipts could not be checked; receipt findings stay open.</strong>}
    </>
  );
}

function Reconciliation({ canRun }: { canRun: boolean }) {
  const notify = useToast();
  const userName = useUserNames();
  const runs = useResource(() => listReconciliationRuns(5), []);
  const [findingFilter, setFindingFilter] = useState<Record<string, string>>({});
  const findings = useResource(() => listFindings({ ...findingFilter, limit: 100 }), [JSON.stringify(findingFilter)]);
  const start = useMutation(startReconciliation);
  const [open, setOpen] = useState(false);

  const items = runs.state.kind === "loaded" ? runs.state.data.items : [];
  const latest = items[0];
  const active = latest !== undefined && ACTIVE.includes(latest.status);
  usePolling(runs.refresh, active, 1500);
  // When a run we watched settles, reload the findings it updated.
  const wasActive = useRef(false);
  const refreshFindings = findings.refresh;
  useEffect(() => {
    if (wasActive.current && !active) refreshFindings();
    wasActive.current = active;
  }, [active, refreshFindings]);

  const actor = (t: string) => (t.startsWith("user:") ? userName(t.slice(5)) : stateLabel(t.split(":")[0]));

  async function confirm() {
    const res = await start.run();
    if (!res.ok) {
      if (res.error?.code === "reconciliation_running") {
        setOpen(false);
        notify("A run is already in progress", "Showing that run instead of starting another.");
        runs.refresh();
      }
      return;
    }
    setOpen(false);
    notify("Reconciliation run queued", "The worker runs it in the background. This section updates when it finishes.");
    runs.refresh();
  }

  return (
    <section className="card" aria-labelledby="do-recon">
      <div className="card-header">
        <h2 id="do-recon">Reconciliation</h2>
        {canRun && (
          <button
            type="button"
            disabled={active}
            onClick={() => {
              start.reset();
              setOpen(true);
            }}
          >
            Run reconciliation…
          </button>
        )}
      </div>
      <DataSourceBanner sources={[runs.state.kind === "loaded" ? runs.state.source : undefined]} endpoint="GET /operations/reconciliation/runs" milestone="M11" />
      <p className="muted small">
        Compares approved records, outbox messages, delivery operations, jobs and partner receipts. It never sends a delivery. The only automatic change is marking a
        delivered operation reconciled when the partner holds a receipt under its own idempotency key.
      </p>
      {runs.state.kind === "loading" && <Loading />}
      {runs.state.kind === "error" && <ErrorState message={runs.state.message} correlationId={runs.state.correlationId} onRetry={runs.refresh} />}
      {runs.state.kind === "loaded" && !latest && <Empty title="No reconciliation runs yet" />}
      {latest && (
        <>
          <p aria-live="polite">
            Latest run <StatusBadge machine="run" value={latest.status} /> started <Time iso={latest.started_at} /> by {actor(latest.triggered_by)}
            {latest.finished_at && (
              <>
                , finished <Time iso={latest.finished_at} />
              </>
            )}
            . <RunSummary run={latest} />
          </p>
          {items.length > 1 && (
            <details>
              <summary>Earlier runs</summary>
              <ul className="plain-list small">
                {items.slice(1).map((r) => (
                  <li key={r.id}>
                    <Time iso={r.started_at} /> <StatusBadge machine="run" value={r.status} /> by {actor(r.triggered_by)} · <RunSummary run={r} />
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
      <h3>Findings</h3>
      <FilterBar
        values={findingFilter}
        onApply={setFindingFilter}
        fields={[
          // Without the parameter the API returns open findings; "all" lists every resolution.
          { name: "resolution", label: "Resolution", type: "select", anyLabel: "Open", options: ["cleared", "auto_resolved", "all"].map((r) => ({ value: r, label: r === "all" ? "All resolutions" : stateLabel(r) })) },
          { name: "kind", label: "Kind", type: "select", options: FINDING_KINDS.map((k) => ({ value: k, label: stateLabel(k) })) },
          { name: "document_id", label: "Finding document ID", type: "text" },
        ]}
      />
      {findings.state.kind === "loading" && <Loading />}
      {findings.state.kind === "error" && <ErrorState message={findings.state.message} correlationId={findings.state.correlationId} onRetry={findings.refresh} />}
      {findings.state.kind === "loaded" &&
        (findings.state.data.items.length === 0 ? (
          <Empty title={!findingFilter.resolution && !findingFilter.kind && !findingFilter.document_id ? "No open findings" : "No findings match"} />
        ) : (
          <TableWrap label="Reconciliation findings table">
            <table>
              <caption className="sr-only">Reconciliation findings</caption>
              <thead>
                <tr>
                  <th scope="col">Finding</th>
                  <th scope="col">Entity</th>
                  <th scope="col">Recommended action</th>
                  <th scope="col" className="secondary">Evidence</th>
                  <th scope="col">Seen</th>
                  <th scope="col">Resolution</th>
                </tr>
              </thead>
              <tbody>
                {findings.state.data.items.map((f) => (
                  <tr key={f.id}>
                    <td>
                      {stateLabel(f.kind)}
                      <br />
                      <StatusBadge machine="severity" value={f.severity} />
                    </td>
                    <td>
                      {f.entity_type === "delivery_operation" ? (
                        <Link to={`/deliveries/${f.entity_id}`}>Delivery {shortId(f.entity_id)}</Link>
                      ) : f.entity_type === "document" ? (
                        <Link to={`/documents/${f.entity_id}`}>Document {shortId(f.entity_id)}</Link>
                      ) : (
                        <>
                          {stateLabel(f.entity_type)} {shortId(f.entity_id)}
                        </>
                      )}
                      {f.document_id && f.entity_type !== "document" && (
                        <div className="small">
                          <Link to={`/documents/${f.document_id}`}>Document {shortId(f.document_id)}</Link>
                        </div>
                      )}
                    </td>
                    <td className="small">{f.recommended_action}</td>
                    <td className="secondary small">
                      <code>{JSON.stringify(f.evidence)}</code>
                    </td>
                    <td className="small">
                      {f.seen_count}× · first <Time iso={f.first_seen_at} /> · last <Time iso={f.last_seen_at} />
                    </td>
                    <td>
                      <StatusBadge machine="finding" value={f.resolution} />
                      {f.resolved_at && (
                        <div className="small muted">
                          <Time iso={f.resolved_at} />
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
        ))}
      <ConfirmDialog
        open={open}
        title="Run reconciliation now?"
        confirmLabel="Start run"
        pending={start.pending}
        error={start.error?.message}
        onConfirm={() => void confirm()}
        onCancel={() => setOpen(false)}
      >
        <p>The run is queued for the worker and is safe to repeat: a rerun updates existing findings instead of adding new ones, and never sends a delivery.</p>
      </ConfirmDialog>
    </section>
  );
}
