import { useMemo } from "react";
import { listAuditEvents, listUsers } from "../api/endpoints";
import type { AuditEvent, UserOut } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { DataTable, FilterBar, RefreshButton, type Column } from "../components/DataTable";
import { shortId } from "../components/format";
import { PageHeader } from "../components/PageHeader";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { useCursorPager } from "../hooks/useCursorPager";
import { useFilters } from "../hooks/useFilters";
import { useResource } from "../hooks/useResource";

const ENTITY_TYPES = ["document", "document_version", "user", "schema_version", "review_task", "delivery_operation", "inbound_event", "partner", "reconciliation_run"];

function columns(users: Map<string, UserOut>): Column<AuditEvent>[] {
  const actor = (a: AuditEvent) => {
    if (!a.actor_id) return a.actor_type;
    const u = users.get(a.actor_id);
    return u ? u.display_name : `${a.actor_type} ${shortId(a.actor_id)}`;
  };
  return [
    { header: "When", render: (a) => <span className="nowrap"><Time iso={a.created_at} /></span> },
    { header: "Actor", render: actor },
    { header: "Action", render: (a) => <code>{a.action}</code> },
    { header: "Entity", secondary: true, render: (a) => (a.entity_type ? `${a.entity_type} ${a.entity_id ? shortId(a.entity_id) : ""}` : "—") },
    { header: "Outcome", render: (a) => <StatusBadge machine="outcome" value={a.outcome} /> },
    { header: "Transition", secondary: true, render: (a) => (a.from_state || a.to_state ? `${a.from_state ?? "∅"} → ${a.to_state ?? "∅"}` : "—") },
    { header: "Reason", secondary: true, render: (a) => a.reason_code ?? "—" },
    { header: "Correlation", secondary: true, render: (a) => (a.correlation_id ? <code className="small">{a.correlation_id}</code> : "—") },
  ];
}

export function AuditLogPage() {
  const { can } = useAuth();
  const filters = useFilters(["entity_type", "entity_id", "actor_id", "action", "outcome", "correlation_id"]);
  const pager = useCursorPager(filters.key);
  const events = useResource(() => listAuditEvents({ ...filters.values, cursor: pager.cursor, limit: 50 }), [filters.key, pager.cursor]);
  // Audit rows carry actor ids only; names are resolved when the viewer may list users.
  const canUsers = can("users:read");
  const users = useResource(() => (canUsers ? listUsers() : Promise.resolve({ status: 200, body: [] as UserOut[], source: "live" as const, correlationId: null })), [canUsers]);
  const userMap = useMemo(
    () => new Map((users.state.kind === "loaded" ? users.state.data : []).map((u) => [u.id, u])),
    [users.state],
  );
  return (
    <>
      <PageHeader
        title="Audit log"
        description="Append-only record of who did what, including denied attempts. Contains no document contents or secrets."
        actions={<RefreshButton resource={events} />}
      />
      <DataSourceBanner sources={[events.state.kind === "loaded" ? events.state.source : undefined]} endpoint="GET /audit-events" milestone="M03" />
      <section className="card">
        <FilterBar
          values={filters.values}
          onApply={filters.apply}
          fields={[
            { name: "entity_type", label: "Entity type", type: "select", options: ENTITY_TYPES.map((v) => ({ value: v, label: v })) },
            { name: "entity_id", label: "Entity ID", type: "text" },
            {
              name: "actor_id",
              label: "Actor",
              type: canUsers && userMap.size > 0 ? "select" : "text",
              options: [...userMap.values()].map((u) => ({ value: u.id, label: u.display_name })),
              placeholder: "User ID",
            },
            { name: "action", label: "Action", type: "text", placeholder: "document.uploaded" },
            { name: "outcome", label: "Outcome", type: "select", options: ["success", "denied", "failed"].map((v) => ({ value: v, label: v })) },
            { name: "correlation_id", label: "Correlation ID", type: "text" },
          ]}
        />
        <DataTable caption="Audit events" resource={events} columns={columns(userMap)} rowKey={(a) => a.id} pager={pager} emptyTitle="No audit events match" />
      </section>
    </>
  );
}
