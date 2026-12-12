import { useCursorPager } from "../hooks/useCursorPager";
import { Field } from "../components/Field";
import { useId, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { newIdempotencyKey } from "../api/client";
import { listDocuments, uploadDocument } from "../api/endpoints";
import { useAuth } from "../auth/AuthContext";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { DataTable, FilterBar, RefreshButton, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { InlineError } from "../components/States";
import { stateLabel } from "../components/format";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useFilters } from "../hooks/useFilters";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";
import type { DocumentOut } from "../api/types";

// Values of the server's derived status (backend documents/states.py display_status).
const STATUSES = ["received", "queued", "processing", "processed", "review_required", "approved", "rejected", "ready_for_delivery", "delivered", "failed", "archived"];
const ACCEPT = ".pdf,.png,.jpg,.jpeg,.tif,.tiff,application/pdf,image/png,image/jpeg,image/tiff";

const columns: Column<DocumentOut>[] = [
  {
    header: "Document",
    primary: true,
    render: (d) => (
      <>
        <Link to={`/documents/${d.id}`}>{d.title}</Link>
        {d.external_reference && d.external_reference !== d.title && <div className="muted small">{d.external_reference}</div>}
      </>
    ),
  },
  { header: "File", secondary: true, render: (d) => (d.current_version ? <span className="small">{d.current_version.file.original_filename}</span> : "—") },
  { header: "Status", render: (d) => <StatusBadge machine="document" value={d.status} /> },
  {
    header: "Processing / review / delivery",
    secondary: true,
    render: (d) => (
      <span className="badge-row">
        <StatusBadge machine="processing" value={d.processing_state} />
        <StatusBadge machine="review" value={d.review_state} />
        <StatusBadge machine="delivery" value={d.delivery_state} />
      </span>
    ),
  },
  {
    header: "Flags",
    secondary: true,
    render: (d) =>
      d.possible_duplicate_of ? (
        <Link to={`/documents/${d.possible_duplicate_of}`} className="badge badge-warn">
          Possible duplicate
        </Link>
      ) : null,
  },
  { header: "Received", render: (d) => <Time iso={d.created_at} /> },
];

export function DocumentInboxPage() {
  const { can } = useAuth();
  const filters = useFilters(["status", "q", "include_archived"]);
  const pager = useCursorPager(filters.key);
  const docs = useResource(() => listDocuments({ ...filters.values, cursor: pager.cursor, limit: 25 }), [filters.key, pager.cursor]);
  return (
    <>
      <PageHeader
        title="Document inbox"
        description="Every submitted claim document with its processing, review and delivery state shown separately."
        actions={<RefreshButton resource={docs} />}
      />
      <DataSourceBanner sources={[docs.state.kind === "loaded" ? docs.state.source : undefined]} endpoint="GET /documents" milestone="M04" />
      {can("documents:upload") && <UploadForm onUploaded={docs.refresh} />}
      <section className="card">
        <FilterBar
          values={filters.values}
          onApply={filters.apply}
          fields={[
            { name: "q", label: "Search", type: "text", placeholder: "Title or broker reference" },
            { name: "status", label: "Status", type: "select", options: STATUSES.map((s) => ({ value: s, label: stateLabel(s) })) },
            { name: "include_archived", label: "Archived", type: "select", options: [{ value: "true", label: "Include archived" }] },
          ]}
        />
        <DataTable
          caption="Documents"
          resource={docs}
          columns={columns}
          rowKey={(d) => d.id}
          pager={pager}
          emptyTitle="No documents match"
          emptyHint="Upload a synthetic claim document, or clear the filters."
        />
      </section>
    </>
  );
}

function UploadForm({ onUploaded }: { onUploaded: () => void }) {
  const id = useId();
  const notify = useToast();
  const navigate = useNavigate();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [reference, setReference] = useState("");
  // One key per chosen file + reference, so a retried submit of the same intent is deduplicated server side.
  const key = useRef(newIdempotencyKey());
  const upload = useMutation(uploadDocument);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!file) return;
    const res = await upload.run(file, reference.trim(), key.current);
    if (!res.ok) return;
    // 202 means the upload was durably recorded and queued, not that processing succeeded.
    // 200 means this exact submission (same Idempotency-Key) was already accepted earlier.
    notify(
      res.value.status === 200 ? "This upload was already accepted earlier" : "Upload accepted and queued for processing",
      `Status: ${stateLabel(res.value.body.processing_state)}`,
    );
    key.current = newIdempotencyKey();
    setFile(null);
    setReference("");
    if (fileRef.current) fileRef.current.value = "";
    onUploaded();
    navigate(`/documents/${res.value.body.id}`);
  }

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Upload a document</h2>
      <form className="inline-form" onSubmit={submit}>
        <Field label="File (PDF, PNG, JPEG or TIFF; synthetic data only)">
          {(p) => (<input
            ref={fileRef}
            {...p}
            type="file"
            accept={ACCEPT}
            onChange={(e) => {
              setFile(e.target.files?.[0] ?? null);
              key.current = newIdempotencyKey();
            }}
            disabled={upload.pending}
          />)}
        </Field>
        <Field label="Broker reference (optional)">
          {(p) => (<input
            {...p}
            value={reference}
            onChange={(e) => setReference(e.target.value)}
            maxLength={100}
            pattern="[\w.\/:#\-]+"
            title="Letters, digits and . / : # - _ only"
            disabled={upload.pending}
          />)}
        </Field>
        <button type="submit" className="btn-primary" disabled={!file || upload.pending}>
          {upload.pending ? "Uploading…" : "Upload"}
        </button>
      </form>
      <p className="muted small">The server validates type, signature and size; this form does not decide what is accepted.</p>
      <InlineError error={upload.error} />
    </section>
  );
}
