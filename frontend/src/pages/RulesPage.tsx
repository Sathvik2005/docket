import { useId, useState, type FormEvent } from "react";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { Field, FormActions } from "../components/Field";
import {
  addGuidelineSection,
  addRuleTest,
  createGuidelineSource,
  createGuidelineVersion,
  createRule,
  createRuleVersion,
  decideRule,
  listGuidelines,
  listRules,
  retireRule,
  runRuleTests,
  setGuidelineStatus,
  submitRule,
  type GuidelineSource,
  type RuleVersion,
} from "../api/mortgage";
import { useAuth } from "../auth/AuthContext";
import { RefreshButton } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { ErrorState, InlineError, Loading } from "../components/States";
import { stateLabel } from "../components/format";
import { useToast } from "../components/Toast";
import { useMutation } from "../hooks/useMutation";
import { useResource } from "../hooks/useResource";

const TEMPLATE = JSON.stringify(
  {
    when: {
      all: [
        { fact: "case.stage", op: "eq", value: "verification" },
        { not: { fact: "documents.types", op: "contains", value: "pay_stub" } },
      ],
    },
    then: [{ action: "request_document", params: { document_type: "pay_stub" } }],
  },
  null,
  2,
);
const TEST_TEMPLATE = JSON.stringify({ "case.stage": "verification", "documents.types": [] });

function jsonError(text: string): string | null {
  try {
    const v: unknown = JSON.parse(text);
    return v !== null && typeof v === "object" && !Array.isArray(v) ? null : "Must be a JSON object";
  } catch (e) {
    return e instanceof Error ? e.message : "Not valid JSON";
  }
}

function NewVersionDialog({ source, onClose, onDone }: { source: GuidelineSource | null; onClose: () => void; onDone: () => void }) {
  const notify = useToast();
  const [label, setLabel] = useState("");
  const [from, setFrom] = useState("");
  const create = useMutation(createGuidelineVersion);
  async function confirm() {
    if (!source) return;
    const r = await create.run({ source_id: source.id, label: label.trim(), effective_from: from });
    if (!r.ok) return;
    notify("Guideline version created", label.trim());
    setLabel("");
    setFrom("");
    onDone();
    onClose();
  }
  return (
    <ConfirmDialog
      open={source !== null}
      title={`New version of ${source?.title ?? "source"}`}
      confirmLabel="Create version"
      pending={create.pending}
      blocked={!label.trim() || !from}
      error={create.error?.message ?? null}
      onConfirm={() => void confirm()}
      onCancel={onClose}
    >
      <Field label="Version label" required hint="For example 2026-01.">
        {(p) => <input {...p} maxLength={64} value={label} onChange={(e) => setLabel(e.target.value)} />}
      </Field>
      <Field label="Effective from" required>
        {(p) => <input {...p} type="date" value={from} onChange={(e) => setFrom(e.target.value)} />}
      </Field>
    </ConfirmDialog>
  );
}

function AddTestDialog({ version, onClose, onDone }: { version: RuleVersion | null; onClose: () => void; onDone: () => void }) {
  const notify = useToast();
  const [name, setName] = useState("");
  const [context, setContext] = useState(TEST_TEMPLATE);
  const [expectMatch, setExpectMatch] = useState("yes");
  const add = useMutation(addRuleTest);
  const ctxError = jsonError(context);
  async function confirm() {
    if (!version || ctxError) return;
    const r = await add.run(version.id, { name: name.trim(), context: JSON.parse(context) as Record<string, unknown>, expect_match: expectMatch === "yes" });
    if (!r.ok) return;
    notify("Test added", name.trim());
    setName("");
    setContext(TEST_TEMPLATE);
    onDone();
    onClose();
  }
  return (
    <ConfirmDialog
      open={version !== null}
      title="Add a test case"
      confirmLabel="Add test"
      pending={add.pending}
      blocked={!name.trim() || ctxError !== null}
      error={add.error?.message ?? null}
      onConfirm={() => void confirm()}
      onCancel={onClose}
    >
      <Field label="Test name" required>
        {(p) => <input {...p} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <Field label="Facts (JSON object)" required error={ctxError} hint="The facts the rule is evaluated against, e.g. case.stage.">
        {(p) => <textarea {...p} rows={5} spellCheck={false} value={context} onChange={(e) => setContext(e.target.value)} />}
      </Field>
      <Field label="Expected result">
        {(p) => (
          <select {...p} value={expectMatch} onChange={(e) => setExpectMatch(e.target.value)}>
            <option value="yes">The rule matches</option>
            <option value="no">The rule does not match</option>
          </select>
        )}
      </Field>
    </ConfirmDialog>
  );
}

const statusClass = (s: string) => (s === "approved" ? "badge-ok" : s === "pending_approval" ? "badge-warn" : s === "retired" ? "badge-neutral" : "badge-info");

export function RulesPage() {
  const rules = useResource(() => listRules(), []);
  const guides = useResource(() => listGuidelines(), []);
  const refresh = () => {
    rules.refresh();
    guides.refresh();
  };
  return (
    <>
      <PageHeader
        title="Rules & guidelines"
        description="Versioned guideline sources and the rules built on them. A rule needs a cited, approved guideline section, passing test cases and an approver who is not its author. Rules are data, never code."
        actions={<RefreshButton resource={rules} />}
      />
      {guides.state.kind === "loading" && <Loading />}
      {guides.state.kind === "error" && <ErrorState message={guides.state.message} onRetry={guides.refresh} />}
      {guides.state.kind === "loaded" && <Guidelines sources={guides.state.data} onChanged={refresh} />}
      {rules.state.kind === "loading" && <Loading />}
      {rules.state.kind === "error" && <ErrorState message={rules.state.message} onRetry={rules.refresh} />}
      {rules.state.kind === "loaded" && <Rules rules={rules.state.data} sources={guides.state.kind === "loaded" ? guides.state.data : []} onChanged={refresh} />}
    </>
  );
}

function Guidelines({ sources, onChanged }: { sources: GuidelineSource[]; onChanged: () => void }) {
  const id = useId();
  const { can } = useAuth();
  const notify = useToast();
  const [code, setCode] = useState("");
  const [title, setTitle] = useState("");
  const [authority, setAuthority] = useState("");
  const add = useMutation(createGuidelineSource);
  const [versionFor, setVersionFor] = useState<GuidelineSource | null>(null);
  const sec = useMutation(addGuidelineSection);
  const status = useMutation(setGuidelineStatus);
  const [ref, setRef] = useState("");
  const [secTitle, setSecTitle] = useState("");
  const [summary, setSummary] = useState("");

  async function submitSource(e: FormEvent) {
    e.preventDefault();
    const r = await add.run({ code, title, authority });
    if (r.ok) {
      notify("Source added", code);
      setCode("");
      setTitle("");
      setAuthority("");
      onChanged();
    }
  }
  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Guideline sources</h2>
      {sources.length === 0 && <p className="muted">No guideline sources yet. Add the authoritative source your rules will cite.</p>}
      {sources.map((s) => (
        <div key={s.id} className="record">
          <div className="record-head">
            <strong>{s.title}</strong> <span className="muted small">{s.authority} · {s.code}</span>
          </div>
          {s.versions.map((v) => (
            <div key={v.id}>
              <span className={`badge ${statusClass(v.status)}`}>{stateLabel(v.status)}</span> {v.label}{" "}
              <span className="muted small">effective {v.effective_from}</span>
              <ul className="small">
                {v.sections.map((x) => (
                  <li key={x.id}>
                    <strong>{x.section_ref}</strong> {x.title}: {x.summary}
                  </li>
                ))}
              </ul>
              {v.status === "draft" && can("knowledge:manage") && (
                <form
                  className="inline-form"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    const r = await sec.run(v.id, { section_ref: ref, title: secTitle, summary });
                    if (r.ok) {
                      setRef("");
                      setSecTitle("");
                      setSummary("");
                      onChanged();
                    }
                  }}
                >
                  <input aria-label="Section reference" required placeholder="Section ref" value={ref} onChange={(e) => setRef(e.target.value)} />
                  <input aria-label="Section title" required placeholder="Title" value={secTitle} onChange={(e) => setSecTitle(e.target.value)} />
                  <input aria-label="Summary in your own words" required maxLength={600} placeholder="Summary (own words)" value={summary} onChange={(e) => setSummary(e.target.value)} />
                  <button type="submit">Add section</button>
                </form>
              )}
              {v.status === "draft" && can("rules:approve") && (
                <button
                  type="button"
                  disabled={status.pending}
                  onClick={async () => {
                    const r = await status.run(v.id, "approved");
                    if (r.ok) {
                      notify("Guideline version approved", v.label);
                      onChanged();
                    }
                  }}
                >
                  Approve version
                </button>
              )}
            </div>
          ))}
          {can("knowledge:manage") && (
            <button type="button" onClick={() => setVersionFor(s)}>
              New version…
            </button>
          )}
        </div>
      ))}
      <InlineError error={add.error ?? sec.error ?? status.error} />
      <NewVersionDialog source={versionFor} onClose={() => setVersionFor(null)} onDone={onChanged} />
      {can("knowledge:manage") && (
        <form className="form" onSubmit={submitSource}>
          <h3>Add a guideline source</h3>
          <div className="form-grid">
            <Field label="Code" required hint="Lowercase letters, digits and underscores.">
              {(p) => <input {...p} pattern="[a-z][a-z0-9_]{1,63}" value={code} onChange={(e) => setCode(e.target.value)} />}
            </Field>
            <Field label="Title" required>
              {(p) => <input {...p} value={title} onChange={(e) => setTitle(e.target.value)} />}
            </Field>
            <Field label="Authority" required hint="Who publishes it.">
              {(p) => <input {...p} value={authority} onChange={(e) => setAuthority(e.target.value)} />}
            </Field>
          </div>
          <FormActions>
            <button type="submit" className="btn-primary" disabled={add.pending}>
              Add source
            </button>
          </FormActions>
        </form>
      )}
    </section>
  );
}

function Rules({ rules, sources, onChanged }: { rules: RuleVersion[]; sources: GuidelineSource[]; onChanged: () => void }) {
  const id = useId();
  const { can } = useAuth();
  const notify = useToast();
  const sections = sources.flatMap((s) => s.versions.filter((v) => v.status === "approved").flatMap((v) => v.sections.map((x) => ({ ...x, label: `${s.code} ${v.label} · ${x.section_ref}` }))));
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [category, setCategory] = useState("document_requirement");
  const [definition, setDefinition] = useState(TEMPLATE);
  const [stage, setStage] = useState("verification");
  const [section, setSection] = useState("");
  const [from, setFrom] = useState("2026-01-01");
  const create = useMutation(async () => {
    const ruleId = (await createRule({ code, name, category })).body;
    return createRuleVersion(ruleId, {
      definition: JSON.parse(definition),
      applicability: [{ lifecycle_stage: stage || null }],
      guideline_section_id: section || null,
      effective_from: from,
    });
  });
  const definitionError = jsonError(definition);
  const act = useMutation(async (fn: () => Promise<unknown>) => fn());
  const [testFor, setTestFor] = useState<RuleVersion | null>(null);
  const [testResults, setTestResults] = useState<Record<string, string>>({});

  async function submit(e: FormEvent) {
    e.preventDefault();
    const r = await create.run();
    if (r.ok) {
      notify("Rule draft created", code);
      setCode("");
      setName("");
      onChanged();
    }
  }
  async function step(fn: () => Promise<unknown>, message: string) {
    const r = await act.run(fn);
    if (r.ok) {
      notify(message);
      onChanged();
    }
  }
  async function run(v: RuleVersion) {
    const r = await act.run(() => runRuleTests(v.id));
    if (r.ok) {
      const results = (r.value as { body: { passed: boolean }[] }).body;
      setTestResults((t) => ({ ...t, [v.id]: `${results.filter((x) => x.passed).length}/${results.length} passing` }));
    }
  }

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Rules</h2>
      {rules.length === 0 && <p className="muted">No rules yet.</p>}
      {rules.map((v) => (
        <div key={v.id} className="record">
          <div className="record-head">
            <strong>{v.rule_name}</strong>
            <span className="muted small">
              {v.rule_code} v{v.version_number} · {stateLabel(v.category)} · from {v.effective_from}
            </span>
            <span className={`badge ${statusClass(v.status)}`}>{stateLabel(v.status)}</span>
            <span className="muted small">{v.guideline_section_id ? "cites a guideline" : "no guideline cited"} · {v.tests.length} tests {testResults[v.id] ? `(${testResults[v.id]})` : ""}</span>
          </div>
          <details>
            <summary className="small">Definition</summary>
            <pre className="small">{JSON.stringify(v.definition, null, 2)}</pre>
          </details>
          <div className="badge-row">
            {v.status === "draft" && can("rules:author") && (
              <>
                <button type="button" onClick={() => setTestFor(v)}>Add test…</button>
                <button type="button" onClick={() => run(v)}>Run tests</button>
                <button type="button" onClick={() => step(() => submitRule(v.id), "Submitted for approval")}>Submit</button>
              </>
            )}
            {v.status === "pending_approval" && can("rules:approve") && (
              <>
                <button type="button" className="btn-primary" onClick={() => step(() => decideRule(v.id, true, ""), "Rule approved")}>Approve</button>
                <button type="button" onClick={() => step(() => decideRule(v.id, false, "Rejected"), "Rule rejected")}>Reject</button>
              </>
            )}
            {v.status === "approved" && can("rules:approve") && (
              <button type="button" onClick={() => step(() => retireRule(v.id), "Rule retired")}>Retire</button>
            )}
          </div>
        </div>
      ))}
      <InlineError error={act.error ?? create.error} />
      <AddTestDialog version={testFor} onClose={() => setTestFor(null)} onDone={onChanged} />
      {can("rules:author") && (
        <form className="form" onSubmit={submit}>
          <h3>New rule</h3>
          <div className="form-grid">
            <Field label="Code" required hint="Lowercase letters, digits and underscores.">
              {(p) => <input {...p} pattern="[a-z][a-z0-9_]{1,63}" value={code} onChange={(e) => setCode(e.target.value)} />}
            </Field>
            <Field label="Name" required>
              {(p) => <input {...p} value={name} onChange={(e) => setName(e.target.value)} />}
            </Field>
            <Field label="Category">
              {(p) => (
                <select {...p} value={category} onChange={(e) => setCategory(e.target.value)}>
                  {["document_requirement", "validation", "workflow_trigger", "exception"].map((c) => (
                    <option key={c} value={c}>
                      {stateLabel(c)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field label="Applies at stage" hint="Leave blank to apply at any stage.">
              {(p) => <input {...p} value={stage} onChange={(e) => setStage(e.target.value)} placeholder="e.g. verification" />}
            </Field>
            <Field label="Guideline section" hint="A rule cannot be submitted without a cited, approved section.">
              {(p) => (
                <select {...p} value={section} onChange={(e) => setSection(e.target.value)}>
                  <option value="">None (cannot be submitted)</option>
                  {sections.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.label}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field label="Effective from" required>
              {(p) => <input {...p} type="date" value={from} onChange={(e) => setFrom(e.target.value)} />}
            </Field>
          </div>
          <Field label="Definition (JSON)" required error={definitionError} hint="Conditions and actions as data. It is validated again by the server.">
            {(p) => <textarea {...p} rows={10} spellCheck={false} className="code-input" value={definition} onChange={(e) => setDefinition(e.target.value)} />}
          </Field>
          <FormActions>
            <button type="submit" className="btn-primary" disabled={create.pending || definitionError !== null}>
              Create draft
            </button>
          </FormActions>
        </form>
      )}
    </section>
  );
}
