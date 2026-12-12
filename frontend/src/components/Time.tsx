import { fmtDateTime } from "./format";

export function Time({ iso }: { iso: string | null | undefined }) {
  if (!iso) return <span className="muted">—</span>;
  return (
    <time dateTime={iso} title={`${iso} (UTC)`}>
      {fmtDateTime(iso)}
    </time>
  );
}
