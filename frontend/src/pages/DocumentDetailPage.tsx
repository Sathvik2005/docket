import { useRef, useState, type FormEvent } from "react";
import { Field } from "../components/Field";
import { Link, useParams } from "react-router";
import { archiveDocument, getDocument, getDocumentTrace, getTimeline, listVersions, reprocessDocument, uploadVersion } from "../api/endpoints";
import type { DocumentOut, TraceStep } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { RefreshButton } from "../components/DataTable";
import { DocumentPreview } from "../components/DocumentPreview";
import { ExtractionResults } from "../components/ExtractionResults";
import { fmtBytes, shortId, stateLabel } from "../components/format";
import { PageHeader } from "../components/PageHeader";
import { Empty, ErrorState, InlineError, Loading } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";
import { TableWrap } from "../components/TableWrap";

type Action = "reprocess" | "archive";

export function DocumentDetailPage() {
  const { documentId = "" } = useParams();
  const { can } = useAuth();
  const notify = useToast();
  const doc = useResource(() => getDocument(documentId), [documentId]);
  const versions = useResource(() => listVersions(documentId), [documentId]);
  const timeline = useResource(() => getTimeline(documentId), [documentId]);
  const trace = useResource(() => getDocumentTrace(documentId), [documentId]);
  // M13: a re-approval of a claim the partner may already hold is not resubmitted.
  const resubmissionBlocked = timeline.state.kind === "loaded" && timeline.state.data.some((t) => t.kind === "audit" && t.action === "delivery.resubmission_blocked");
  const [action, setAction] = useState<Action | null>(null);
  const reprocess = useMutation(reprocessDocument);
  const archive = useMutation(archiveDocument);

  const refreshAll = () => {
    doc.refresh();
    versions.refresh();
    timeline.refresh();
  };

  if (doc.state.kind === "loading") return <Loading />;
  if (doc.state.kind === "error")
    return (
      <>
        <PageHeader title="Document" />
        <ErrorState message={doc.state.message} correlationId={doc.state.correlationId} onRetry={doc.refresh} />
      </>
    );
  const d = doc.state.data;
  const archived = d.archived_at !== null;
  const running = action === "reprocess" ? reprocess : archive;

  async function confirm(reason: string) {
    const res = action === "reprocess" ? await reprocess.run(documentId, reason) : await archive.run(documentId, reason);
    if (!res.ok) return;
    setAction(null);
    notify(
      action === "reprocess" ? "Reprocessing queued" : "Document archived",
      action === "reprocess" ? "A new attempt was recorded; earlier attempts and results are kept." : "It is hidden from the inbox unless archived documents are included.",
    );
    refreshAll();
  }

  return (
    <>
      <PageHeader
        title={d.title}
        breadcrumb={[{ label: "Document inbox", to: "/documents" }]}
        description={
          <>
            Document {shortId(d.id)}
            {d.external_reference && <> · broker reference {d.external_reference}</>}
            {d.correlation_id && (
              <>
                {" "}
                · correlation <Link to={`/audit?correlation_id=${encodeURIComponent(d.correlation_id)}`}><code>{d.correlation_id}</code></Link>
              </>
            )}
          </>
        }
        actions={
          <>
            <RefreshButton resource={doc} />
            {can("documents:reprocess") && !archived && (
              <button type="button" onClick={() => setAction("reprocess")} disabled={reprocess.pending}>
                Reprocess…
              </button>
            )}
            {can("documents:archive") && !archived && (
              <button type="button" className="btn-danger" onClick={() => setAction("archive")} disabled={archive.pending}>
                Archive…
              </button>
            )}
          </>
        }
      />
      <DataSourceBanner sources={[doc.state.source]} endpoint="GET /documents/{id}" milestone="M04" />
      {doc.refreshError && <div role="alert" className="alert small">Refresh failed: {doc.refreshError}</div>}
      {resubmissionBlocked && (
        <p className="notice" role="status">
          This claim was approved again after it had already been sent to the partner. IntakeFlow did not send it a second time: the partner keeps the first
          submission. To change what the partner holds, send an amendment as a separate operation.
        </p>
      )}
      <section className="card" aria-labelledby="dd-state">
          <h2 id="dd-state">State</h2>
          <dl className="kv">
            <dt>Status</dt>
            <dd><StatusBadge machine="document" value={d.status} /></dd>
            <dt>Processing</dt>
            <dd><StatusBadge machine="processing" value={d.processing_state} /></dd>
            <dt>Review</dt>
            <dd><StatusBadge machine="review" value={d.review_state} /></dd>
            <dt>Delivery</dt>
            <dd><StatusBadge machine="delivery" value={d.delivery_state} /></dd>
            <dt>Received</dt>
            <dd><Time iso={d.created_at} /></dd>
            <dt>Last change</dt>
            <dd><Time iso={d.updated_at} /></dd>
            {archived && (
              <>
                <dt>Archived</dt>
                <dd><Time iso={d.archived_at} /></dd>
              </>
            )}
            {d.possible_duplicate_of && (
              <>
                <dt>Duplicate flag</dt>
                <dd>
                  Same content as <Link to={`/documents/${d.possible_duplicate_of}`}>{shortId(d.possible_duplicate_of)}</Link>. Flagged, not merged:
                  identical files can be separate submissions.
                </dd>
              </>
            )}
          </dl>
        </section>
      <section className="card" aria-labelledby="dd-result">
        <h2 id="dd-result">Classification and extraction</h2>
        <ExtractionResults documentId={d.id} refreshKey={d.updated_at} />
      </section>
      {d.current_version && (
        <section className="card" aria-labelledby="dd-preview">
          <h2 id="dd-preview">Preview (version {d.current_version.version_number})</h2>
          {can("documents:download") ? (
            <DocumentPreview documentId={d.id} versionId={d.current_version.id} mimeType={d.current_version.file.mime_type} />
          ) : (
            <p className="muted">You do not have permission to view document content.</p>
          )}
        </section>
      )}
      <section className="card" aria-labelledby="dd-versions">
        <div className="card-header">
          <h2 id="dd-versions">Versions and processing attempts</h2>
        </div>
        {can("documents:upload") && !archived && <NewVersionForm doc={d} onUploaded={refreshAll} />}
        {versions.state.kind === "loading" && <Loading />}
        {versions.state.kind === "error" && <ErrorState message={versions.state.message} onRetry={versions.refresh} />}
        {versions.state.kind === "loaded" &&
          versions.state.data.map((v) => (
            <div key={v.id} className="version">
              <h3>
                Version {v.version_number} <StatusBadge machine="processing" value={v.processing_state} />
                {d.current_version?.id === v.id && <span className="badge badge-neutral">Current</span>}
              </h3>
              <p className="muted small">
                {v.file.original_filename} · {v.file.mime_type} · {fmtBytes(v.file.size_bytes)} · {v.file.page_count} page
                {v.file.page_count === 1 ? "" : "s"} · from {v.source} · SHA-256 <code>{v.file.sha256.slice(0, 12)}…</code> · <Time iso={v.created_at} />
              </p>
              {!v.attempts || v.attempts.length === 0 ? (
                <p className="muted small">No processing attempts yet.</p>
              ) : (
                <TableWrap label={`Attempts for version ${v.version_number} table`}>
                  <table>
                    <caption className="sr-only">Attempts for version {v.version_number}</caption>
                    <thead>
                      <tr>
                        <th scope="col">#</th>
                        <th scope="col">Status</th>
                        <th scope="col">Stage reached</th>
                        <th scope="col" className="secondary">Processing version</th>
                        <th scope="col">Error</th>
                        <th scope="col" className="secondary">Started</th>
                        <th scope="col" className="secondary">Finished</th>
                      </tr>
                    </thead>
                    <tbody>
                      {v.attempts.map((a) => (
                        <tr key={a.id}>
                          <td>{a.attempt_number}</td>
                          <td><StatusBadge machine="attempt" value={a.status} /></td>
                          <td>{a.stage_reached ?? "—"}</td>
                          <td className="secondary"><code>{a.processing_version}</code></td>
                          <td>
                            {a.error_category
                              ? `${a.error_category}${a.error_code ? ` (${a.error_code})` : ""}${a.error_detail_safe ? `: ${a.error_detail_safe}` : ""}`
                              : "—"}
                          </td>
                          <td className="secondary"><Time iso={a.started_at} /></td>
                          <td className="secondary"><Time iso={a.finished_at} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </TableWrap>
              )}
            </div>
          ))}
      </section>
      <section className="card" aria-labelledby="dd-timeline">
        <h2 id="dd-timeline">Processing timeline</h2>
        {timeline.state.kind === "loading" && <Loading />}
        {timeline.state.kind === "error" && <ErrorState message={timeline.state.message} onRetry={timeline.refresh} />}
        {timeline.state.kind === "loaded" &&
          (timeline.state.data.length === 0 ? (
            <Empty title="No events yet" />
          ) : (
            <ol className="timeline">
              {[...timeline.state.data]
                .sort((a, b) => a.at.localeCompare(b.at))
                .map((t, i) => (
                  <li key={`${t.at}-${i}`}>
                    <Time iso={t.at} />{" "}
                    {t.kind === "lifecycle" ? (
                      <span>
                        <strong>{t.machine}</strong>: {t.from_state ?? "∅"} → {t.to_state}
                        {t.cause && <span className="muted"> ({t.cause})</span>}
                      </span>
                    ) : (
                      <span>
                        <strong>{t.action}</strong> by {t.actor_type}
                        {t.outcome && <> · {t.outcome}</>}
                      </span>
                    )}
                    {t.correlation_id && <span className="muted small"> · corr {t.correlation_id}</span>}
                  </li>
                ))}
            </ol>
          ))}
      </section>
      <section className="card" aria-labelledby="dd-trace">
        <div className="card-header">
          <h2 id="dd-trace">Trace</h2>
          <RefreshButton resource={trace} />
        </div>
        <p className="muted small">
          Every stored step of this document from intake to the partner receipt, in order, with the correlation ID each step carried. Identifiers and states only, never
          field values.
        </p>
        {trace.state.kind === "loading" && <Loading />}
        {trace.state.kind === "error" && <ErrorState message={trace.state.message} correlationId={trace.state.correlationId} onRetry={trace.refresh} />}
        {trace.state.kind === "loaded" && (
          <>
            {trace.state.data.gaps.length > 0 ? (
              <div role="alert" className="alert small">
                Missing links: {trace.state.data.gaps.join("; ")}.
              </div>
            ) : (
              <p className="small">No missing links between steps.</p>
            )}
            <TableWrap label="Document trace table">
              <table>
                <caption className="sr-only">Document trace</caption>
                <thead>
                  <tr>
                    <th scope="col">Step</th>
                    <th scope="col">Time</th>
                    <th scope="col">State</th>
                    <th scope="col">Correlation ID</th>
                    <th scope="col" className="secondary">Links</th>
                  </tr>
                </thead>
                <tbody>
                  {trace.state.data.steps.map((st) => (
                    <tr key={`${st.entity_type}-${st.entity_id}`}>
                      <td>
                        {stateLabel(st.stage)}
                        <div className="small">
                          <TraceEntity step={st} />
                        </div>
                      </td>
                      <td className="small">
                        <Time iso={st.at} />
                      </td>
                      <td>{st.state ? stateLabel(st.state) : "—"}</td>
                      <td className="small">
                        {st.correlation_id ? (
                          <Link to={`/audit?correlation_id=${encodeURIComponent(st.correlation_id)}`}>
                            <code>{st.correlation_id.slice(0, 12)}…</code>
                          </Link>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="secondary small">{fmtLinks(st.links)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableWrap>
            <p className="muted small">
              {trace.state.data.correlation_ids.length} correlation ID{trace.state.data.correlation_ids.length === 1 ? "" : "s"} across{" "}
              {trace.state.data.steps.length} steps: one per request or job.
            </p>
          </>
        )}
      </section>
      <ConfirmDialog
        open={action !== null}
        title={action === "archive" ? "Archive this document?" : "Reprocess this document?"}
        confirmLabel={action === "archive" ? "Archive" : "Queue reprocessing"}
        tone={action === "archive" ? "danger" : "primary"}
        reason={{ label: "Reason", minLength: 3 }}
        pending={running.pending}
        error={running.error?.message}
        onConfirm={(r) => void confirm(r)}
        onCancel={() => {
          setAction(null);
          reprocess.reset();
          archive.reset();
        }}
      >
        <p>
          {action === "archive"
            ? "The document leaves the inbox. Its versions, attempts and audit history are kept."
            : "A new processing attempt runs on the current version. Earlier attempts and any current result stay until the new attempt succeeds."}
        </p>
      </ConfirmDialog>
    </>
  );
}

function NewVersionForm({ doc, onUploaded }: { doc: DocumentOut; onUploaded: () => void }) {
  const notify = useToast();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const upload = useMutation(uploadVersion);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!file) return;
    const res = await upload.run(doc.id, file);
    if (!res.ok) return;
    notify("New version accepted and queued", `Version ${res.value.body.current_version?.version_number ?? ""} will be processed.`);
    setFile(null);
    if (fileRef.current) fileRef.current.value = "";
    onUploaded();
  }

  return (
    <form className="inline-form" onSubmit={submit}>
      <Field label="Upload a corrected file as a new version">
        {(p) => (<input
          ref={fileRef}
          {...p}
          type="file"
          accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,application/pdf,image/png,image/jpeg,image/tiff"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          disabled={upload.pending}
        />)}
      </Field>
      <button type="submit" disabled={!file || upload.pending}>
        {upload.pending ? "Uploading…" : "Upload version"}
      </button>
      <InlineError error={upload.error} />
    </form>
  );
}

const ENTITY_ROUTES: Record<string, string> = {
  delivery_operation: "/deliveries/",
  review_task: "/reviews/",
  inbound_event: "/events/",
};

function TraceEntity({ step }: { step: TraceStep }) {
  const route = ENTITY_ROUTES[step.entity_type];
  const label = `${stateLabel(step.entity_type)} ${shortId(step.entity_id)}`;
  return route ? <Link to={`${route}${step.entity_id}`}>{label}</Link> : <span className="muted">{label}</span>;
}

/** Links are identifiers and small facts; lists are shown as a count. */
function fmtLinks(links: Record<string, unknown>): string {
  return (
    Object.entries(links)
      .filter(([, v]) => v !== null && v !== undefined)
      .map(([k, v]) => `${stateLabel(k)}: ${Array.isArray(v) ? `${v.length} item${v.length === 1 ? "" : "s"}` : typeof v === "string" && /^[0-9a-f-]{36}$/.test(v) ? shortId(v) : String(v)}`)
      .join(" · ") || "—"
  );
}
