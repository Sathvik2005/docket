import { useId, useState, type FormEvent } from "react";
import { Field } from "../components/Field";
import { Link, useParams } from "react-router";
import { claimReview, correctField, decideReview, getDocument, getReview, releaseReview } from "../api/endpoints";
import type { ReviewBlocker, ReviewDecisionKind, ReviewField, ReviewResult, ReviewTaskDetail } from "../api/types";
import { useAuth, useMe } from "../auth/AuthContext";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { RefreshButton } from "../components/DataTable";
import { DocumentPreview } from "../components/DocumentPreview";
import { fmtConfidence, stateLabel } from "../components/format";
import { PageHeader } from "../components/PageHeader";
import { ErrorState, InlineError, Loading } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useMutation, type MutationError } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";
import { useUserNames } from "../hooks/useUserNames";

// Server answers after which the task on screen is out of date and must be reloaded.
const RELOAD_CODES = new Set(["conflict_stale_version", "already_claimed", "not_assignee", "task_not_active", "superseded", "not_eligible"]);

const DECISIONS: Record<ReviewDecisionKind, { title: string; label: string; tone: "primary" | "danger"; body: string }> = {
  approve: {
    title: "Approve this document?",
    label: "Approve",
    tone: "primary",
    body: "Approval stores the approved record (normalized values after corrections) for delivery to the claims system. The server re-checks every review condition first.",
  },
  request_correction: {
    title: "Request a correction?",
    label: "Request correction",
    tone: "primary",
    body: "The task is closed with your reason and the document goes back to needing review. Nothing is delivered.",
  },
  reject: {
    title: "Reject this document?",
    label: "Reject",
    tone: "danger",
    body: "Rejection is final for this result and it is never delivered. A new version or reprocessing creates a new review.",
  },
};

// Reason codes sent with reject / request correction (the server requires one; free text goes in the comment).
const REASON_CODES: Record<"reject" | "request_correction", { value: string; label: string }[]> = {
  reject: [
    { value: "not_a_claim_document", label: "Not a claim document" },
    { value: "duplicate_submission", label: "Duplicate submission" },
    { value: "unreadable_document", label: "Unreadable document" },
    { value: "other", label: "Other (explain in the comment)" },
  ],
  request_correction: [
    { value: "missing_pages", label: "Pages are missing" },
    { value: "needs_better_scan", label: "Needs a better scan" },
    { value: "values_do_not_match", label: "Values do not match the source" },
    { value: "other", label: "Other (explain in the comment)" },
  ],
};

export function ReviewWorkbenchPage() {
  const { reviewId = "" } = useParams();
  const me = useMe();
  const { can } = useAuth();
  const notify = useToast();
  const name = useUserNames();
  const task = useResource(() => getReview(reviewId), [reviewId]);
  const documentId = task.state.kind === "loaded" ? task.state.data.task.document_id : null;
  const doc = useResource(() => (documentId ? getDocument(documentId) : new Promise<never>(() => {})), [documentId]);
  const claim = useMutation(claimReview);
  const release = useMutation(releaseReview);
  const decide = useMutation(decideReview);
  const [decision, setDecision] = useState<ReviewDecisionKind | null>(null);
  const [reasonCode, setReasonCode] = useState("");
  const [overrides, setOverrides] = useState<Record<string, string>>({});

  if (task.state.kind === "loading") return <Loading />;
  if (task.state.kind === "error")
    return (
      <>
        <PageHeader title="Review task" />
        <ErrorState message={task.state.message} correlationId={task.state.correlationId} onRetry={task.refresh} />
      </>
    );
  const detail = task.state.data;
  const t = detail.task;
  const mine = t.status === "claimed" && t.assignee_id === me.user_id;
  const canDecide = can("reviews:decide");
  const closed = t.status === "completed" || t.status === "cancelled";
  // Approve is possible only when every open blocker is one this user may override with a reason.
  const overridable = (b: ReviewBlocker) => b.overridable && b.override_permission !== null && can(b.override_permission);
  const approvable = detail.blockers.every(overridable);
  const overridesComplete = detail.blockers.every((b) => (overrides[b.key] ?? "").trim().length >= 3);

  const afterFailure = (error: MutationError | null) => {
    if (error?.code && RELOAD_CODES.has(error.code)) task.refresh();
  };

  async function onAssign(fn: typeof claim, verb: string) {
    const res = await fn.run(reviewId, t.version);
    if (!res.ok) return afterFailure(res.error);
    notify(verb);
    task.refresh();
  }

  function openDecision(d: ReviewDecisionKind) {
    setReasonCode("");
    setOverrides({});
    decide.reset();
    setDecision(d);
  }

  async function onDecide(comment: string) {
    if (!decision) return;
    const sent = decision === "approve" ? detail.blockers.map((b) => ({ key: b.key, reason: overrides[b.key].trim() })) : [];
    const res = await decide.run(reviewId, decision, decision === "approve" ? null : reasonCode, comment, sent, t.version);
    if (!res.ok) return afterFailure(res.error);
    setDecision(null);
    notify(
      `Decision recorded: ${stateLabel(decision)}`,
      decision === "approve" ? "The approved record is stored for delivery." : "Confirmed by the server.",
    );
    task.refresh();
  }

  const fieldNames = new Map(detail.results.flatMap((r) => r.fields.map((f) => [f.field_id, stateLabel(f.name)] as const)));
  const history = [
    ...detail.history.corrections.map((c) => ({ at: c.created_at, key: c.id, node: (
      <>
        <strong>{name(c.corrected_by)}</strong> {c.kind === "confirmation" ? "confirmed" : "corrected"} <code>{fieldNames.get(c.field_id) ?? c.field_id}</code>
        {c.kind === "correction" ? (
          <>
            : <del>{c.original_value ?? "∅"}</del> → <ins>{c.corrected_value ?? "∅"}</ins>
          </>
        ) : (
          <>: {c.corrected_value ?? "∅"}</>
        )}
        {c.reason && <span className="muted"> · “{c.reason}”</span>}
      </>
    ) })),
    ...detail.history.decisions.map((d) => ({ at: d.created_at, key: d.id, node: (
      <>
        <strong>{name(d.decided_by)}</strong> decided <strong>{stateLabel(d.decision).toLowerCase()}</strong>
        {d.reason_code && <> ({stateLabel(d.reason_code).toLowerCase()})</>}
        {d.comment && <span className="muted"> · “{d.comment}”</span>}
        {d.overrides.length > 0 && <span className="muted"> · overrode {d.overrides.map((o) => `${overrideTarget(o.key)}${stateLabel(o.code).toLowerCase()} (“${o.reason}”)`).join(", ")}</span>}
      </>
    ) })),
  ].sort((a, b) => a.at.localeCompare(b.at));

  const version = doc.state.kind === "loaded" ? doc.state.data.current_version : null;

  return (
    <>
      <PageHeader
        title={`Review: ${t.document_title}`}
        breadcrumb={[{ label: "Review workbench", to: "/reviews" }]}
        description={
          <>
            <Link to={`/documents/${t.document_id}`}>Open document</Link>
            {t.external_reference && <> · broker reference {t.external_reference}</>} · task version {t.version}
          </>
        }
        actions={<RefreshButton resource={task} />}
      />
      <DataSourceBanner sources={[task.state.source]} endpoint="GET /reviews/{id}" milestone="M07" />
      {task.refreshError && <div role="alert" className="alert small">Refresh failed: {task.refreshError}</div>}
      <section className="card task-bar" aria-label="Task assignment">
        <StatusBadge machine="task" value={t.status} showMachine />
        {t.outcome && <StatusBadge machine="outcome" value={t.outcome} showMachine />}
        <span>{t.assignee_id ? `Assigned to ${name(t.assignee_id)}` : "Unassigned"}</span>
        {t.reasons.length > 0 && <span className="muted small">Needs review: {t.reasons.map(stateLabel).join(", ")}</span>}
        {canDecide && !closed && !mine && (
          <button type="button" className="btn-primary" disabled={claim.pending || t.status === "claimed"} onClick={() => void onAssign(claim, "Task claimed")}>
            {claim.pending ? "Claiming…" : "Claim task"}
          </button>
        )}
        {canDecide && mine && (
          <button type="button" disabled={release.pending} onClick={() => void onAssign(release, "Task released")}>
            {release.pending ? "Releasing…" : "Release task"}
          </button>
        )}
        <InlineError error={claim.error ?? release.error} />
      </section>
      <div className="workbench">
        <section className="card" aria-labelledby="rv-preview">
          <h2 id="rv-preview">Document</h2>
          {!can("documents:download") ? (
            <p className="muted">You do not have permission to view document content.</p>
          ) : version ? (
            <DocumentPreview documentId={t.document_id} versionId={version.id} mimeType={version.file.mime_type} />
          ) : doc.state.kind === "error" ? (
            <ErrorState message={doc.state.message} onRetry={doc.refresh} />
          ) : (
            <Loading />
          )}
        </section>
        <section className="card" aria-labelledby="rv-fields">
          <h2 id="rv-fields">Extracted fields</h2>
          <p className="muted small">
            Confidence and validation are separate signals: a high-confidence value can still be invalid. Every correction revalidates the whole record;
            the extracted value is kept beside it.
          </p>
          {detail.results.length === 0 && <p className="muted">Nothing was classified in this document.</p>}
          {detail.results.map((r) => (
            <InstanceFields key={r.result_id} detail={detail} result={r} editable={mine} onChanged={task.refresh} onFailed={afterFailure} />
          ))}
        </section>
      </div>
      <section className="card" aria-labelledby="rv-decision">
        <h2 id="rv-decision">Decision</h2>
        {!closed && detail.blockers.length > 0 && (
          <div className="notice" role="note" aria-label="Approval blockers">
            <strong>Approval is blocked until these are resolved{approvable ? " or overridden with a reason" : ""}:</strong>
            <ul>
              {detail.blockers.map((b) => (
                <li key={b.key}>
                  {b.message} <span className="muted small">({stateLabel(b.code).toLowerCase()}; {blockerHint(b, overridable(b))})</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {!closed && detail.eligible && <p className="notice-ok">All review conditions are met.</p>}
        {closed && <p className="muted">This task is {t.status}{t.outcome ? ` (${stateLabel(t.outcome).toLowerCase()})` : ""}. No further decisions can be recorded on it.</p>}
        {!mine && !closed && <p className="muted">Claim the task to correct fields or record a decision.</p>}
        {canDecide && !closed && (
          <div className="button-row">
            <button type="button" className="btn-primary" disabled={!mine || !approvable || decide.pending} onClick={() => openDecision("approve")}>
              {detail.blockers.length > 0 && approvable ? "Approve with overrides…" : "Approve…"}
            </button>
            <button type="button" disabled={!mine || decide.pending} onClick={() => openDecision("request_correction")}>
              Request correction…
            </button>
            <button type="button" className="btn-danger" disabled={!mine || decide.pending} onClick={() => openDecision("reject")}>
              Reject…
            </button>
          </div>
        )}
      </section>
      <section className="card" aria-labelledby="rv-history">
        <h2 id="rv-history">Review history</h2>
        {history.length === 0 ? (
          <p className="muted">No corrections or decisions yet.</p>
        ) : (
          <ol className="timeline">
            {history.map((h) => (
              <li key={h.key}>
                <Time iso={h.at} /> {h.node}
              </li>
            ))}
          </ol>
        )}
      </section>
      {decision && (
        <ConfirmDialog
          open
          title={DECISIONS[decision].title}
          confirmLabel={DECISIONS[decision].label}
          tone={DECISIONS[decision].tone}
          reason={decision === "approve" ? undefined : { label: "Comment", minLength: 3 }}
          blocked={decision === "approve" ? !overridesComplete : !reasonCode}
          pending={decide.pending}
          error={decide.error?.message}
          onConfirm={(r) => void onDecide(r)}
          onCancel={() => {
            setDecision(null);
            decide.reset();
          }}
        >
          <p>{DECISIONS[decision].body}</p>
          {decision === "approve" ? (
            detail.blockers.map((b) => (
              <OverrideInput key={b.key} blocker={b} value={overrides[b.key] ?? ""} onChange={(v) => setOverrides((o) => ({ ...o, [b.key]: v }))} />
            ))
          ) : (
            <ReasonCodeSelect options={REASON_CODES[decision]} value={reasonCode} onChange={setReasonCode} />
          )}
        </ConfirmDialog>
      )}
    </>
  );
}

// Blocker keys look like "inst-001:claim_amount:invalid"; name the field when there is one.
function overrideTarget(key: string): string {
  const parts = key.split(":");
  return parts.length === 3 ? `${stateLabel(parts[1]).toLowerCase()} ` : "";
}

function blockerHint(b: ReviewBlocker, mayOverride: boolean): string {
  if (!b.overridable) return b.field_id ? "correct or confirm the field" : "reject or request a correction";
  if (mayOverride) return "you can override it with a reason";
  return `override needs ${b.override_permission}`;
}

function OverrideInput({ blocker, value, onChange }: { blocker: ReviewBlocker; value: string; onChange: (v: string) => void }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>Override reason: {blocker.message}</label>
      <input id={id} value={value} maxLength={500} onChange={(e) => onChange(e.target.value)} aria-describedby={`${id}-hint`} />
      <span id={`${id}-hint`} className="muted small">Required, at least 3 characters. Recorded with the decision.</span>
    </div>
  );
}

function ReasonCodeSelect({ options, value, onChange }: { options: { value: string; label: string }[]; value: string; onChange: (v: string) => void }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>Reason code</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose a reason…</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </div>
  );
}

function InstanceFields({
  detail,
  result: r,
  editable,
  onChanged,
  onFailed,
}: {
  detail: ReviewTaskDetail;
  result: ReviewResult;
  editable: boolean;
  onChanged: () => void;
  onFailed: (e: MutationError | null) => void;
}) {
  const pages = r.pages.length > 1 ? `pages ${r.pages[0]}–${r.pages[r.pages.length - 1]}` : `page ${r.pages[0]}`;
  const unconfirmed = new Set(detail.blockers.filter((b) => b.code === "unconfirmed_field").map((b) => b.field_id));
  return (
    <div className="instance-result">
      <h3>
        {stateLabel(r.document_type)} <span className="muted small">({pages})</span>
      </h3>
      <p className="badges">
        <StatusBadge machine="routing" value={r.routing} showMachine />
        <StatusBadge machine="completeness" value={r.completeness} showMachine />
      </p>
      {r.hold_reasons.length > 0 && <p className="small">Classification held: {r.hold_reasons.map(stateLabel).join(", ")}</p>}
      {r.confidence_source === "synthetic" && (
        <p className="muted small">Confidence values here are synthetic fixture values from the local adapter, not calibrated probabilities.</p>
      )}
      {r.record_findings.length > 0 && (
        <ul className="field-messages">
          {r.record_findings.map((f, i) => (
            <li key={`${f.code}-${i}`}>{f.message}</li>
          ))}
        </ul>
      )}
      {r.schema_version_id === null && <p className="muted">No active schema for this type, so no fields were extracted.</p>}
      <ul className="fields">
        {r.fields.map((f) => (
          <FieldRow key={f.field_id} taskId={detail.task.id} version={detail.task.version} field={f} needsConfirmation={unconfirmed.has(f.field_id)} editable={editable} onChanged={onChanged} onFailed={onFailed} />
        ))}
      </ul>
    </div>
  );
}

function display(v: unknown): string | null {
  if (v === null || v === undefined || v === "") return null;
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}

function FieldRow({
  taskId,
  version,
  field: f,
  needsConfirmation,
  editable,
  onChanged,
  onFailed,
}: {
  taskId: string;
  version: number;
  field: ReviewField;
  needsConfirmation: boolean;
  editable: boolean;
  onChanged: () => void;
  onFailed: (e: MutationError | null) => void;
}) {
  const id = useId();
  const notify = useToast();
  const label = stateLabel(f.name);
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(f.current_value ?? "");
  const [reason, setReason] = useState("");
  const save = useMutation(correctField);
  const normalized = display(f.normalized_value);

  async function send(v: string | null, why: string, verb: string) {
    const res = await save.run(taskId, f.field_id, v, why, version);
    if (!res.ok) return onFailed(res.error);
    setEditing(false);
    setReason("");
    const after = res.value.body.results.flatMap((r) => r.fields).find((x) => x.field_id === f.field_id);
    notify(`${label} ${verb}`, after ? `Revalidated by the server: ${stateLabel(after.status)}.` : "Revalidated by the server.");
    onChanged();
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    void send(value.trim() === "" ? null : value.trim(), reason.trim(), "saved");
  }

  return (
    <li className={`field-row${needsConfirmation || f.status === "invalid" || f.status === "missing" ? " needs-review" : ""}`} aria-labelledby={`${id}-name`}>
      <div className="field-head">
        <strong id={`${id}-name`}>{label}</strong>
        <StatusBadge machine="field" value={f.status} />
        {f.corrected ? (
          <span className="badge badge-info">Corrected</span>
        ) : f.confirmed ? (
          <span className="badge badge-ok">Confirmed</span>
        ) : needsConfirmation ? (
          <span className="badge badge-warn">Needs confirmation</span>
        ) : null}
        <span className="muted small">
          Confidence: {fmtConfidence(f.confidence)} · {f.method}
          {f.page !== null && ` · page ${f.page}`}
        </span>
      </div>
      <div className="field-values">
        {f.corrected ? (
          <span>
            <del title="Extracted value">{f.extracted_value ?? "∅"}</del> → <ins title="Corrected value">{f.current_value ?? "∅"}</ins>
          </span>
        ) : (
          <span>{f.current_value ?? <em className="muted">missing</em>}</span>
        )}
        {normalized !== null && normalized !== f.current_value && <span className="muted small"> (normalized: {normalized})</span>}
      </div>
      {f.findings.length > 0 && (
        <ul className="field-messages">
          {f.findings.map((m, i) => (
            <li key={`${m.code}-${i}`}>{m.message}</li>
          ))}
        </ul>
      )}
      {f.review_reasons.length > 0 && <p className="small">Review needed: {f.review_reasons.map(stateLabel).join(", ")}</p>}
      {f.source_text && (
        <blockquote className="evidence small">
          Evidence{f.page !== null ? ` (page ${f.page})` : ""}: {f.source_text}
        </blockquote>
      )}
      {editable && !editing && (
        <div className="button-row">
          {needsConfirmation && f.extracted_value !== null && (
            <button type="button" disabled={save.pending} onClick={() => void send(f.extracted_value, "", "confirmed")}>
              Confirm {label}
            </button>
          )}
          <button type="button" disabled={save.pending} onClick={() => setEditing(true)}>
            Correct {label}…
          </button>
        </div>
      )}
      {editing && (
        <form className="inline-form" onSubmit={submit}>
          <Field label="Corrected value">
            {(p) => (<input {...p} value={value} maxLength={1000} onChange={(e) => setValue(e.target.value)} disabled={save.pending} />)}
          </Field>
          <Field label="Reason (the schema requires one for some fields)">
            {(p) => (<input {...p} value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} disabled={save.pending} />)}
          </Field>
          <button type="submit" className="btn-primary" disabled={save.pending}>
            {save.pending ? "Saving…" : "Save correction"}
          </button>
          <button
            type="button"
            onClick={() => {
              setEditing(false);
              save.reset();
            }}
            disabled={save.pending}
          >
            Cancel
          </button>
        </form>
      )}
      <InlineError error={save.error} />
    </li>
  );
}
