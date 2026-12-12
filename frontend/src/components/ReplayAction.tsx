import { useRef, useState } from "react";
import { newIdempotencyKey, type ApiResponse } from "../api/client";
import { ConfirmDialog } from "./ConfirmDialog";
import { InlineError } from "./States";
import { useToast } from "./Toast";
import { useMutation } from "../hooks/useMutation";

const STALE_CODES = new Set(["conflict_stale_version", "not_eligible", "not_replayable", "payload_purged"]);

/**
 * Operator replay with a required reason. The idempotency key is fixed for the lifetime of
 * one dialog, so a double click or a client retry cannot create two replays.
 */
export function ReplayAction({
  what,
  eligible,
  eligibilityReason,
  explanation,
  replay,
  doneDetail = "Re-queued with the original idempotency key. Watch the attempt history for the outcome.",
  onDone,
}: {
  what: string;
  eligible: boolean;
  eligibilityReason: string;
  explanation: string;
  replay: (reason: string, idempotencyKey: string) => Promise<ApiResponse<unknown>>;
  doneDetail?: string;
  onDone: () => void;
}) {
  const notify = useToast();
  const [open, setOpen] = useState(false);
  const key = useRef(newIdempotencyKey());
  const run = useMutation(replay);

  async function confirm(reason: string) {
    const res = await run.run(reason, key.current);
    if (!res.ok) {
      // The record changed or is no longer replayable: reload so eligibility is current.
      if (res.error?.code && STALE_CODES.has(res.error.code)) onDone();
      return;
    }
    setOpen(false);
    notify(`${what} replay accepted`, doneDetail);
    onDone();
  }

  return (
    <div className="replay">
      <p>
        <strong>Replay eligibility:</strong> {eligible ? "Eligible" : "Not eligible"} · {eligibilityReason}
      </p>
      <button
        type="button"
        className="btn-primary"
        disabled={!eligible || run.pending}
        onClick={() => {
          key.current = newIdempotencyKey();
          run.reset();
          setOpen(true);
        }}
      >
        Replay…
      </button>
      {!open && <InlineError error={run.error} />}
      <ConfirmDialog
        open={open}
        title={`Replay this ${what.toLowerCase()}?`}
        confirmLabel="Replay"
        reason={{ label: "Reason for replay", minLength: 10 }}
        pending={run.pending}
        error={run.error?.message}
        onConfirm={(r) => void confirm(r)}
        onCancel={() => setOpen(false)}
      >
        <p>{explanation}</p>
      </ConfirmDialog>
    </div>
  );
}
