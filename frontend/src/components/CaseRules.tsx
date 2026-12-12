import { useId, useState } from "react";
import { Field } from "./Field";
import { evaluateCase, listActions, listEvaluations, settleAction, type CaseDetail } from "../api/mortgage";
import { useAuth } from "../auth/AuthContext";
import { InlineError, Loading } from "./States";
import { stateLabel } from "./format";
import { Time } from "./Time";
import { useToast } from "./Toast";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";

function describe(action: string, params: Record<string, unknown>): string {
  if (action === "request_document") return `Request document: ${stateLabel(String(params.document_type))}`;
  if (action === "advance_stage") return `Advance stage to ${stateLabel(String(params.stage))}`;
  return `Flag exception: ${String(params.reason_code)}`;
}

export function RulesPanel({ data, onChanged }: { data: CaseDetail; onChanged: () => void }) {
  const id = useId();
  const { can } = useAuth();
  const notify = useToast();
  const [asOf, setAsOf] = useState("");
  const evals = useResource(() => listEvaluations(data.id), [data.id]);
  const actions = useResource(() => listActions(data.id), [data.id]);
  const run = useMutation(evaluateCase);
  const settle = useMutation(settleAction);

  async function evaluate() {
    const res = await run.run(data.id, asOf || undefined);
    if (!res.ok) return;
    const matched = res.value.body.filter((e) => e.matched).length;
    notify("Rules evaluated", `${res.value.body.length} applicable, ${matched} matched`);
    evals.refresh();
    actions.refresh();
  }
  async function decide(actionId: string, execute: boolean) {
    const res = await settle.run(actionId, execute, "");
    if (!res.ok) return;
    notify(execute ? "Action executed" : "Action dismissed");
    actions.refresh();
    evals.refresh();
    onChanged();
  }

  const open = actions.state.kind === "loaded" ? actions.state.data : [];
  const recent = evals.state.kind === "loaded" ? evals.state.data.slice(0, 8) : [];
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Rules &amp; proposed actions</h2>
      <p className="muted small">
        Approved rules are evaluated deterministically against this case. A matched rule only <em>proposes</em> an action; nothing runs until
        an authorized person executes it. Every evaluation records the rule version and the facts it used.
      </p>
      {can("workflows:execute") && (
        <div className="inline-form">
          <Field label="As of date (optional)">
            {(p) => (<input {...p} type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />)}
          </Field>
          <button type="button" className="btn-primary" disabled={run.pending} onClick={evaluate}>
            {run.pending ? "Evaluating…" : "Evaluate rules"}
          </button>
        </div>
      )}
      <InlineError error={run.error} />
      <h3>Proposed actions</h3>
      {actions.state.kind === "loading" && <Loading />}
      {actions.state.kind === "loaded" && open.length === 0 && <p className="muted">No actions proposed yet.</p>}
      <ul className="stack">
        {open.map((a) => (
          <li key={a.id} className="record">
            <div className="record-head">
              <strong>{describe(a.action_type, a.params)}</strong>
              <span className={`badge ${a.status === "proposed" ? "badge-warn" : a.status === "executed" ? "badge-ok" : "badge-neutral"}`}>
                {stateLabel(a.status)}
              </span>
              <span className="muted small">
                <Time iso={a.created_at} />
              </span>
            </div>
            {a.status === "proposed" && can("workflows:execute") && (
              <div className="badge-row">
                <button type="button" disabled={settle.pending} onClick={() => decide(a.id, true)}>
                  Execute
                </button>
                <button type="button" disabled={settle.pending} onClick={() => decide(a.id, false)}>
                  Dismiss
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
      <InlineError error={settle.error} />
      <h3>Recent evaluations</h3>
      {recent.length === 0 ? (
        <p className="muted">None yet.</p>
      ) : (
        <ul className="stack">
          {recent.map((e) => (
            <li key={e.id}>
              <details>
                <summary>
                  {e.rule_code} v{e.version_number}{" "}
                  <span className={`badge ${e.matched ? "badge-ok" : "badge-neutral"}`}>{e.matched ? "Matched" : "No match"}</span>{" "}
                  <span className="muted small">
                    as of {e.effective_date} · <Time iso={e.evaluated_at} />
                  </span>
                </summary>
                <ul className="small">
                  {e.trace.map((t, i) => (
                    <li key={i}>
                      <code>{t.fact}</code> {t.op}
                      {t.expected !== undefined && <> {JSON.stringify(t.expected)}</>} — {t.present ? <>was <code>{JSON.stringify(t.actual)}</code></> : "not known"} →{" "}
                      {t.result ? "true" : "false"}
                    </li>
                  ))}
                </ul>
              </details>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
