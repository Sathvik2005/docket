import { useId, useState, type FormEvent } from "react";
import { Field } from "./Field";
import { Link } from "react-router";
import {
  assertFact,
  correctFact,
  listEvents,
  listFacts,
  recordEvent,
  verifyEvent,
  type CaseDetail,
  type Taxonomy,
} from "../api/mortgage";
import { useAuth } from "../auth/AuthContext";
import { InlineError, Loading } from "./States";
import { stateLabel } from "./format";
import { Time } from "./Time";
import { useToast } from "./Toast";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";

const FACT_TYPES = [
  "employment.employer",
  "employment.status",
  "income.monthly_gross",
  "property.occupancy",
  "loan.amount",
  "loan.interest_rate",
  "borrower.marital_status",
];

function VerificationBadge({ value }: { value: string }) {
  const cls = value === "verified" ? "badge-ok" : value === "disputed" ? "badge-fail" : "badge-neutral";
  return <span className={`badge ${cls}`}>{stateLabel(value)}</span>;
}

const toIso = (local: string) => (local ? new Date(local).toISOString() : new Date().toISOString());

export function EventsPanel({ data, taxonomy }: { data: CaseDetail; taxonomy: Taxonomy | null }) {
  const id = useId();
  const { can } = useAuth();
  const notify = useToast();
  const events = useResource(() => listEvents(data.id), [data.id, data.documents.length]);
  const [type, setType] = useState("");
  const [when, setWhen] = useState("");
  const [doc, setDoc] = useState("");
  const record = useMutation(recordEvent);
  const verify = useMutation(verifyEvent);
  const types = taxonomy?.event_types ?? [];
  const typeInfo = types.find((t) => t.code === type);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const res = await record.run(data.id, {
      event_type: type,
      valid_time: toIso(when),
      evidence: doc ? [{ document_id: doc }] : [],
    });
    if (!res.ok) return;
    notify("Event recorded", type);
    setType("");
    setWhen("");
    setDoc("");
    events.refresh();
  }
  async function decide(eventId: string, status: "verified" | "disputed") {
    const res = await verify.run(eventId, status);
    if (res.ok) {
      notify(`Event ${status}`);
      events.refresh();
    }
  }

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Event timeline</h2>
      <p className="muted small">
        Events are append-only. Valid time is when it happened; recorded time is when IntakeFlow learned it. Sensitive events need
        evidence and authorization.
      </p>
      {events.state.kind === "loading" && <Loading />}
      {events.state.kind === "loaded" && events.state.data.length === 0 && <p className="muted">No events yet.</p>}
      {events.state.kind === "loaded" && events.state.data.length > 0 && (
        <ol className="stack">
          {events.state.data.map((ev) => (
            <li key={ev.id} className="field-row">
              <div className="field-head">
                <strong>{ev.event_type}</strong>
                <VerificationBadge value={ev.verification_status} />
                <span className="muted small">
                  happened <Time iso={ev.valid_time} /> · recorded <Time iso={ev.recorded_at} /> · #{ev.chain_seq}
                </span>
              </div>
              {ev.evidence.length > 0 && (
                <div className="small">
                  Evidence:{" "}
                  {ev.evidence.map((x, i) => (
                    <span key={i}>
                      <Link to={`/documents/${x.document_id}`}>document{x.page ? ` p.${x.page}` : ""}</Link>{" "}
                    </span>
                  ))}
                </div>
              )}
              {can("mortgage_events:verify") && ev.verification_status !== "verified" && (
                <div className="badge-row">
                  <button type="button" disabled={verify.pending} onClick={() => decide(ev.id, "verified")}>
                    Verify
                  </button>
                  {ev.verification_status !== "disputed" && (
                    <button type="button" disabled={verify.pending} onClick={() => decide(ev.id, "disputed")}>
                      Dispute
                    </button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
      <InlineError error={verify.error} />
      {can("mortgage_events:record") && (
        <form className="inline-form" onSubmit={submit}>
          <Field label="Event type" required>
            {(p) => (<select {...p} required value={type} onChange={(e) => setType(e.target.value)}>
              <option value="">Choose…</option>
              {types.map((t) => (
                <option key={t.code} value={t.code}>
                  {t.code}
                  {t.sensitive ? " (sensitive)" : ""}
                </option>
              ))}
            </select>)}
          </Field>
          <Field label="Happened at">
            {(p) => (<input {...p} type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />)}
          </Field>
          <div className="field">
            <label htmlFor={`${id}-d`}>Evidence document{typeInfo?.sensitive ? " (required)" : ""}</label>
            <select id={`${id}-d`} required={!!typeInfo?.sensitive} value={doc} onChange={(e) => setDoc(e.target.value)}>
              <option value="">None</option>
              {data.documents.map((d) => (
                <option key={d.id} value={d.document_id}>
                  {d.declared_type ? stateLabel(d.declared_type) : "Linked document"} ({d.document_id.slice(0, 8)})
                </option>
              ))}
            </select>
          </div>
          <button type="submit" className="btn-primary" disabled={!type || record.pending}>
            Record event
          </button>
        </form>
      )}
      <InlineError error={record.error} />
    </section>
  );
}

export function FactsPanel({ data }: { data: CaseDetail }) {
  const id = useId();
  const { can } = useAuth();
  const notify = useToast();
  const [asOf, setAsOf] = useState("");
  const [knownAt, setKnownAt] = useState("");
  const facts = useResource(
    () => listFacts(data.id, { as_of: asOf ? new Date(asOf).toISOString() : undefined, known_at: knownAt ? new Date(knownAt).toISOString() : undefined }),
    [data.id, asOf, knownAt],
  );
  const [entity, setEntity] = useState("");
  const [type, setType] = useState("");
  const [text, setText] = useState("");
  const [from, setFrom] = useState("");
  const add = useMutation(assertFact);
  const fix = useMutation(correctFact);
  const [fixing, setFixing] = useState<string | null>(null);
  const [fixText, setFixText] = useState("");
  const names = new Map(data.participants.map((p) => [p.entity_id, p.display_name]));
  const entities = data.participants.filter((p) => p.entity_id);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const res = await add.run({ entity_id: entity, fact_type: type, value: { value: text }, valid_from: toIso(from) });
    if (!res.ok) return;
    notify("Fact recorded", type);
    setText("");
    facts.refresh();
  }
  async function submitFix(e: FormEvent, factId: string) {
    e.preventDefault();
    const res = await fix.run(factId, "Corrected by reviewer", { value: fixText });
    if (!res.ok) return;
    notify("Fact corrected", "The previous value stays in history");
    setFixing(null);
    setFixText("");
    facts.refresh();
  }

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Facts as of a date</h2>
      <p className="muted small">
        Bitemporal view: what was true on a date (valid time) according to what IntakeFlow knew at a point in time (known-at). Leave both
        blank for the current view.
      </p>
      <div className="inline-form">
        <Field label="As of">
          {(p) => (<input {...p} type="datetime-local" value={asOf} onChange={(e) => setAsOf(e.target.value)} />)}
        </Field>
        <Field label="Known at">
          {(p) => (<input {...p} type="datetime-local" value={knownAt} onChange={(e) => setKnownAt(e.target.value)} />)}
        </Field>
      </div>
      {facts.state.kind === "loading" && <Loading />}
      {facts.state.kind === "loaded" && facts.state.data.facts.length === 0 && <p className="muted">No facts for this view.</p>}
      {facts.state.kind === "loaded" && facts.state.data.facts.length > 0 && (
        <ul className="stack">
          {facts.state.data.facts.map((f) => (
            <li key={f.id} className="field-row">
              <div className="field-head">
                <strong>{f.fact_type}</strong>
                <span>{String(f.value.value ?? JSON.stringify(f.value))}</span>
                <span className="muted small">
                  {names.get(f.entity_id) ?? "entity"} · valid from <Time iso={f.valid_from} /> · recorded <Time iso={f.recorded_at} />
                </span>
              </div>
              {can("mortgage_events:record") &&
                (fixing === f.id ? (
                  <form className="inline-form" onSubmit={(e) => submitFix(e, f.id)}>
                    <Field label="Corrected value" required>
                      {(p) => (<input {...p} required value={fixText} onChange={(e) => setFixText(e.target.value)} />)}
                    </Field>
                    <button type="submit" disabled={fix.pending}>
                      Save correction
                    </button>
                    <button type="button" onClick={() => setFixing(null)}>
                      Cancel
                    </button>
                  </form>
                ) : (
                  <div>
                    <button type="button" onClick={() => setFixing(f.id)}>
                      Correct
                    </button>
                  </div>
                ))}
            </li>
          ))}
        </ul>
      )}
      <InlineError error={fix.error} />
      {can("mortgage_events:record") && entities.length > 0 && (
        <form className="inline-form" onSubmit={submit}>
          <Field label="Party" required>
            {(p) => (<select {...p} required value={entity} onChange={(e) => setEntity(e.target.value)}>
              <option value="">Choose…</option>
              {entities.map((p) => (
                <option key={p.id} value={p.entity_id!}>
                  {p.display_name}
                </option>
              ))}
            </select>)}
          </Field>
          <Field label="Fact" required>
            {(p) => (<select {...p} required value={type} onChange={(e) => setType(e.target.value)}>
              <option value="">Choose…</option>
              {FACT_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>)}
          </Field>
          <Field label="Value" required>
            {(p) => (<input {...p} required maxLength={200} value={text} onChange={(e) => setText(e.target.value)} />)}
          </Field>
          <Field label="Valid from" required>
            {(p) => (<input {...p} type="datetime-local" required value={from} onChange={(e) => setFrom(e.target.value)} />)}
          </Field>
          <button type="submit" disabled={add.pending}>
            Record fact
          </button>
        </form>
      )}
      <InlineError error={add.error} />
    </section>
  );
}
