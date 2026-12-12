// Results of the current processing attempt, one block per document instance found
// in the file. The six classification grades are shown as levels, never as a percentage;
// field confidence is shown with its source so a synthetic score is not mistaken for a model's.

import { useResource } from "../hooks/useResource";
import { getClassification, getResults } from "../api/endpoints";
import { GRADE_DECISIONS, type FieldOut, type ResultOut } from "../api/types";
import { fmtConfidence, shortId, stateLabel } from "./format";
import { Empty, ErrorState, Loading } from "./States";
import { StatusBadge } from "./StatusBadge";
import { TableWrap } from "./TableWrap";

export function ExtractionResults({ documentId, refreshKey }: { documentId: string; refreshKey: string }) {
  const results = useResource(() => getResults(documentId), [documentId, refreshKey]);
  const classification = useResource(() => getClassification(documentId), [documentId, refreshKey]);

  if (results.state.kind === "loading") return <Loading />;
  if (results.state.kind === "error") return <ErrorState message={results.state.message} onRetry={results.refresh} />;
  const list = results.state.data;
  return (
    <>
      {list.length === 0 ? (
        <Empty title="No result yet">There is no successful processing attempt for the current version. The attempts below show how far each run got.</Empty>
      ) : (
        list.map((r) => <InstanceResult key={r.id} r={r} />)
      )}
      {classification.state.kind === "loaded" && (
        <details className="classification-run">
          <summary>Classification run</summary>
          <dl className="kv small">
            <dt>Engine</dt>
            <dd><code>{classification.state.data.engine_version}</code></dd>
            <dt>Config hash</dt>
            <dd><code>{classification.state.data.config_hash.slice(0, 12)}…</code></dd>
            <dt>Hold rate</dt>
            <dd>
              {Math.round(classification.state.data.hold_rate * 100)}% of instances held
              {classification.state.data.hold_rate_alarm && <span className="badge badge-fail">Above alarm threshold</span>}
            </dd>
          </dl>
          {(classification.state.data.inventory.anomalies ?? []).length > 0 && (
            <ul className="small">
              {classification.state.data.inventory.anomalies!.map((a, i) => (
                <li key={`${a.code}-${i}`}>
                  <strong>{stateLabel(a.code)}</strong> ({a.severity}, pages {a.pages.join(", ")}): {a.message}
                </li>
              ))}
            </ul>
          )}
        </details>
      )}
      {/* A 404 here means no classification ran yet; the results block already says so. */}
      {classification.state.kind === "error" && classification.state.code !== "not_found" && (
        <p role="alert" className="alert small">Classification details could not be loaded: {classification.state.message}</p>
      )}
    </>
  );
}

function InstanceResult({ r }: { r: ResultOut }) {
  const pages = r.pages.length > 1 ? `pages ${r.pages[0]}–${r.pages[r.pages.length - 1]}` : `page ${r.pages[0]}`;
  return (
    <div className="instance-result">
      <h3>
        {stateLabel(r.document_type)} <span className="muted small">({pages}, instance {r.instance_id})</span>
      </h3>
      <p className="badges">
        <StatusBadge machine="routing" value={r.routing} showMachine />
        <StatusBadge machine="identity" value={r.identity_state} showMachine />
        <StatusBadge machine="completeness" value={r.completeness} showMachine />
      </p>
      <ul className="grades" aria-label="Classification grades">
        {GRADE_DECISIONS.map((g) =>
          r.grades[g] ? (
            <li key={g}>
              {stateLabel(g)}: <StatusBadge machine="grade" value={r.grades[g]!} />
            </li>
          ) : null,
        )}
      </ul>
      {r.hold_reasons.length > 0 && <p className="small">Held because: {r.hold_reasons.map(stateLabel).join(", ")}</p>}
      {r.review_required && <p className="small">Needs review: {r.review_reasons.map(stateLabel).join(", ")}</p>}
      {r.record_findings.length > 0 && (
        <ul className="small">
          {r.record_findings.map((f, i) => (
            <li key={i}>{f.message ?? f.code ?? JSON.stringify(f)}</li>
          ))}
        </ul>
      )}
      {r.fields.length === 0 ? (
        <p className="muted small">No fields extracted{r.schema_version_number === null ? " (no active schema for this type)" : ""}.</p>
      ) : (
        <TableWrap label="Extracted fields table">
          <table>
            <caption className="muted small">
              Extracted with schema version {r.schema_version_number ?? "—"} by <code>{r.extractor_version ?? "unknown extractor"}</code>
              {r.confidence_source && <> · confidence source: {r.confidence_source}</>} · result {shortId(r.id)}
            </caption>
            <thead>
              <tr>
                <th scope="col">Field</th>
                <th scope="col">Value</th>
                <th scope="col">Confidence</th>
                <th scope="col" className="secondary">Page</th>
                <th scope="col">Validation</th>
                <th scope="col" className="secondary">Evidence</th>
              </tr>
            </thead>
            <tbody>
              {r.fields.map((f) => (
                <FieldRow key={f.id} f={f} />
              ))}
            </tbody>
          </table>
        </TableWrap>
      )}
    </div>
  );
}

function display(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}

function FieldRow({ f }: { f: FieldOut }) {
  const normalized = display(f.normalized_value);
  const raw = f.raw_value ?? "";
  return (
    <tr data-review={f.review_required || undefined}>
      <th scope="row">{stateLabel(f.name)}</th>
      <td>
        {normalized}
        {raw && raw !== normalized && <div className="muted small">as read: {raw}</div>}
      </td>
      <td>{fmtConfidence(f.confidence)}</td>
      <td className="secondary">{f.page ?? "—"}</td>
      <td>
        <StatusBadge machine="field" value={f.validation_status} />
        {f.review_required && <span className="badge badge-warn">Review</span>}
        {f.validation_messages.map((m, i) => (
          <div key={i} className="muted small">{m.message ?? m.code}</div>
        ))}
        {f.review_reasons.length > 0 && <div className="muted small">{f.review_reasons.map(stateLabel).join(", ")}</div>}
      </td>
      <td className="secondary small">{f.source_text ? <q>{f.source_text}</q> : <span className="muted">{f.method}</span>}</td>
    </tr>
  );
}
