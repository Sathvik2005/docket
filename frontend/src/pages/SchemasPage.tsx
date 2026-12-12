import { useId, useState, type FormEvent } from "react";
import { Field } from "../components/Field";
import { activateSchemaVersion, createSchemaDraft, dryRunSchema, getSchemaVersion, listSchemas, updateSchemaDraft } from "../api/endpoints";
import type { DryRunResult, SchemaSpec, SchemaSummary, SchemaVersionOut } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { RefreshButton } from "../components/DataTable";
import { stateLabel } from "../components/format";
import { PageHeader } from "../components/PageHeader";
import { Empty, ErrorState, InlineError, Loading } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";
import { TableWrap } from "../components/TableWrap";

export function SchemasPage() {
  const { can } = useAuth();
  const schemas = useResource(() => listSchemas(), []);
  const [creating, setCreating] = useState(false);
  return (
    <>
      <PageHeader
        title="Schemas & validation"
        description="Versioned extraction schemas with their validation rules and review policy. Active versions are immutable; changes go through a draft that the server validates before it can be activated."
        actions={
          <>
            <RefreshButton resource={schemas} />
            {can("schemas:manage") && (
              <button type="button" className="btn-primary" onClick={() => setCreating(true)}>
                New document type…
              </button>
            )}
          </>
        }
      />
      <DataSourceBanner sources={[schemas.state.kind === "loaded" ? schemas.state.source : undefined]} endpoint="GET /schemas" milestone="M06" />
      {creating && (
        <section className="card">
          <SpecEditor
            title="New document type (draft v1)"
            initial={{ document_type: "", description: "", fields: [{ name: "reference", label: "Reference", type: "reference", required: true }] }}
            onCancel={() => setCreating(false)}
            onSaved={() => {
              setCreating(false);
              schemas.refresh();
            }}
          />
        </section>
      )}
      {schemas.state.kind === "loading" && <Loading />}
      {schemas.state.kind === "error" && <ErrorState message={schemas.state.message} correlationId={schemas.state.correlationId} onRetry={schemas.refresh} />}
      {schemas.state.kind === "loaded" && schemas.state.data.length === 0 && <Empty title="No schemas defined" />}
      {schemas.state.kind === "loaded" && schemas.state.data.map((s) => <SchemaCard key={s.id} summary={s} onChanged={schemas.refresh} />)}
    </>
  );
}

function SchemaCard({ summary, onChanged }: { summary: SchemaSummary; onChanged: () => void }) {
  const { can } = useAuth();
  const notify = useToast();
  const manage = can("schemas:manage");
  const latest = summary.versions[summary.versions.length - 1];
  const [selected, setSelected] = useState<number>(summary.active_version ?? latest);
  const version = useResource(() => getSchemaVersion(summary.id, selected), [summary.id, selected, summary.versions.length]);
  const [mode, setMode] = useState<"view" | "edit" | "copy">("view");
  const [confirming, setConfirming] = useState(false);
  const activate = useMutation(activateSchemaVersion);
  const headingId = `sch-${summary.id}`;

  async function confirmActivate() {
    const res = await activate.run(summary.id, selected);
    if (!res.ok) return;
    setConfirming(false);
    notify(`${stateLabel(summary.document_type)} v${selected} is now active`, `Config hash ${res.value.body.config_hash.slice(0, 12)}…`);
    onChanged();
    version.refresh();
  }

  return (
    <section className="card" aria-labelledby={headingId}>
      <div className="card-header">
        <h2 id={headingId}>{stateLabel(summary.document_type)}</h2>
        <label className="inline-label">
          Version{" "}
          <select value={selected} onChange={(e) => { setSelected(Number(e.target.value)); setMode("view"); }}>
            {summary.versions.map((n) => (
              <option key={n} value={n}>
                v{n}
                {n === summary.active_version ? " (active)" : ""}
              </option>
            ))}
          </select>
        </label>
      </div>
      {version.state.kind === "loading" && <Loading />}
      {version.state.kind === "error" && <ErrorState message={version.state.message} onRetry={version.refresh} />}
      {version.state.kind === "loaded" && (() => {
        const v = version.state.data;
        if (mode !== "view")
          return (
            <SpecEditor
              title={mode === "edit" ? `Edit draft v${v.version_number}` : `New draft from v${v.version_number}`}
              initial={v.definition}
              lockType
              target={mode === "edit" ? { id: summary.id, number: v.version_number } : undefined}
              onCancel={() => setMode("view")}
              onSaved={(saved) => {
                setMode("view");
                setSelected(saved.version_number);
                onChanged();
                version.refresh();
              }}
            />
          );
        return (
          <>
            <VersionView v={v} />
            {manage && (
              <div className="button-row">
                {v.status === "draft" && (
                  <>
                    <button type="button" onClick={() => setMode("edit")}>Edit draft…</button>
                    <button type="button" className="btn-primary" onClick={() => setConfirming(true)}>Activate v{v.version_number}…</button>
                  </>
                )}
                <button type="button" onClick={() => setMode("copy")}>New draft from this version…</button>
              </div>
            )}
            <DryRun spec={v.definition} />
          </>
        );
      })()}
      <ConfirmDialog
        open={confirming}
        title={`Activate ${stateLabel(summary.document_type)} v${selected}?`}
        confirmLabel="Activate"
        pending={activate.pending}
        error={activate.error?.message}
        onConfirm={() => void confirmActivate()}
        onCancel={() => {
          setConfirming(false);
          activate.reset();
        }}
      >
        <p>
          New processing runs will use this version and the current active version is retired. Existing results keep the schema version they
          were validated against and are not reinterpreted.
        </p>
      </ConfirmDialog>
    </section>
  );
}

function VersionView({ v }: { v: SchemaVersionOut }) {
  const d = v.definition;
  const rules = [...(d.cross_field_rules ?? []), ...(d.business_rules ?? [])];
  return (
    <>
      <dl className="kv">
        <dt>Status</dt>
        <dd><StatusBadge machine="schema" value={v.status} /></dd>
        <dt>Config hash</dt>
        <dd><code>{v.config_hash.slice(0, 16)}…</code></dd>
        <dt>Created</dt>
        <dd><Time iso={v.created_at} /></dd>
        {v.activated_at && (
          <>
            <dt>Activated</dt>
            <dd><Time iso={v.activated_at} /></dd>
          </>
        )}
        {v.retired_at && (
          <>
            <dt>Retired</dt>
            <dd><Time iso={v.retired_at} /></dd>
          </>
        )}
        {d.description && (
          <>
            <dt>Description</dt>
            <dd>{d.description}</dd>
          </>
        )}
        <dt>Review policy</dt>
        <dd>
          Confidence below {Math.round((d.review_policy?.default_threshold ?? 0.85) * 100)}% goes to review;{" "}
          {d.review_policy?.require_human_approval === false ? "auto-approval allowed when everything passes" : "a human must always approve"}.
          {d.review_policy?.reason_required_fields?.length ? ` Corrections need a reason for: ${d.review_policy.reason_required_fields.join(", ")}.` : ""}
        </dd>
      </dl>
      <h3>Fields</h3>
      <TableWrap label={`Fields of ${v.document_type} v${v.version_number} table`}>
        <table>
          <caption className="sr-only">Fields of {v.document_type} v{v.version_number}</caption>
          <thead>
            <tr>
              <th scope="col">Field</th>
              <th scope="col">Type</th>
              <th scope="col">Required</th>
              <th scope="col" className="secondary">Constraints</th>
              <th scope="col">Review threshold</th>
            </tr>
          </thead>
          <tbody>
            {d.fields.map((f) => (
              <tr key={f.name}>
                <td>
                  {f.label} <code className="small">{f.name}</code>
                  {f.critical && <span className="badge badge-warn">Critical</span>}
                </td>
                <td>{f.type}</td>
                <td>{f.required ? "Yes" : "No"}</td>
                <td className="secondary small">
                  {[
                    f.pattern && `pattern ${f.pattern}`,
                    f.allowed_values?.length && `one of ${f.allowed_values.join(", ")}`,
                    (f.min_value ?? null) !== null && `≥ ${f.min_value}`,
                    (f.max_value ?? null) !== null && `≤ ${f.max_value}`,
                    (f.min_length ?? null) !== null && `min length ${f.min_length}`,
                    (f.max_length ?? null) !== null && `max length ${f.max_length}`,
                  ]
                    .filter(Boolean)
                    .join(" · ") || "—"}
                </td>
                <td>{f.review_threshold != null ? `${Math.round(f.review_threshold * 100)}%` : "Policy default"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableWrap>
      {rules.length > 0 && (
        <>
          <h3>Cross-field and business rules</h3>
          <ul>
            {rules.map((r) => (
              <li key={r.id}>
                <code>{r.id}</code> ({r.kind}): {r.message}
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}

/** JSON editor for a full schema spec. The server is the validator; the client only checks the JSON parses. */
function SpecEditor({
  title,
  initial,
  lockType = false,
  target,
  onCancel,
  onSaved,
}: {
  title: string;
  initial: SchemaSpec;
  lockType?: boolean;
  target?: { id: string; number: number };
  onCancel: () => void;
  onSaved: (v: SchemaVersionOut) => void;
}) {
  const id = useId();
  const notify = useToast();
  const [text, setText] = useState(() => JSON.stringify(initial, null, 2));
  const [parseError, setParseError] = useState<string | null>(null);
  const save = useMutation((spec: SchemaSpec) => (target ? updateSchemaDraft(target.id, target.number, spec) : createSchemaDraft(spec)));

  async function submit(e: FormEvent) {
    e.preventDefault();
    let spec: SchemaSpec;
    try {
      spec = JSON.parse(text) as SchemaSpec;
    } catch {
      setParseError("This is not valid JSON.");
      return;
    }
    if (lockType && spec.document_type !== initial.document_type) {
      setParseError(`document_type must stay "${initial.document_type}". Use “New document type” for a different one.`);
      return;
    }
    setParseError(null);
    const res = await save.run(spec);
    if (!res.ok) return;
    notify(target ? "Draft saved" : `Draft v${res.value.body.version_number} created`, "Not used for processing until it is activated.");
    onSaved(res.value.body);
  }

  return (
    <form onSubmit={submit} className="stack" aria-labelledby={`${id}-h`}>
      <h3 id={`${id}-h`}>{title}</h3>
      <Field
        label="Schema definition (JSON)"
        hint="Fields, cross-field rules, business rules and review policy. Unknown keys, bad regexes and rules that reference missing or incompatible fields are rejected by the server."
      >
        {(p) => <textarea {...p} rows={18} className="mono" value={text} onChange={(e) => setText(e.target.value)} disabled={save.pending} spellCheck={false} />}
      </Field>
      {parseError && <div role="alert" className="alert">{parseError}</div>}
      <InlineError error={save.error} />
      <div className="button-row">
        <button type="submit" className="btn-primary" disabled={save.pending}>
          {save.pending ? "Saving…" : target ? "Save draft" : "Create draft"}
        </button>
        <button type="button" onClick={onCancel} disabled={save.pending}>
          Cancel
        </button>
      </div>
    </form>
  );
}

/** Validates sample values against this version without storing anything (POST /schemas/dry-run). */
function DryRun({ spec }: { spec: SchemaSpec }) {
  const id = useId();
  const [values, setValues] = useState<Record<string, string>>({});
  const [receivedOn, setReceivedOn] = useState("");
  const [result, setResult] = useState<DryRunResult | null>(null);
  const run = useMutation(dryRunSchema);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const payload = Object.fromEntries(spec.fields.map((f) => [f.name, values[f.name]?.trim() ? values[f.name] : null]));
    const res = await run.run(spec, payload, receivedOn);
    if (res.ok) setResult(res.value.body);
  }

  return (
    <details className="dry-run">
      <summary>Try sample values (dry run)</summary>
      <form onSubmit={submit} className="stack">
        <p className="muted small">Runs all four validation layers against this version. Nothing is stored. Use fictional values only.</p>
        <div className="form-grid">
          {spec.fields.map((f) => (
            <div className="field" key={f.name}>
              <label htmlFor={`${id}-${f.name}`}>
                {f.label}
                {f.required ? " *" : ""}
              </label>
              <input id={`${id}-${f.name}`} value={values[f.name] ?? ""} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
              {result?.fields[f.name] && (
                <span className="small">
                  <StatusBadge machine="outcome" value={result.fields[f.name].status} />{" "}
                  {result.fields[f.name].findings.map((x) => x.message).join("; ")}
                  {result.fields[f.name].normalized_value != null && result.fields[f.name].status === "valid" && (
                    <span className="muted"> → {String(result.fields[f.name].normalized_value)}</span>
                  )}
                </span>
              )}
            </div>
          ))}
          <Field label="Received on (for date rules)">
            {(p) => (<input {...p} type="date" value={receivedOn} onChange={(e) => setReceivedOn(e.target.value)} />)}
          </Field>
        </div>
        <InlineError error={run.error} />
        <button type="submit" disabled={run.pending}>
          {run.pending ? "Validating…" : "Validate"}
        </button>
        {result && (
          <div role="status" className={result.is_valid ? "notice-ok" : "notice"}>
            <strong>{result.is_valid ? "All checks pass." : "Validation found problems."}</strong>
            {result.record_findings.length > 0 && (
              <ul>
                {result.record_findings.map((f, i) => (
                  <li key={i}>
                    {f.message} <span className="muted small">({f.layer}{f.rule_id ? `, rule ${f.rule_id}` : ""})</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </form>
    </details>
  );
}
