import { useCallback, useEffect, useState } from "react";
import { ApiError, apiGet } from "../api/client";
import { TableWrap } from "./TableWrap";

type CheckStatus = "ok" | "fail" | "degraded";

interface ReadyReport {
  status: CheckStatus;
  checks: Record<string, { status: CheckStatus; required: boolean; error?: string; impact?: string }>;
}

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string; correlationId?: string | null }
  | { kind: "loaded"; health: string; version: string; ready: ReadyReport; checkedAt: Date };

const LABEL: Record<CheckStatus, string> = { ok: "Operational", degraded: "Degraded", fail: "Unavailable" };

export function SystemStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });

  const load = useCallback(async () => {
    setState({ kind: "loading" });
    try {
      const [health, ready] = await Promise.all([
        apiGet<{ status: string; version: string }>("/health"),
        apiGet<ReadyReport>("/ready", { acceptErrorBodyWithKey: "checks" }),
      ]);
      setState({
        kind: "loaded",
        health: health.body.status,
        version: health.body.version,
        ready: ready.body,
        checkedAt: new Date(),
      });
    } catch (e) {
      const err = e instanceof ApiError ? e.problem : null;
      setState({
        kind: "error",
        message: err ? err.title : "The API could not be reached.",
        correlationId: err?.correlation_id,
      });
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <section className="card" aria-labelledby="status-heading">
      <div className="card-header">
        <h2 id="status-heading">System status</h2>
        <button type="button" onClick={() => void load()} disabled={state.kind === "loading"}>
          {state.kind === "loading" ? "Checking…" : "Refresh"}
        </button>
      </div>
      {state.kind === "loading" && <p role="status">Checking services…</p>}
      {state.kind === "error" && (
        <div role="alert" className="alert">
          <p>{state.message}</p>
          {state.correlationId && <p className="muted">Reference: {state.correlationId}</p>}
        </div>
      )}
      {state.kind === "loaded" && (
        <>
          <p>
            API <strong>{state.health === "ok" ? "is running" : state.health}</strong> (v{state.version}). Ready to
            accept work:{" "}
            <span className={`badge badge-${state.ready.status}`}>{LABEL[state.ready.status]}</span>
          </p>
          <TableWrap label="Dependency checks table">
            <table>
              <caption className="sr-only">Dependency checks</caption>
              <thead>
                <tr>
                  <th scope="col">Dependency</th>
                  <th scope="col">Required</th>
                  <th scope="col">Status</th>
                  <th scope="col">Notes</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(state.ready.checks).map(([name, c]) => (
                  <tr key={name}>
                    <td>{name}</td>
                    <td>{c.required ? "Yes" : "No"}</td>
                    <td>
                      <span className={`badge badge-${c.status}`}>{LABEL[c.status]}</span>
                    </td>
                    <td className="muted">{c.impact ?? c.error ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
          <p className="muted">Checked at {state.checkedAt.toLocaleTimeString()}</p>
        </>
      )}
    </section>
  );
}
