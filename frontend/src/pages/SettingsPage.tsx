import { useId, useState, type FormEvent } from "react";
import { Field } from "../components/Field";
import { Link } from "react-router";
import { isMockLayerActive } from "../api/mockStatus";
import { getSimStatus, listDeliveries, listRoles, listUsers, setSimScenario, setUserRoles } from "../api/endpoints";
import { SIM_MODES, type SimMode, type UserOut } from "../api/types";
import { useAuth, useMe } from "../auth/AuthContext";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { RefreshButton } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { ErrorState, Loading } from "../components/States";
import { shortId, stateLabel } from "../components/format";
import { StatusBadge } from "../components/StatusBadge";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useMutation } from "../hooks/useMutation";
import { usePolling } from "../hooks/usePolling";
import { useResource } from "../hooks/useResource";
import { IN_PROGRESS } from "./columns";
import { applyTheme, readTheme, type ThemePref } from "../theme";
import { TableWrap } from "../components/TableWrap";

export function SettingsPage() {
  const me = useMe();
  const { can } = useAuth();
  const [theme, setTheme] = useState<ThemePref>(readTheme);
  const themeId = useId();
  return (
    <>
      <PageHeader title="Settings & demo scenarios" />
      <section className="card" aria-labelledby="st-profile">
        <h2 id="st-profile">Your session</h2>
        <dl className="kv">
          <dt>Name</dt>
          <dd>{me.display_name}</dd>
          <dt>Email</dt>
          <dd>{me.email}</dd>
          <dt>Tenant</dt>
          <dd><code>{me.tenant_id}</code></dd>
          <dt>Roles</dt>
          <dd>{me.roles.length ? me.roles.map(stateLabel).join(", ") : "None"}</dd>
          <dt>Permissions</dt>
          <dd>
            {me.permissions.map((p) => (
              <code key={p} className="chip">{p}</code>
            ))}
            <div className="muted small">The console hides controls you lack; the server enforces every permission regardless.</div>
          </dd>
        </dl>
      </section>
      <section className="card" aria-labelledby="st-display">
        <h2 id="st-display">Display</h2>
        <div className="field">
          <label htmlFor={themeId}>Theme</label>
          <select
            id={themeId}
            value={theme}
            onChange={(e) => {
              const v = e.target.value as ThemePref;
              setTheme(v);
              applyTheme(v);
            }}
          >
            <option value="system">Match system</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </div>
        <p className="muted small">Times are shown in your browser's time zone; hover a time to see the stored UTC value.</p>
      </section>
      <section className="card" aria-labelledby="st-env">
        <h2 id="st-env">Environment</h2>
        <dl className="kv">
          <dt>API base</dt>
          <dd><code>{import.meta.env.VITE_API_BASE ?? "/api/v1"}</code></dd>
          <dt>Mock API layer</dt>
          <dd>
            {isMockLayerActive()
              ? "On. Endpoints the backend has not built yet are answered with seeded synthetic data, and every such section is labelled “Mock data”."
              : "Off. Every request goes to the real API."}
          </dd>
          <dt>Data</dt>
          <dd>All documents, people and companies in this environment are fictional.</dd>
        </dl>
      </section>
      {can("users:read") && <UsersAndRoles />}
      {can("demo:manage") && <DemoScenarios />}
    </>
  );
}

const MODE_HELP: Record<SimMode, string> = {
  success: "Partner accepts and returns a receipt.",
  rate_limited: "Partner answers 429 with Retry-After; delivery is rescheduled.",
  server_error: "Partner answers a 5xx; delivery retries with backoff.",
  slow: "Partner responds after a delay, near the client timeout.",
  connection_reset: "Transport failure before a complete response.",
  invalid_response: "Partner commits, then answers with an invalid body; the outcome is unknown and the retry must reuse the key.",
  auth_failure: "Partner answers 401; dead-lettered for investigation, no blind retry.",
  outage: "Partner answers 503 until changed or until the duration ends; exercises the retry-age limit.",
  commit_then_timeout: "Partner commits the claim, then the response times out; the retry must not create a duplicate.",
};

function UsersAndRoles() {
  const { can } = useAuth();
  const me = useMe();
  const users = useResource(() => listUsers(), []);
  const roles = useResource(() => listRoles(), []);
  const [editing, setEditing] = useState<UserOut | null>(null);
  return (
    <section className="card" aria-labelledby="st-users">
      <div className="card-header">
        <h2 id="st-users">Users and access</h2>
        <RefreshButton resource={users} />
      </div>
      <DataSourceBanner sources={[users.state.kind === "loaded" ? users.state.source : undefined]} endpoint="GET /users" milestone="M03" />
      {users.state.kind === "loading" && <Loading />}
      {users.state.kind === "error" && <ErrorState message={users.state.message} onRetry={users.refresh} />}
      {users.state.kind === "loaded" && (
        <div className="table-wrap">
          <TableWrap label="Users in this tenant table">
            <table>
              <caption className="sr-only">Users in this tenant</caption>
              <thead>
                <tr>
                  <th scope="col">User</th>
                  <th scope="col">Roles</th>
                  <th scope="col">Active</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {users.state.data.map((u) => (
                  <tr key={u.id}>
                    <td>
                      {u.display_name}
                      {u.id === me.user_id && <span className="muted small"> (you)</span>}
                      <div className="muted small">{u.email}</div>
                    </td>
                    <td>{u.roles.length ? u.roles.map(stateLabel).join(", ") : <span className="muted">None</span>}</td>
                    <td>{u.is_active ? "Yes" : "No"}</td>
                    <td>
                      {can("users:manage") && roles.state.kind === "loaded" && (
                        <button type="button" onClick={() => setEditing(u)}>
                          Change roles…
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
        </div>
      )}
      {editing && roles.state.kind === "loaded" && (
        <RoleEditor
          user={editing}
          roles={roles.state.data}
          onClose={(saved) => {
            setEditing(null);
            if (saved) users.refresh();
          }}
        />
      )}
    </section>
  );
}

function RoleEditor({ user, roles, onClose }: { user: UserOut; roles: { name: string; description: string }[]; onClose: (saved: boolean) => void }) {
  const notify = useToast();
  const [chosen, setChosen] = useState<string[]>(user.roles);
  const save = useMutation(setUserRoles);
  async function confirm(reason: string) {
    const res = await save.run(user.id, chosen, reason);
    if (!res.ok) return;
    notify(`Roles updated for ${res.value.body.display_name}`, res.value.body.roles.map(stateLabel).join(", ") || "No roles");
    onClose(true);
  }
  return (
    <ConfirmDialog
      open
      title={`Change roles for ${user.display_name}`}
      confirmLabel="Save roles"
      reason={{ label: "Reason for the change", minLength: 3 }}
      pending={save.pending}
      error={save.error?.message}
      onConfirm={(r) => void confirm(r)}
      onCancel={() => onClose(false)}
    >
      <fieldset disabled={save.pending}>
        <legend>Roles</legend>
        {roles.map((r) => (
          <label key={r.name} className="radio-row">
            <input
              type="checkbox"
              checked={chosen.includes(r.name)}
              onChange={(e) => setChosen(e.target.checked ? [...chosen, r.name] : chosen.filter((x) => x !== r.name))}
            />
            <span>
              <strong>{stateLabel(r.name)}</strong> <span className="muted small">{r.description}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <p className="muted small">Role changes are audited. The server refuses changes that would remove your own administrator role.</p>
    </ConfirmDialog>
  );
}

function DemoScenarios() {
  const id = useId();
  const notify = useToast();
  const status = useResource(() => getSimStatus(), []);
  const save = useMutation(setSimScenario);
  const [mode, setMode] = useState<SimMode>("success");
  const [failCount, setFailCount] = useState("");
  const [duration, setDuration] = useState("");
  const [retryAfter, setRetryAfter] = useState("2");
  const [statusCode, setStatusCode] = useState<500 | 502 | 503 | 504>(500);
  const [delayMs, setDelayMs] = useState("12000");
  const [confirming, setConfirming] = useState(false);
  const [armedAt, setArmedAt] = useState(0);
  const { can } = useAuth();

  function submit(e: FormEvent) {
    e.preventDefault();
    setConfirming(true);
  }

  async function confirm() {
    const res = await save.run({
      mode,
      fail_count: failCount ? Number(failCount) : null,
      duration_s: duration ? Number(duration) : null,
      ...(mode === "rate_limited" ? { retry_after_s: Number(retryAfter) } : {}),
      ...(mode === "server_error" ? { status_code: statusCode } : {}),
      ...(mode === "slow" || mode === "commit_then_timeout" ? { delay_ms: Number(delayMs) } : {}),
    });
    if (!res.ok) return;
    setConfirming(false);
    setArmedAt(Date.now());
    notify(`Partner scenario set: ${stateLabel(res.value.body?.mode ?? "success")}`, "Confirmed by the server.");
    status.refresh();
  }

  const scenario = status.state.kind === "loaded" ? status.state.data.scenario : null;
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <div className="card-header">
        <h2 id={`${id}-h`}>Failure laboratory (simulated partner)</h2>
        <RefreshButton resource={status} />
      </div>
      <p className="muted small">
        Controls the local simulated claims API. The partner refuses fault injection unless it runs in a local or test environment with fault
        injection enabled. The browser never holds the partner's API token: these controls go through a server-side endpoint.
      </p>
      <DataSourceBanner sources={[status.state.kind === "loaded" ? status.state.source : undefined]} endpoint="GET /demo/partner-status (proxy to /sim/partner)" milestone="M09" />
      {status.state.kind === "loading" && <Loading />}
      {status.state.kind === "error" && <ErrorState message={status.state.message} onRetry={status.refresh} />}
      {status.state.kind === "loaded" && (
        <p>
          Current scenario: <strong>{scenario && scenario.active ? stateLabel(scenario.mode) : "Success (no fault)"}</strong>
          {scenario?.remaining_failures != null && ` (${scenario.remaining_failures} failures remaining)`}
          {scenario?.expires_at && (
            <>
              {" "}
              until <Time iso={scenario.expires_at} />
            </>
          )}
          {". "}
          {status.state.data.claims_total} claims recorded, {status.state.data.requests_total} requests seen
          {Object.keys(status.state.data.requests_by_outcome).length > 0 &&
            ` (${Object.entries(status.state.data.requests_by_outcome)
              .map(([k, v]) => `${v} ${stateLabel(k).toLowerCase()}`)
              .join(", ")})`}
          .{" "}
          {status.state.data.duplicate_external_document_ids.length === 0 ? (
            <span className="notice-ok">No duplicate claims at the partner.</span>
          ) : (
            <strong className="alert">Duplicate claims at the partner: {status.state.data.duplicate_external_document_ids.join(", ")}</strong>
          )}
        </p>
      )}
      {status.state.kind === "loaded" && !status.state.data.fault_injection_enabled && (
        <p className="notice" role="note">Fault injection is disabled on the simulated partner, so only the success scenario can be used.</p>
      )}
      <form className="stack" onSubmit={submit}>
        <fieldset disabled={save.pending}>
          <legend>Next behaviour</legend>
          {SIM_MODES.map((m) => (
            <label key={m} className="radio-row">
              <input type="radio" name="mode" value={m} checked={mode === m} onChange={() => setMode(m)} />
              <span>
                <strong>{stateLabel(m)}</strong> <span className="muted small">{MODE_HELP[m]}</span>
              </span>
            </label>
          ))}
        </fieldset>
        {mode !== "success" && (
          <div className="form-grid">
            <Field label="Recover after this many requests (optional)">
              {(p) => (<input {...p} type="number" min={1} max={10000} value={failCount} onChange={(e) => setFailCount(e.target.value)} />)}
            </Field>
            <Field label="Recover after this many seconds (optional)">
              {(p) => (<input {...p} type="number" min={1} max={86400} value={duration} onChange={(e) => setDuration(e.target.value)} />)}
            </Field>
            {mode === "rate_limited" && (
              <Field label="Retry-After the partner sends (seconds)">
                {(p) => (<input {...p} type="number" min={0} max={3600} value={retryAfter} onChange={(e) => setRetryAfter(e.target.value)} />)}
              </Field>
            )}
            {(mode === "slow" || mode === "commit_then_timeout") && (
              <Field
                label="Response delay (milliseconds)"
                hint="To make the delivery time out, use more than its read timeout (10 seconds by default). The partner caps delays at its configured maximum."
              >
                {(p) => <input {...p} type="number" min={0} max={30000} step={500} value={delayMs} onChange={(e) => setDelayMs(e.target.value)} />}
              </Field>
            )}
            {mode === "server_error" && (
              <Field label="Status code">
                {(p) => (<select {...p} value={statusCode} onChange={(e) => setStatusCode(Number(e.target.value) as 500 | 502 | 503 | 504)}>
                  {[500, 502, 503, 504].map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>)}
              </Field>
            )}
          </div>
        )}
        <button type="submit" className="btn-primary" disabled={save.pending}>
          Apply scenario…
        </button>
      </form>
      {can("deliveries:read") && <WatchDeliveries onTick={status.refresh} armedAt={armedAt} onArm={() => setArmedAt(Date.now())} />}
      {status.state.kind === "loaded" && (
        <>
          <h3>Receipts recorded by the partner</h3>
          {status.state.data.receipts.length === 0 ? (
            <p className="muted">None.</p>
          ) : (
            <TableWrap label="Partner receipts table">
              <table>
                <caption className="sr-only">Partner receipts</caption>
                <thead>
                  <tr>
                    <th scope="col">Claim number</th>
                    <th scope="col">Idempotency key</th>
                    <th scope="col">Received</th>
                  </tr>
                </thead>
                <tbody>
                  {status.state.data.receipts.map((r) => (
                    <tr key={r.claim_number}>
                      <td>{r.claim_number}</td>
                      <td><code>{r.idempotency_key.slice(0, 12)}…</code></td>
                      <td><Time iso={r.received_at} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableWrap>
          )}
        </>
      )}
      <ConfirmDialog
        open={confirming}
        title={`Switch the partner to “${stateLabel(mode)}”?`}
        confirmLabel="Apply"
        pending={save.pending}
        error={save.error?.message}
        onConfirm={() => void confirm()}
        onCancel={() => setConfirming(false)}
      >
        <p>{MODE_HELP[mode]} This affects every delivery to the simulated partner until changed.</p>
      </ConfirmDialog>
    </section>
  );
}

const WATCH_MS = 3 * 60_000;

/**
 * Steps 2 and 3 of the failure lab: approve a claim, then watch its delivery react to the
 * chosen scenario. Polls while a recent delivery is still being worked on, and for a few
 * minutes after a scenario is applied, so a delivery created elsewhere shows up too.
 */
function WatchDeliveries({ onTick, armedAt, onArm }: { onTick: () => void; armedAt: number; onArm: () => void }) {
  const id = useId();
  const recent = useResource(() => listDeliveries({ limit: 5 }), []);
  const busy = recent.state.kind === "loaded" && recent.state.data.items.some((d) => IN_PROGRESS.includes(d.state));
  const [now, setNow] = useState(() => Date.now());
  const armed = now - armedAt < WATCH_MS;
  usePolling(() => {
    setNow(Date.now());
    recent.refresh();
    onTick();
  }, busy || armed);
  return (
    <div className="watch">
      <div className="card-header">
        <h3 id={`${id}-h`}>Watch deliveries</h3>
        <RefreshButton resource={recent} />
      </div>
      <ol className="small">
        <li>Choose a scenario above and apply it.</li>
        <li>
          Approve a claim in the <Link to="/reviews">review workbench</Link>. Approval creates its delivery.
        </li>
        <li>Watch the delivery below. It refreshes every 2 seconds while the worker is still retrying, and stops when it settles.</li>
      </ol>
      {recent.state.kind === "loading" && <Loading />}
      {recent.state.kind === "error" && <ErrorState message={recent.state.message} onRetry={recent.refresh} />}
      {recent.state.kind === "loaded" &&
        (recent.state.data.items.length === 0 ? (
          <p className="muted">No deliveries yet.</p>
        ) : (
          <TableWrap label="Recent deliveries table">
            <table aria-labelledby={`${id}-h`}>
              <thead>
                <tr>
                  <th scope="col">Delivery</th>
                  <th scope="col">State</th>
                  <th scope="col">Attempts</th>
                  <th scope="col">Last result</th>
                  <th scope="col" className="secondary">Next attempt</th>
                </tr>
              </thead>
              <tbody>
                {recent.state.data.items.map((d) => (
                  <tr key={d.id}>
                    <td><Link to={`/deliveries/${d.id}`}>Document {shortId(d.document_id)}</Link></td>
                    <td><StatusBadge machine="delivery" value={d.state} /></td>
                    <td>{d.attempts} / {d.max_attempts}</td>
                    <td>
                      {d.last_status_code ? `HTTP ${d.last_status_code}` : "—"}
                      {d.last_outcome && ` · ${stateLabel(d.last_outcome).toLowerCase()}`}
                    </td>
                    <td className="secondary">{d.next_attempt_at ? <Time iso={d.next_attempt_at} /> : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
        ))}
      <p className="muted small" role="status">
        {busy
          ? "Watching: a delivery is still in progress."
          : armed
            ? "Watching for new deliveries for a few minutes after the scenario change."
            : "Not watching. "}
        {!busy && !armed && (
          <button type="button" className="link-button" onClick={() => { setNow(Date.now()); onArm(); }}>
            Watch for 3 minutes
          </button>
        )}
      </p>
    </div>
  );
}
