import type { LatencyStat, MetricValue, OperationsMetrics, RateMetric } from "../api/types";

export interface Tile {
  key: string;
  label: string;
  value: string;
  definition: string;
}

export function fmtMs(ms: number | null): string {
  if (ms === null) return "No data";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

const count = (key: string, label: string, m: MetricValue): Tile => ({
  key,
  label,
  value: m.value === null ? "No data" : m.value.toLocaleString(),
  definition: m.definition,
});

const p95 = (key: string, label: string, l: LatencyStat): Tile => ({
  key,
  label,
  value: fmtMs(l.p95),
  definition: `${l.definition} p95 over ${l.samples} sample${l.samples === 1 ? "" : "s"}.`,
});

const rate = (key: string, label: string, r: RateMetric): Tile => ({
  key,
  label,
  value: r.value === null ? "No data" : `${(r.value * 100).toFixed(1)}% (${r.numerator} of ${r.denominator})`,
  definition: r.definition,
});

/** The delivery tiles on the operations page; the rates live in its Workflow section. */
export const DELIVERY_TILES = [
  "pending", "retry_scheduled", "dead_lettered", "delivered_in_window", "dead_lettered_in_window", "webhooks_failed", "oldest_due",
  "delivery_attempt_p95", "approval_to_delivery_p95", "end_to_end_p95",
];

/** The headline numbers, built only from what /operations/metrics serves. */
export function metricTiles(m: OperationsMetrics): Tile[] {
  const oldest = m.queues.due.reduce<number | null>((max, q) => (q.oldest_due_age_s !== null && (max === null || q.oldest_due_age_s > max) ? q.oldest_due_age_s : max), null);
  return [
    count("pending", "Pending deliveries", m.deliveries.pending),
    count("retry_scheduled", "Retry scheduled", m.deliveries.retry_scheduled),
    count("dead_lettered", "Dead-lettered", m.deliveries.dead_lettered),
    count("delivered_in_window", "Delivered in window", m.deliveries.delivered_in_window),
    count("dead_lettered_in_window", "Dead-lettered in window", m.deliveries.dead_lettered_in_window),
    count("webhooks_failed", "Failed webhooks", m.webhooks.failed),
    {
      key: "oldest_due",
      label: "Oldest due job",
      value: oldest === null ? "None waiting" : `${oldest.toFixed(1)} s`,
      definition: "Age of the oldest job or delivery that is due now and not yet picked up, across all queues. Not windowed.",
    },
    p95("delivery_attempt_p95", "Delivery attempt p95", m.latency_ms.delivery_attempt),
    p95("approval_to_delivery_p95", "Approval to delivery p95", m.latency_ms.approval_to_delivery),
    p95("end_to_end_p95", "Upload to delivery p95", m.latency_ms.end_to_end),
    rate("human_review_rate", "Human review rate", m.workflow.human_review_rate),
    rate("processing_completion_rate", "Processing completion", m.workflow.processing_completion_rate),
  ];
}
