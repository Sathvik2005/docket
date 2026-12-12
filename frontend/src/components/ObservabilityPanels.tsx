// M12 sections of /operations/metrics: alerts, workflow rates, provider usage and cost,
// and offline evaluation. Every number is shown with the server's definition.

import type { Alert, EvaluationRun, OperationsMetrics, Percentiles, RateMetric, UsageKind } from "../api/types";
import { stateLabel } from "./format";
import { fmtMs } from "./metricTiles";
import { Time } from "./Time";
import { TableWrap } from "./TableWrap";

const pct = (v: number | null) => (v === null ? "No data" : `${(v * 100).toFixed(1)}%`);

// Ratio alerts compare a 0..1 rate; names ending in _s are seconds; the rest are counts.
const RATIO_ALERTS = new Set(["partner_availability", "processing_completion_rate"]);
function fmtAlertNumber(name: string, v: number | null): string {
  if (v === null) return "No data";
  if (RATIO_ALERTS.has(name)) return pct(v);
  if (name.endsWith("_s")) return `${v.toLocaleString()} s`;
  return v.toLocaleString();
}

/** Alerts are evaluated when metrics are read; nothing pages anyone (M12). Firing ones come first. */
export function AlertsPanel({ alerts, compact = false }: { alerts: Alert[]; compact?: boolean }) {
  const firing = alerts.filter((a) => a.firing);
  const shown = compact ? firing : [...firing, ...alerts.filter((a) => !a.firing)];
  return (
    <div aria-label="Alerts" role="region">
      <p className={firing.length ? "alert small" : "muted small"} role={firing.length ? "status" : undefined}>
        {firing.length === 0 ? `No alerts firing (${alerts.length} checked).` : `${firing.length} of ${alerts.length} alerts firing.`} Alerts are checked when this page
        loads; they do not notify anyone.
      </p>
      {shown.length > 0 && (
        <TableWrap label="Alerts table">
          <table>
            <caption className="sr-only">Alerts</caption>
            <thead>
              <tr>
                <th scope="col">Alert</th>
                <th scope="col">State</th>
                <th scope="col">Value</th>
                <th scope="col">Threshold</th>
                <th scope="col" className="secondary">Definition</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((a) => (
                <tr key={a.name}>
                  <td>{stateLabel(a.name)}</td>
                  <td>
                    <span className={`badge badge-${a.firing ? "fail" : "ok"}`}>{a.firing ? "Firing" : "OK"}</span>
                  </td>
                  <td>{fmtAlertNumber(a.name, a.value)}</td>
                  <td>{fmtAlertNumber(a.name, a.threshold)}</td>
                  <td className="secondary small">{a.definition}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableWrap>
      )}
    </div>
  );
}

const RATES: [keyof OperationsMetrics["workflow"], string][] = [
  ["upload_acceptance_rate", "Upload acceptance"],
  ["processing_completion_rate", "Processing completion"],
  ["validation_failure_rate", "Validation failure"],
  ["human_review_rate", "Human review"],
  ["delivery_success_rate", "Delivery success"],
  ["retry_recovery_rate", "Retry recovery"],
  ["dead_letter_rate", "Dead-letter rate"],
];

const fmtP = (p: Percentiles, v: number | null) => (v === null ? "No data" : p.unit === "ms" ? fmtMs(v) : `${v.toFixed(1)} ${p.unit}`);

export function WorkflowPanel({ m }: { m: OperationsMetrics }) {
  const w = m.workflow;
  const latencies: [string, Percentiles][] = [
    ["Review turnaround", w.review_turnaround_s],
    ["Queue wait", w.queue_wait_ms],
    ["Partner response latency", w.partner_response_latency_ms],
  ];
  const failures = Object.entries(w.provider_failures.by_error_code);
  return (
    <>
      <dl className="metrics">
        {RATES.map(([key, label]) => {
          const r = w[key] as RateMetric;
          return (
            <div key={key} className="metric">
              <dt>{label}</dt>
              <dd className="metric-value">{pct(r.value)}</dd>
              <dd className="small">
                {r.numerator} of {r.denominator}
              </dd>
              <dd className="muted small">{r.definition}</dd>
            </div>
          );
        })}
        <div className="metric">
          <dt>Open review tasks</dt>
          <dd className="metric-value">{w.open_review_tasks.value ?? "No data"}</dd>
          <dd className="muted small">{w.open_review_tasks.definition}</dd>
        </div>
      </dl>
      <TableWrap label="Workflow timings table">
        <table>
          <caption className="sr-only">Workflow timings</caption>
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
            {latencies.map(([label, p]) => (
              <tr key={label}>
                <td>{label}</td>
                <td className="nowrap">{fmtP(p, p.p50)}</td>
                <td className="nowrap">{fmtP(p, p.p95)}</td>
                <td>{p.samples}</td>
                <td className="secondary small">{p.definition}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableWrap>
      <h3>Provider failures</h3>
      <p className="muted small">{w.provider_failures.definition}</p>
      {failures.length === 0 ? (
        <p className="small">No failed processing attempts in this window.</p>
      ) : (
        <ul className="plain-list small" aria-label="Provider failures">
          {failures.map(([code, n]) => (
            <li key={code}>
              <code>{code}</code>: {n}
            </li>
          ))}
          <li>Timeouts: {w.provider_failures.timeouts}</li>
        </ul>
      )}
    </>
  );
}

const KIND_TEXT: Record<UsageKind, { title: string; note: string }> = {
  actual: { title: "Actual (provider-reported)", note: "Units the provider reported. Cost is still our estimate from the pricing file, not the provider's invoice." },
  estimated: { title: "Estimated", note: "A hosted provider reported nothing, so units and tokens (characters ÷ 4) are our estimates." },
  synthetic: { title: "Synthetic (local, no bill)", note: "Local deterministic providers. There is no bill; the cost shown is from the local pricing file." },
};

/** The three kinds are shown separately and never added together (M12). */
export function UsagePanel({ m }: { m: OperationsMetrics }) {
  return (
    <>
      <p className="muted small">{m.usage.definition}</p>
      {(["actual", "estimated", "synthetic"] as UsageKind[]).map((kind) => {
        const rows = m.usage.by_kind[kind] ?? [];
        return (
          <div key={kind}>
            <h3>{KIND_TEXT[kind].title}</h3>
            <p className="muted small">{KIND_TEXT[kind].note}</p>
            {rows.length === 0 ? (
              <p className="small">No {kind} usage in this window.</p>
            ) : (
              <TableWrap label={`${KIND_TEXT[kind].title} usage table`}>
                <table>
                  <caption className="sr-only">{`${KIND_TEXT[kind].title} usage`}</caption>
                  <thead>
                    <tr>
                      <th scope="col">Provider</th>
                      <th scope="col">Records</th>
                      <th scope="col">Estimated input tokens</th>
                      <th scope="col">Estimated cost</th>
                      <th scope="col">Pricing version</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.provider}>
                        <td>{r.provider}</td>
                        <td>{r.records}</td>
                        <td>{r.estimated_input_tokens.toLocaleString()}</td>
                        <td>{r.estimated_cost === null ? "No pricing" : `${r.estimated_cost} ${r.currency}${kind === "synthetic" ? " (local, no bill)" : " (estimate)"}`}</td>
                        <td>{r.pricing_version ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableWrap>
            )}
          </div>
        );
      })}
    </>
  );
}

function fmtEvalValue(v: unknown): string {
  if (typeof v === "number") return v.toLocaleString();
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    if (typeof o.value === "number") {
      const num = o.num ?? o.numerator;
      const den = o.den ?? o.denominator;
      return `${pct(o.value)}${num !== undefined && den !== undefined ? ` (${String(num)} of ${String(den)})` : ""}`;
    }
    return Object.entries(o)
      .map(([k, x]) => `${k} ${String(x)}`)
      .join(", ");
  }
  return String(v);
}

function EvaluationCard({ title, run }: { title: string; run: EvaluationRun | null }) {
  return (
    <div>
      <h3>{title}</h3>
      {!run ? (
        <p className="small">No evaluation run stored yet. Run <code>python -m intakeflow.evaluation run</code>.</p>
      ) : (
        <>
          <p className="notice small" role="note" aria-label={`${title} disclaimer`}>
            {run.disclaimer}
          </p>
          <p className="small muted">
            Dataset <code>{run.dataset}</code> {run.dataset_version} · system <code>{run.system_version}</code> · run <Time iso={run.created_at} />
          </p>
          <dl className="kv small">
            {Object.entries(run.metrics).map(([k, v]) => (
              <div key={k} style={{ display: "contents" }}>
                <dt>{stateLabel(k)}</dt>
                <dd>{fmtEvalValue(v)}</dd>
              </div>
            ))}
          </dl>
        </>
      )}
    </div>
  );
}

export function EvaluationPanel({ m }: { m: OperationsMetrics }) {
  return (
    <>
      <p className="muted small">{m.evaluation.definition}</p>
      <div className="grid-2">
        <EvaluationCard title="Classification (scenario dataset)" run={m.evaluation.classification} />
        <EvaluationCard title="Field extraction and validation" run={m.evaluation.fields} />
      </div>
    </>
  );
}
