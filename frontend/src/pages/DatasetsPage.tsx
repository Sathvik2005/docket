import { useId, useState, type FormEvent } from "react";
import { buildDatasetVersion, createDataset, exportDatasetVersion, getTaxonomy, listDatasets, type Dataset, type DatasetVersion } from "../api/mortgage";
import { useAuth } from "../auth/AuthContext";
import { RefreshButton } from "../components/DataTable";
import { Field, FormActions } from "../components/Field";
import { PageHeader } from "../components/PageHeader";
import { Empty, ErrorState, InlineError, Loading } from "../components/States";
import { stateLabel } from "../components/format";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";

export function DatasetsPage() {
  const { can } = useAuth();
  const notify = useToast();
  const datasets = useResource(() => listDatasets(), []);
  const [name, setName] = useState("");
  const create = useMutation(createDataset);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const r = await create.run({ name: name.trim(), description: "" });
    if (r.ok) {
      notify("Dataset created", name);
      setName("");
      datasets.refresh();
    }
  }
  return (
    <>
      <PageHeader
        title="Datasets"
        description="Immutable training-data snapshots built only from human-reviewed, approved fields. Unreviewed, rejected or overridden results never enter a dataset, and a case's fields never straddle train, validation and test."
        actions={<RefreshButton resource={datasets} />}
      />
      {can("ai:build_datasets") && (
        <section className="card">
          <form className="form" onSubmit={submit}>
            <div className="form-grid">
              <Field label="New dataset name" required hint="Datasets are versioned snapshots; you build versions below.">
                {(p) => <input {...p} maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />}
              </Field>
            </div>
            <FormActions>
              <button type="submit" className="btn-primary" disabled={create.pending || !name.trim()}>
                Create dataset
              </button>
            </FormActions>
          </form>
          <InlineError error={create.error} />
        </section>
      )}
      {datasets.state.kind === "loading" && <Loading />}
      {datasets.state.kind === "error" && <ErrorState message={datasets.state.message} onRetry={datasets.refresh} />}
      {datasets.state.kind === "loaded" && datasets.state.data.length === 0 && <Empty title="No datasets yet">Create one, then build a version from reviewed documents.</Empty>}
      {datasets.state.kind === "loaded" && datasets.state.data.map((d) => <DatasetCard key={d.id} dataset={d} onChanged={datasets.refresh} />)}
    </>
  );
}

function DatasetCard({ dataset, onChanged }: { dataset: Dataset; onChanged: () => void }) {
  const id = useId();
  const { can } = useAuth();
  const notify = useToast();
  const taxonomy = useResource(() => getTaxonomy(), []);
  const [types, setTypes] = useState<string[]>([]);
  const [seed, setSeed] = useState("intakeflow");
  const build = useMutation(buildDatasetVersion);
  const exp = useMutation(exportDatasetVersion);
  const docTypes = taxonomy.state.kind === "loaded" ? taxonomy.state.data.document_types : [];

  async function submit(e: FormEvent) {
    e.preventDefault();
    const r = await build.run(dataset.id, { document_types: types, seed });
    if (r.ok) {
      notify("Version built", `${r.value.body.report.eligible} examples`);
      onChanged();
    }
  }
  async function download(v: DatasetVersion) {
    const r = await exp.run(v.id);
    if (!r.ok) return;
    const url = URL.createObjectURL(new Blob([r.value], { type: "application/x-ndjson" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${dataset.name}-v${v.version_number}.jsonl`;
    a.click();
    URL.revokeObjectURL(url);
    notify("Export downloaded", "The export was recorded in the audit log");
  }

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>{dataset.name}</h2>
      {dataset.versions.length === 0 && <p className="muted">No versions yet.</p>}
      {dataset.versions.map((v) => (
        <div key={v.id} className="record">
          <div className="record-head">
            <strong>Version {v.version_number}</strong>
            <span className="muted small">
              <Time iso={v.created_at} /> · snapshot <code>{v.manifest_hash.slice(0, 12)}</code>
            </span>
          </div>
          <div className="small">
            {v.report.eligible} eligible of {v.report.candidates} candidates · train {v.report.by_split.train ?? 0} / val {v.report.by_split.val ?? 0} / test{" "}
            {v.report.by_split.test ?? 0} · {v.report.labels.corrected ?? 0} corrected, {v.report.labels.confirmed ?? 0} confirmed
          </div>
          {Object.keys(v.report.excluded).length > 0 && (
            <details>
              <summary className="small">Excluded ({Object.values(v.report.excluded).reduce((a, b) => a + b, 0)})</summary>
              <ul className="small">
                {Object.entries(v.report.excluded).map(([k, n]) => (
                  <li key={k}>
                    {stateLabel(k)}: {n}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {v.report.warnings.map((w) => (
            <div key={w} className="small">
              <span className="badge badge-warn">Warning</span> {w}
            </div>
          ))}
          {can("ai:export_data") && (
            <div>
              <button type="button" disabled={exp.pending} onClick={() => download(v)}>
                Export JSONL
              </button>
            </div>
          )}
        </div>
      ))}
      <InlineError error={exp.error} />
      {can("ai:build_datasets") && (
        <form className="form" onSubmit={submit}>
          <h3>Build a new version</h3>
          <div className="form-grid">
            <Field label="Document types (none = all)" hint="Hold Ctrl or Cmd to pick several.">
              {(p) => (
                <select {...p} multiple size={4} value={types} onChange={(e) => setTypes(Array.from(e.target.selectedOptions, (o) => o.value))}>
                  {docTypes.map((t) => (
                    <option key={t.code} value={t.code}>
                      {t.label}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field label="Split seed" hint="The same data and seed always gives the same split.">
              {(p) => <input {...p} value={seed} maxLength={64} onChange={(e) => setSeed(e.target.value)} />}
            </Field>
          </div>
          <FormActions>
            <button type="submit" className="btn-primary" disabled={build.pending}>
              Build new version
            </button>
          </FormActions>
        </form>
      )}
      <InlineError error={build.error} />
    </section>
  );
}
