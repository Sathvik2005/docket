// Timestamps arrive as UTC ISO-8601; they are shown in the viewer's local zone with the
// zone name, and the exact UTC value is available as a tooltip (design 02 §Timezones).

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  // dateStyle/timeStyle cannot be combined with timeZoneName, so the parts are listed explicitly.
  return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" });
}

export function fmtConfidence(c: number | null | undefined): string {
  return c === null || c === undefined ? "Not reported" : `${Math.round(c * 100)}%`;
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function shortId(id: string): string {
  return id.length > 8 ? id.slice(0, 8) : id;
}

export function fmtDuration(seconds: number): string {
  if (seconds < 120) return `${seconds}s`;
  if (seconds < 7200) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds / 3600)} h`;
}

export function stateLabel(value: string): string {
  // Engine enums arrive upper-case (HIGH, PARTIAL_EXCERPT); show them in sentence case too.
  const s = (value === value.toUpperCase() ? value.toLowerCase() : value).replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}
