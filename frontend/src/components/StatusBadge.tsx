// One badge per state machine so simultaneous conditions stay visible
// (e.g. review "approved" next to delivery "retry scheduled").

import { stateLabel } from "./format";

export type Machine = "document" | "processing" | "review" | "delivery" | "event" | "task" | "attempt" | "schema" | "outcome" | "routing" | "grade" | "field" | "completeness" | "identity" | "run" | "finding" | "severity";
type Tone = "ok" | "warn" | "fail" | "info" | "neutral";

const TONES: Record<string, Tone> = {
  // success
  processed: "ok", approved: "ok", delivered: "ok", reconciled: "ok", completed: "ok", success: "ok",
  active: "ok", resolved: "ok", succeeded: "ok", valid: "ok", auto_approvable: "ok", proceed: "ok",
  HIGH: "ok", COMPLETE: "ok", EXACT: "ok", cleared: "ok", auto_resolved: "ok",
  // attention
  review_required: "warn", in_review: "warn", retry_scheduled: "warn", rate_limited: "warn", claimed: "warn",
  duplicate: "warn", replayed: "warn", unknown: "warn", draft: "warn", missing: "warn", transient: "warn", open: "warn", warning: "warn",
  proceed_with_flag: "warn", hold: "warn", MEDIUM: "warn", INCOMPLETE: "warn", PARTIAL_EXCERPT: "warn", INDETERMINATE: "warn",
  CLOSEST: "warn", UNKNOWN: "warn", KNOWN_UNSUPPORTED: "warn", not_checked: "neutral",
  // failure
  failed: "fail", rejected: "fail", dead_lettered: "fail", conflict: "fail", permanent: "fail", auth: "fail",
  invalid: "fail", denied: "fail", LOW: "fail", error: "fail",
  // in motion
  received: "info", queued: "info", processing: "info", in_flight: "info", ready: "info", ready_for_delivery: "info",
  accepted: "info", authenticated: "info", running: "info",
};

const MACHINE_LABEL: Record<Machine, string> = {
  document: "Status", processing: "Processing", review: "Review", delivery: "Delivery", event: "Event",
  task: "Task", attempt: "Attempt", schema: "Schema", outcome: "Outcome",
  routing: "Routing", grade: "Grade", field: "Validation", completeness: "Completeness", identity: "Identity",
  run: "Run", finding: "Finding", severity: "Severity",
};

export function StatusBadge({ machine, value, showMachine = false }: { machine: Machine; value: string; showMachine?: boolean }) {
  const tone = TONES[value] ?? "neutral";
  return (
    <span className={`badge badge-${tone}`} data-state={value}>
      {showMachine ? (
        <>
          <span className="badge-machine">{MACHINE_LABEL[machine]}:</span> {stateLabel(value)}
        </>
      ) : (
        <>
          <span className="sr-only">{MACHINE_LABEL[machine]}: </span>
          {stateLabel(value)}
        </>
      )}
    </span>
  );
}
