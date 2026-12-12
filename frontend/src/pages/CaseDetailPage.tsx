import { useId, useState, type FormEvent } from "react";
import { Field } from "../components/Field";
import { Link, useParams } from "react-router";
import { listDocuments } from "../api/endpoints";
import { addParticipant, changeStage, getCase, getTaxonomy, linkDocument, type CaseDetail } from "../api/mortgage";
import { useAuth } from "../auth/AuthContext";
import { PageHeader } from "../components/PageHeader";
import { ErrorState, InlineError, Loading } from "../components/States";
import { stateLabel } from "../components/format";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";
import { EventsPanel, FactsPanel } from "../components/CaseIntelligence";
import { RulesPanel } from "../components/CaseRules";
import { CaseBadge } from "./CasesPage";

const ROLES = ["borrower", "co_borrower", "guarantor", "seller", "loan_officer", "processor", "underwriter"];

export function CaseDetailPage() {
  const { caseId = "" } = useParams();
  const c = useResource(() => getCase(caseId), [caseId]);
  const taxonomy = useResource(() => getTaxonomy(), []);
  if (c.state.kind === "loading") return <Loading />;
  if (c.state.kind === "error") return <ErrorState message={c.state.message} correlationId={c.state.correlationId} onRetry={c.refresh} />;
  const data = c.state.data;
  const tax = taxonomy.state.kind === "loaded" ? taxonomy.state.data : null;
  return (
    <>
      <PageHeader
        title={`Case ${data.case_number}`}
        breadcrumb={[{ label: "Loan cases", to: "/cases" }]}
        status={<CaseBadge value={data.status} />}
      />
      <div className="grid-2">
        <Summary data={data} stages={tax?.lifecycle_stages ?? []} onChanged={c.refresh} />
        <Participants data={data} onChanged={c.refresh} />
      </div>
      <Documents data={data} docTypes={tax?.document_types ?? []} onChanged={c.refresh} />
      <EventsPanel data={data} taxonomy={tax} />
      <FactsPanel data={data} />
      <RulesPanel data={data} onChanged={c.refresh} />
    </>
  );
}

function Summary({ data, stages, onChanged }: { data: CaseDetail; stages: string[]; onChanged: () => void }) {
  const id = useId();
  const { can } = useAuth();
  const notify = useToast();
  const [stage, setStage] = useState("");
  const move = useMutation(changeStage);
  const closed = data.status === "closed";
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!stage) return;
    const res = await move.run(data.id, stage, data.version);
    if (!res.ok) return;
    notify("Stage updated", stateLabel(stage));
    setStage("");
    onChanged();
  }
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Summary</h2>
      <dl className="kv">
        <dt>Stage</dt>
        <dd>
          <span className="badge badge-info">{stateLabel(data.lifecycle_stage)}</span>
        </dd>
        <dt>Purpose</dt>
        <dd>{data.loan_purpose ? stateLabel(data.loan_purpose) : "—"}</dd>
        <dt>Property state</dt>
        <dd>{data.property_state ?? "—"}</dd>
        <dt>Opened</dt>
        <dd>
          <Time iso={data.opened_at} />
        </dd>
        {data.closed_at && (
          <>
            <dt>Closed</dt>
            <dd>
              <Time iso={data.closed_at} />
            </dd>
          </>
        )}
        <dt>Version</dt>
        <dd>{data.version}</dd>
      </dl>
      {can("cases:manage") && !closed && (
        <form className="inline-form" onSubmit={submit}>
          <Field label="Move to stage">
            {(p) => (<select {...p} value={stage} onChange={(e) => setStage(e.target.value)}>
              <option value="">Choose…</option>
              {stages
                .filter((s) => s !== data.lifecycle_stage)
                .map((s) => (
                  <option key={s} value={s}>
                    {stateLabel(s)}
                  </option>
                ))}
            </select>)}
          </Field>
          <button type="submit" className="btn-primary" disabled={!stage || move.pending}>
            {move.pending ? "Saving…" : "Change stage"}
          </button>
        </form>
      )}
      <InlineError error={move.error} />
    </section>
  );
}

function Participants({ data, onChanged }: { data: CaseDetail; onChanged: () => void }) {
  const id = useId();
  const { can } = useAuth();
  const notify = useToast();
  const [role, setRole] = useState("borrower");
  const [name, setName] = useState("");
  const add = useMutation(addParticipant);
  async function submit(e: FormEvent) {
    e.preventDefault();
    const res = await add.run(data.id, role, name.trim());
    if (!res.ok) return;
    notify("Participant added", stateLabel(role));
    setName("");
    onChanged();
  }
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Participants</h2>
      {data.participants.length === 0 ? (
        <p className="muted">No participants yet.</p>
      ) : (
        <ul className="stack">
          {data.participants.map((p) => (
            <li key={p.id}>
              <strong>{p.display_name}</strong> <span className="badge badge-neutral">{stateLabel(p.role)}</span>
            </li>
          ))}
        </ul>
      )}
      {can("cases:manage") && (
        <form className="inline-form" onSubmit={submit}>
          <Field label="Role">
            {(p) => (<select {...p} value={role} onChange={(e) => setRole(e.target.value)}>
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {stateLabel(r)}
                </option>
              ))}
            </select>)}
          </Field>
          <Field label="Name (synthetic only)" required>
            {(p) => (<input {...p} required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />)}
          </Field>
          <button type="submit" disabled={!name.trim() || add.pending}>
            Add
          </button>
        </form>
      )}
      <InlineError error={add.error} />
    </section>
  );
}

function Documents({
  data,
  docTypes,
  onChanged,
}: {
  data: CaseDetail;
  docTypes: { code: string; label: string; family: string }[];
  onChanged: () => void;
}) {
  const id = useId();
  const { can } = useAuth();
  const notify = useToast();
  const docs = useResource(() => listDocuments({ limit: 100 }), []);
  const [docId, setDocId] = useState("");
  const [type, setType] = useState("");
  const link = useMutation(linkDocument);
  const available = docs.state.kind === "loaded" ? docs.state.data.items : [];
  const titles = new Map(available.map((d) => [d.id, d.title]));
  const linked = new Set(data.documents.map((d) => d.document_id));
  const typeLabel = (code: string | null) => docTypes.find((t) => t.code === code)?.label ?? code ?? "Untyped";
  async function submit(e: FormEvent) {
    e.preventDefault();
    const res = await link.run(data.id, docId, type || null);
    if (!res.ok) return;
    notify("Document linked", titles.get(docId) ?? docId);
    setDocId("");
    setType("");
    onChanged();
  }
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Linked documents</h2>
      {data.documents.length === 0 ? (
        <p className="muted">No documents linked yet. Upload one in the Document inbox, then link it here.</p>
      ) : (
        <ul className="stack">
          {data.documents.map((d) => (
            <li key={d.id}>
              <Link to={`/documents/${d.document_id}`}>{titles.get(d.document_id) ?? d.document_id}</Link>{" "}
              <span className="badge badge-neutral">{typeLabel(d.declared_type)}</span>{" "}
              <span className="muted small">
                linked <Time iso={d.created_at} />
              </span>
            </li>
          ))}
        </ul>
      )}
      {can("cases:manage") && (
        <form className="inline-form" onSubmit={submit}>
          <Field label="Document">
            {(p) => (<select {...p} value={docId} onChange={(e) => setDocId(e.target.value)}>
              <option value="">Choose…</option>
              {available
                .filter((d) => !linked.has(d.id))
                .map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.title}
                  </option>
                ))}
            </select>)}
          </Field>
          <Field label="Document type">
            {(p) => (<select {...p} value={type} onChange={(e) => setType(e.target.value)}>
              <option value="">Not declared</option>
              {docTypes.map((t) => (
                <option key={t.code} value={t.code}>
                  {t.label}
                </option>
              ))}
            </select>)}
          </Field>
          <button type="submit" disabled={!docId || link.pending}>
            Link document
          </button>
        </form>
      )}
      <InlineError error={link.error} />
    </section>
  );
}
