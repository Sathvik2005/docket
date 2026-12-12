import { useEffect, useState } from "react";
import { apiBlob, describeError } from "../api/client";
import { versionContentPath } from "../api/endpoints";
import { ErrorState, Loading } from "./States";

/**
 * Fetches the version's content with the user's token (the server checks documents:download
 * and audit-logs the access) and renders it from an object URL. Nothing is cached beyond the view.
 */
export function DocumentPreview({ documentId, versionId, mimeType }: { documentId: string; versionId: string; mimeType: string }) {
  const [state, setState] = useState<{ kind: "loading" } | { kind: "error"; message: string } | { kind: "ok"; url: string; mock: boolean }>({ kind: "loading" });
  useEffect(() => {
    let url: string | null = null;
    let cancelled = false;
    setState({ kind: "loading" });
    apiBlob(versionContentPath(documentId, versionId))
      .then(({ blob, source }) => {
        if (cancelled) return;
        url = URL.createObjectURL(blob);
        setState({ kind: "ok", url, mock: source === "mock" });
      })
      .catch((e) => !cancelled && setState({ kind: "error", message: describeError(e).message }));
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [documentId, versionId]);

  if (state.kind === "loading") return <Loading label="Loading document preview…" />;
  if (state.kind === "error") return <ErrorState message={`Preview unavailable: ${state.message}`} />;
  return (
    <figure className="preview">
      {mimeType === "application/pdf" ? (
        <iframe src={state.url} title="Document preview" />
      ) : (
        <img src={state.url} alt="Document preview" />
      )}
      {state.mock && <figcaption className="muted small">Mock placeholder image from the development mock layer.</figcaption>}
    </figure>
  );
}
