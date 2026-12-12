import { useId, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { createCase, getTaxonomy, listCases, listProducts, type MortgageCase } from "../api/mortgage";
import { useAuth } from "../auth/AuthContext";
import { DataTable, FilterBar, RefreshButton, type Column } from "../components/DataTable";
import { Field, FormActions } from "../components/Field";
import { PageHeader } from "../components/PageHeader";
import { InlineError } from "../components/States";
import { stateLabel } from "../components/format";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useCursorPager } from "../hooks/useCursorPager";
import { useFilters } from "../hooks/useFilters";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";

export function CaseBadge({ value }: { value: string }) {
  const cls = value === "closed" ? "badge-neutral" : value === "open" ? "badge-ok" : "badge-info";
  return <span className={`badge ${cls}`}>{stateLabel(value)}</span>;
}

const columns: Column<MortgageCase>[] = [
  { header: "Case", primary: true, render: (c) => <Link to={`/cases/${c.id}`}>{c.case_number}</Link> },
  { header: "Stage", render: (c) => <span className="badge badge-info">{stateLabel(c.lifecycle_stage)}</span> },
  { header: "Status", render: (c) => <CaseBadge value={c.status} /> },
  { header: "Purpose", secondary: true, render: (c) => (c.loan_purpose ? stateLabel(c.loan_purpose) : "—") },
  { header: "State", secondary: true, render: (c) => c.property_state ?? "—" },
  { header: "Opened", render: (c) => <Time iso={c.opened_at} /> },
];

export function CasesPage() {
  const { can } = useAuth();
  const taxonomy = useResource(() => getTaxonomy(), []);
  const filters = useFilters(["stage", "status"]);
  const pager = useCursorPager(filters.key);
  const cases = useResource(() => listCases({ ...filters.values, cursor: pager.cursor, limit: 25 }), [filters.key, pager.cursor]);
  const stages = taxonomy.state.kind === "loaded" ? taxonomy.state.data.lifecycle_stages : [];
  return (
    <>
      <PageHeader
        title="Loan cases"
        description="Mortgage cases with their lifecycle stage, participants and linked documents. A case links existing documents; it never copies them."
        actions={<RefreshButton resource={cases} />}
      />
      {can("cases:manage") && <NewCase stages={stages} onCreated={cases.refresh} />}
      <section className="card">
        <FilterBar
          values={filters.values}
          onApply={filters.apply}
          fields={[
            { name: "stage", label: "Stage", type: "select", options: stages.map((s) => ({ value: s, label: stateLabel(s) })) },
            { name: "status", label: "Status", type: "select", options: ["open", "closed"].map((s) => ({ value: s, label: stateLabel(s) })) },
          ]}
        />
        <DataTable
          caption="Loan cases"
          resource={cases}
          columns={columns}
          rowKey={(c) => c.id}
          pager={pager}
          emptyTitle="No cases yet"
          emptyHint="Create a case above to start the mortgage workflow."
        />
      </section>
    </>
  );
}

function NewCase({ stages, onCreated }: { stages: string[]; onCreated: () => void }) {
  const id = useId();
  const notify = useToast();
  const navigate = useNavigate();
  const products = useResource(() => listProducts(), []);
  const [number, setNumber] = useState("");
  const [stage, setStage] = useState("application");
  const [purpose, setPurpose] = useState("");
  const [state, setState] = useState("");
  const [product, setProduct] = useState("");
  const create = useMutation(createCase);
  const prods = products.state.kind === "loaded" ? products.state.data : [];

  async function submit(e: FormEvent) {
    e.preventDefault();
    const res = await create.run({
      case_number: number.trim(),
      lifecycle_stage: stage,
      loan_purpose: purpose || null,
      property_state: state.trim() || null,
      product_id: product || null,
    });
    if (!res.ok) return;
    notify("Case created", res.value.body.case_number);
    setNumber("");
    onCreated();
    navigate(`/cases/${res.value.body.id}`);
  }

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>New case</h2>
      <form className="form" onSubmit={submit}>
        <div className="form-grid">
          <Field label="Case number" required hint="Your loan number. It must be unique.">
            {(p) => <input {...p} maxLength={64} value={number} onChange={(e) => setNumber(e.target.value)} placeholder="LN-2026-0001" />}
          </Field>
          <Field label="Starting stage">
            {(p) => (
              <select {...p} value={stage} onChange={(e) => setStage(e.target.value)}>
                {(stages.length ? stages : ["application"]).map((st) => (
                  <option key={st} value={st}>
                    {stateLabel(st)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Loan purpose">
            {(p) => (
              <select {...p} value={purpose} onChange={(e) => setPurpose(e.target.value)}>
                <option value="">Not set</option>
                {["purchase", "refinance", "other"].map((x) => (
                  <option key={x} value={x}>
                    {stateLabel(x)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Property state" hint="Two-letter code, e.g. TX.">
            {(p) => <input {...p} maxLength={2} value={state} onChange={(e) => setState(e.target.value)} placeholder="TX" />}
          </Field>
          <Field label="Product" hint="Rules and guidelines apply by product.">
            {(p) => (
              <select {...p} value={product} onChange={(e) => setProduct(e.target.value)}>
                <option value="">Not selected</option>
                {prods.map((pr) => (
                  <option key={pr.id} value={pr.id}>
                    {pr.name} v{pr.version} ({pr.status})
                  </option>
                ))}
              </select>
            )}
          </Field>
        </div>
        <FormActions>
          <button type="submit" className="btn-primary" disabled={create.pending || !number.trim()}>
            {create.pending ? "Creating…" : "Create case"}
          </button>
        </FormActions>
      </form>
      <InlineError error={create.error} />
    </section>
  );
}
