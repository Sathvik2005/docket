import { useCursorPager } from "../hooks/useCursorPager";
import { Link } from "react-router";
import { listReviews } from "../api/endpoints";
import type { ReviewTaskSummary } from "../api/types";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { DataTable, FilterBar, RefreshButton, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { stateLabel } from "../components/format";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { useFilters } from "../hooks/useFilters";
import { useResource } from "../hooks/useResource";
import { useUserNames } from "../hooks/useUserNames";

export function ReviewQueuePage() {
  const filters = useFilters(["status", "assignee"]);
  const pager = useCursorPager(filters.key);
  const name = useUserNames();
  const tasks = useResource(() => listReviews({ ...filters.values, cursor: pager.cursor, limit: 25 }), [filters.key, pager.cursor]);
  const columns: Column<ReviewTaskSummary>[] = [
    {
      header: "Document",
      primary: true,
      render: (t) => (
        <>
          <Link to={`/reviews/${t.id}`}>{t.document_title}</Link>
          {t.external_reference && <div className="muted small">{t.external_reference}</div>}
        </>
      ),
    },
    {
      header: "Task",
      render: (t) => (
        <>
          <StatusBadge machine="task" value={t.status} />
          {t.outcome && <StatusBadge machine="outcome" value={t.outcome} />}
        </>
      ),
    },
    { header: "Why it needs review", render: (t) => t.reasons.map(stateLabel).join(", ") || <span className="muted">—</span> },
    { header: "Assignee", secondary: true, render: (t) => (t.assignee_id ? name(t.assignee_id) : <span className="muted">Unassigned</span>) },
    { header: "Created", secondary: true, render: (t) => <Time iso={t.created_at} /> },
  ];
  return (
    <>
      <PageHeader
        title="Review workbench"
        description="Documents with missing, invalid or low-confidence fields, held classifications, or a policy that requires a human to approve."
        actions={<RefreshButton resource={tasks} />}
      />
      <DataSourceBanner sources={[tasks.state.kind === "loaded" ? tasks.state.source : undefined]} endpoint="GET /reviews" milestone="M07" />
      <section className="card">
        <FilterBar
          values={filters.values}
          onApply={filters.apply}
          fields={[
            {
              name: "status",
              label: "Task status",
              type: "select",
              // The server defaults to active (open or claimed) when no status is sent.
              options: ["open", "claimed", "completed", "cancelled"].map((s) => ({ value: s, label: stateLabel(s) })),
              anyLabel: "Active (open or claimed)",
            },
            { name: "assignee", label: "Assignee", type: "select", options: [{ value: "me", label: "Assigned to me" }] },
          ]}
        />
        <DataTable caption="Review tasks" resource={tasks} columns={columns} rowKey={(t) => t.id} pager={pager} emptyTitle="No review tasks match" />
      </section>
    </>
  );
}
