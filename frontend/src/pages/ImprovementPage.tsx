import { useId, useState, type FormEvent } from "react";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { Field, FormActions } from "../components/Field";
import {
  createProposal,
  listProposals,
  listRules,
  monitorProposal,
  releaseProposal,
  replayProposal,
  rollbackProposal,
  type MonitorSide,
  type Proposal,
  type RuleVersion,
} from "../api/mortgage";
import { useAuth } from "../auth/AuthContext";
import { RefreshButton } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { Empty, ErrorState, InlineError, Loading } from "../components/States";
import { stateLabel } from "../components/format";
import { Time } from "../components/Time";
import { useToast } from "../components/Toast";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";

type Monitor = { baseline?: MonitorSide; candidate?: MonitorSide };
const cls = (s: string) => (s === "released" ? "badge-ok" : s === "rolled_back" ? "badge-fail" : s === "replayed" ? "badge-info" : "badge-neutral");

export function ImprovementPage() {
  const { can } = useAuth();
  const proposals = useResource(() => listProposals(), []);
  const rules = useResource(() => listRules(), []);
  return (
    <>
      <PageHeader
        title="Improvement & replay"
        description="Candidate rule versions are replayed against historical cases with no side effects, then released only after a second person approves. Every release can be rolled back; rollback restores the old behaviour as a new version, so history is never edited."
        actions={<RefreshButton resource={proposals} />}
      />
      {can("improvement:propose") && rules.state.kind === "loaded" && <NewProposal rules={rules.state.data} onCreated={proposals.refresh} />}
      {proposals.state.kind === "loading" && <Loading />}
      {proposals.state.kind === "error" && <ErrorState message={proposals.state.message} onRetry={proposals.refresh} />}
      {proposals.state.kind === "loaded" && proposals.state.data.length === 0 && <Empty title="No proposals yet">Create a candidate rule version first, then propose it here.</Empty>}
      {proposals.state.kind === "loaded" && proposals.state.data.map((p) => <ProposalCard key={p.id} proposal={p} onChanged={proposals.refresh} />)}
    </>
  );
}

function NewProposal({ rules, onCreated }: { rules: RuleVersion[]; onCreated: () => void }) {
  const id = useId();
  const notify = useToast();
  const open = rules.filter((r) => r.status === "draft" || r.status === "pending_approval");
  const live = rules.filter((r) => r.status === "approved");
  const [title, setTitle] = useState("");
  const [why, setWhy] = useState("");
  const [cand, setCand] = useState("");
  const [base, setBase] = useState("");
  const create = useMutation(createProposal);
  async function submit(e: FormEvent) {
    e.preventDefault();
    const r = await create.run({ title, rationale: why, candidate_rule_version_id: cand, baseline_rule_version_id: base || null });
    if (r.ok) {
      notify("Proposal created", title);
      setTitle("");
      setWhy("");
      onCreated();
    }
  }
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>New proposal</h2>
      <form className="form" onSubmit={submit}>
        <div className="form-grid">
          <Field label="Title" required>
            {(p) => <input {...p} value={title} onChange={(e) => setTitle(e.target.value)} />}
          </Field>
          <Field label="Why (evidence-based rationale)" required>
            {(p) => <input {...p} value={why} onChange={(e) => setWhy(e.target.value)} />}
          </Field>
          <Field label="Candidate (draft or submitted)" required hint="The new rule version to test.">
            {(p) => (
              <select {...p} value={cand} onChange={(e) => setCand(e.target.value)}>
                <option value="">Choose…</option>
                {open.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.rule_code} v{r.version_number} ({stateLabel(r.status)})
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Baseline it replaces (same rule)" hint="Leave empty for a brand-new rule.">
            {(p) => (
              <select {...p} value={base} onChange={(e) => setBase(e.target.value)}>
                <option value="">None (new rule)</option>
                {live.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.rule_code} v{r.version_number}
                  </option>
                ))}
              </select>
            )}
          </Field>
        </div>
        <FormActions>
          <button type="submit" className="btn-primary" disabled={create.pending || !cand}>
            Create proposal
          </button>
        </FormActions>
      </form>
      <InlineError error={create.error} />
    </section>
  );
}

function ProposalCard({ proposal: p, onChanged }: { proposal: Proposal; onChanged: () => void }) {
  const { can } = useAuth();
  const notify = useToast();
  const [stage, setStage] = useState("");
  const [showMonitor, setShowMonitor] = useState(false);
  const [rollingBack, setRollingBack] = useState(false);
  const monitor = useResource(() => (showMonitor ? monitorProposal(p.id) : Promise.resolve({ status: 200, body: {} as Monitor, source: "live" as const, correlationId: null })), [p.id, showMonitor, p.status]);
  const replay = useMutation(replayProposal);
  const release = useMutation(releaseProposal);
  const rollback = useMutation(rollbackProposal);
  const latest = p.replays[0];

  async function go(run: () => Promise<{ ok: boolean }>, message: string) {
    const r = await run();
    if (r.ok) {
      notify(message);
      onChanged();
    }
  }
  return (
    <section className="card">
      <div className="record-head">
        <h2>{p.title}</h2>
        <span className={`badge ${cls(p.status)}`}>{stateLabel(p.status)}</span>
        <span className="muted small">
          {p.rule_code}: {p.baseline_version ? `v${p.baseline_version} → ` : "new → "}v{p.candidate_version} · <Time iso={p.created_at} />
        </span>
      </div>
      <p>{p.rationale}</p>
      {latest && (
        <div className="small">
          <strong>Latest replay</strong> (as of {latest.as_of}): {latest.summary.cases} cases, {latest.summary.changed} changed,{" "}
          {latest.summary.newly_matched} newly matched, {latest.summary.no_longer_matched} no longer matched ·{" "}
          {latest.summary.candidate_tests_passing ? <span className="badge badge-ok">candidate tests pass</span> : <span className="badge badge-fail">candidate tests failing</span>}
        </div>
      )}
      {p.releases.map((r) => (
        <div key={r.id} className="small">
          <span className="badge badge-neutral">{stateLabel(r.kind)}</span> <Time iso={r.created_at} /> {r.note && `— ${r.note}`}
        </div>
      ))}
      <div className="badge-row">
        {(p.status === "draft" || p.status === "replayed") && can("improvement:propose") && (
          <>
            <input aria-label="Replay only cases at stage" placeholder="stage filter (optional)" value={stage} onChange={(e) => setStage(e.target.value)} />
            <button type="button" disabled={replay.pending} onClick={() => go(() => replay.run(p.id, stage || null), "Replay complete")}>
              Run replay
            </button>
          </>
        )}
        {p.status === "replayed" && can("improvement:approve") && (
          <button type="button" className="btn-primary" disabled={release.pending} onClick={() => go(() => release.run(p.id, ""), "Released")}>
            Approve &amp; release
          </button>
        )}
        {p.status === "released" && can("improvement:approve") && (
          <button type="button" className="btn-danger" disabled={rollback.pending} onClick={() => setRollingBack(true)}>
            Roll back
          </button>
        )}
        <button type="button" onClick={() => setShowMonitor((v) => !v)}>
          {showMonitor ? "Hide" : "Show"} live monitoring
        </button>
      </div>
      <InlineError error={replay.error ?? release.error} />
      <ConfirmDialog
        open={rollingBack}
        title={`Roll back ${p.title}?`}
        tone="danger"
        confirmLabel="Roll back"
        reason={{ label: "Reason for rolling back", minLength: 3 }}
        pending={rollback.pending}
        error={rollback.error?.message ?? null}
        onCancel={() => setRollingBack(false)}
        onConfirm={(reason) =>
          void go(async () => {
            const r = await rollback.run(p.id, reason);
            if (r.ok) setRollingBack(false);
            return r;
          }, "Rolled back")
        }
      >
        <p>The candidate is retired and the baseline behaviour returns as a new approved version. History is kept.</p>
      </ConfirmDialog>
      {showMonitor && monitor.state.kind === "loaded" && (
        <div className="small">
          {(["baseline", "candidate"] as const).map((k) => {
            const m = monitor.state.kind === "loaded" ? monitor.state.data[k] : undefined;
            return m ? (
              <div key={k}>
                <strong>{stateLabel(k)}</strong>: {m.evaluations} evaluations, {m.matched} matched · actions {JSON.stringify(m.actions)} · dismissal rate{" "}
                {m.dismissal_rate === null ? "n/a" : `${Math.round(m.dismissal_rate * 100)}%`}
              </div>
            ) : null;
          })}
        </div>
      )}
    </section>
  );
}
