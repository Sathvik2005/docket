import { useCursorPager } from "../hooks/useCursorPager";
import { listEvents } from "../api/endpoints";
import { EVENT_STATES, eventColumns } from "./columns";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { DataTable, FilterBar, RefreshButton } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { stateLabel } from "../components/format";
import { useFilters } from "../hooks/useFilters";
import { useResource } from "../hooks/useResource";

export function EventsPage() {
  const filters = useFilters(["state", "partner", "event_type", "q"]);
  const pager = useCursorPager(filters.key);
  const events = useResource(() => listEvents({ ...filters.values, cursor: pager.cursor, limit: 25 }), [filters.key, pager.cursor]);
  return (
    <>
      <PageHeader
        title="Webhook & event explorer"
        description="Every inbound webhook, including rejected and duplicate deliveries, so forged or replayed traffic stays visible."
        actions={<RefreshButton resource={events} />}
      />
      <DataSourceBanner sources={[events.state.kind === "loaded" ? events.state.source : undefined]} endpoint="GET /events" milestone="M08" />
      <section className="card">
        <FilterBar
          values={filters.values}
          onApply={filters.apply}
          fields={[
            { name: "state", label: "State", type: "select", options: EVENT_STATES.map((s) => ({ value: s, label: stateLabel(s) })) },
            { name: "partner", label: "Partner slug", type: "text" },
            { name: "event_type", label: "Event type", type: "text", placeholder: "claim.document_submitted" },
            { name: "q", label: "Partner event ID", type: "text" },
          ]}
        />
        <DataTable caption="Inbound events" resource={events} columns={eventColumns} rowKey={(e) => e.id} pager={pager} emptyTitle="No events match" />
      </section>
    </>
  );
}
