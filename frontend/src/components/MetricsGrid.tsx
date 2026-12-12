import type { OperationsMetrics } from "../api/types";
import { metricTiles } from "./metricTiles";
import { Time } from "./Time";

/** Numbers come straight from /operations/metrics; each tile states how it is calculated. */
export function MetricsGrid({ report, only }: { report: OperationsMetrics; only?: string[] }) {
  const tiles = metricTiles(report).filter((t) => !only || only.includes(t.key));
  return (
    <>
      <dl className="metrics">
        {tiles.map((t) => (
          <div key={t.key} className="metric">
            <dt>{t.label}</dt>
            <dd className="metric-value">{t.value}</dd>
            <dd className="muted small">{t.definition}</dd>
          </div>
        ))}
      </dl>
      <p className="muted small">
        Window {report.window}: <Time iso={report.since} /> to <Time iso={report.until} />. Counts marked "not windowed" are the current state.
      </p>
    </>
  );
}
