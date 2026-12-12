import { PageHeader } from "../components/PageHeader";
import type { StudioPlan } from "./studioPlans";

export function StudioPlaceholderPage({ plan }: { plan: StudioPlan }) {
  return (
    <>
      <PageHeader title={plan.title} description={`${plan.studio} · planned for Phase ${plan.phase}`} />
      <section className="card">
        <p>{plan.summary}</p>
        <h2>What will land here</h2>
        <ul>
          {plan.capabilities.map((c) => (
            <li key={c}>{c}</li>
          ))}
        </ul>
        <p className="muted small">
          <span className="badge badge-neutral">Not built yet</span> This section is a roadmap placeholder; no data is shown.
        </p>
      </section>
    </>
  );
}
