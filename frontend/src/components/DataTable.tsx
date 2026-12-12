import { useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import type { CursorPager } from "../hooks/useCursorPager";
import type { Page } from "../api/types";
import type { Resource } from "../hooks/useResource";
import { Empty, ErrorState, Loading } from "./States";

export interface Column<T> {
  header: string;
  render: (row: T) => ReactNode;
  /** Hidden below 700px to keep tables readable on phones. */
  secondary?: boolean;
  /** Right-aligned, tabular figures. */
  numeric?: boolean;
  /** The row's identifying cell: stronger weight, never wraps. */
  primary?: boolean;
}

interface DataTableProps<T> {
  caption: string;
  resource: Resource<Page<T>>;
  columns: Column<T>[];
  rowKey: (row: T) => string;
  pager?: CursorPager;
  emptyTitle: string;
  emptyHint?: ReactNode;
}

function cellClass<T>(c: Column<T>): string | undefined {
  const cls = [c.secondary && "secondary", c.numeric && "num", c.primary && "cell-primary"].filter(Boolean).join(" ");
  return cls || undefined;
}

export function DataTable<T>({ caption, resource, columns, rowKey, pager, emptyTitle, emptyHint }: DataTableProps<T>) {
  const { state, refreshing, refreshError, refresh } = resource;
  if (state.kind === "loading")
    return (
      <div className="table-wrap">
        <Loading />
        <div className="skeleton-rows" aria-hidden="true">
          {[0, 1, 2, 3].map((i) => (
            <span key={i} className="skeleton" />
          ))}
        </div>
      </div>
    );
  if (state.kind === "error")
    return <ErrorState message={state.message} correlationId={state.correlationId} onRetry={refresh} />;
  const rows = state.data.items;
  const nextCursor = state.data.next_cursor;
  return (
    <div className="table-wrap" role="region" aria-label={`${caption} table`} tabIndex={0} aria-busy={refreshing}>
      {refreshError && (
        <div role="alert" className="alert small">
          Refresh failed, showing data from {state.loadedAt.toLocaleTimeString()}: {refreshError}
        </div>
      )}
      {rows.length === 0 ? (
        <Empty title={emptyTitle}>{emptyHint}</Empty>
      ) : (
        <table>
          <caption className="sr-only">{caption}</caption>
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c.header} scope="col" className={cellClass(c)}>
                  {c.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={rowKey(r)}>
                {columns.map((c) => (
                  <td key={c.header} className={cellClass(c)}>
                    {c.render(r)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {pager && (rows.length > 0 || pager.pageNumber > 1) && (
        <nav className="pager" aria-label={`${caption} pages`}>
          <button type="button" onClick={pager.previous} disabled={pager.pageNumber <= 1 || refreshing}>
            Previous
          </button>
          <span className="pager-count muted small">{rows.length} shown</span>
          <span className="muted small">Page {pager.pageNumber}</span>
          <button type="button" onClick={() => nextCursor && pager.next(nextCursor)} disabled={!nextCursor || refreshing}>
            Next
          </button>
        </nav>
      )}
    </div>
  );
}

export interface FilterField {
  name: string;
  label: string;
  type: "text" | "select";
  options?: { value: string; label: string }[];
  /** Label for the empty option (the server default); defaults to "Any". */
  anyLabel?: string;
  placeholder?: string;
}

/** Filters live in the URL query string so a filtered view can be refreshed or shared. */
export function FilterBar({
  fields,
  values,
  onApply,
}: {
  fields: FilterField[];
  values: Record<string, string>;
  onApply: (v: Record<string, string>) => void;
}) {
  const id = useId();
  const [draft, setDraft] = useState(values);
  const valuesKey = JSON.stringify(values);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => setDraft(values), [valuesKey]);
  function submit(e: FormEvent) {
    e.preventDefault();
    onApply(Object.fromEntries(Object.entries(draft).filter(([, v]) => v !== "")));
  }
  const active = fields.filter((f) => values[f.name]);
  const labelOf = (f: FilterField) => f.options?.find((o) => o.value === values[f.name])?.label ?? values[f.name];
  return (
    <>
    <form className="filter-bar" onSubmit={submit} role="search" aria-label="Filters">
      {fields.map((f) => (
        <div className="field" key={f.name}>
          <label htmlFor={`${id}-${f.name}`}>{f.label}</label>
          {f.type === "select" ? (
            <select
              id={`${id}-${f.name}`}
              value={draft[f.name] ?? ""}
              onChange={(e) => setDraft({ ...draft, [f.name]: e.target.value })}
            >
              <option value="">{f.anyLabel ?? "Any"}</option>
              {f.options?.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          ) : (
            <input
              id={`${id}-${f.name}`}
              type="search"
              value={draft[f.name] ?? ""}
              placeholder={f.placeholder}
              onChange={(e) => setDraft({ ...draft, [f.name]: e.target.value })}
            />
          )}
        </div>
      ))}
      <div className="filter-actions">
        <button type="submit" className="btn-primary">
          Apply filters
        </button>
        {(active.length > 0 || Object.values(draft).some(Boolean)) && (
          <button
            type="button"
            onClick={() => {
              setDraft({});
              onApply({});
            }}
          >
            Clear
          </button>
        )}
      </div>
    </form>
    {active.length > 0 && (
      <ul className="filter-chips" aria-label="Active filters">
        {active.map((f) => (
          <li key={f.name} className="filter-chip">
            <span>
              {f.label}: <strong>{labelOf(f)}</strong>
            </span>
            <button
              type="button"
              aria-label={`Remove filter ${f.label}`}
              onClick={() => onApply(Object.fromEntries(Object.entries(values).filter(([k]) => k !== f.name)))}
            >
              ×
            </button>
          </li>
        ))}
      </ul>
    )}
    </>
  );
}

export function RefreshButton({ resource, label = "Refresh" }: { resource: Resource<unknown>; label?: string }) {
  const busy = resource.state.kind === "loading" || resource.refreshing;
  return (
    <button type="button" onClick={resource.refresh} disabled={busy}>
      {busy ? "Refreshing…" : label}
    </button>
  );
}
