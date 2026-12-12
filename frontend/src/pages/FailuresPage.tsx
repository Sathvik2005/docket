import { useCursorPager } from "../hooks/useCursorPager";
import { listDeliveries, listEvents } from "../api/endpoints";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { DataTable, FilterBar, RefreshButton } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { stateLabel } from "../components/format";
import { useFilters } from "../hooks/useFilters";
import { useResource } from "../hooks/useResource";
import { deliveryColumns, eventColumns } from "./columns";

const FAILED_EVENT_STATES = ["dead_lettered", "rejected", "conflict"];

export function FailuresPage() {
  const dlqPager = useCursorPager("dlq");
  const dlq = useResource(() => listDeliveries({ state: "dead_lettered", cursor: dlqPager.cursor, limit: 25 }), [dlqPager.cursor]);
  const filters = useFilters(["event_state"]);
  const eventState = filters.values.event_state ?? "dead_lettered";
  const evPager = useCursorPager(eventState);
  const events = useResource(() => listEvents({ state: eventState, cursor: evPager.cursor, limit: 25 }), [eventState, evPager.cursor]);
  const sources = [dlq, events].map((r) => (r.state.kind === "loaded" ? r.state.source : undefined));
  return (
    <>
      <PageHeader
        title="Failed events & dead-letter queue"
        description="Work that automation stopped retrying. Each item stays here, with its history, until an operator replays or resolves it."
        actions={<RefreshButton resource={dlq} />}
      />
      <DataSourceBanner sources={sources} endpoint="GET /deliveries?state=dead_lettered, GET /events" milestone="M08/M09" />
      <section className="card" aria-labelledby="f-dlq">
        <h2 id="f-dlq">Dead-lettered deliveries</h2>
        <DataTable
          caption="Dead-lettered deliveries"
          resource={dlq}
          columns={deliveryColumns}
          rowKey={(d) => d.id}
          pager={dlqPager}
          emptyTitle="The dead-letter queue is empty"
          emptyHint="Permanent errors, exhausted attempts and expired retry windows land here."
        />
      </section>
      <section className="card" aria-labelledby="f-events">
        <h2 id="f-events">Failed inbound events</h2>
        <FilterBar
          values={filters.values}
          onApply={filters.apply}
          fields={[{ name: "event_state", label: "Failure kind", type: "select", options: FAILED_EVENT_STATES.map((s) => ({ value: s, label: stateLabel(s) })) }]}
        />
        <DataTable caption="Failed inbound events" resource={events} columns={eventColumns} rowKey={(e) => e.id} pager={evPager} emptyTitle="No failed events of this kind" />
      </section>
    </>
  );
}
