// Sections of the Studio from the architecture plan, each built in its phase.

export interface StudioPlan {
  path: string;
  title: string;
  studio: string;
  phase: number;
  summary: string;
  capabilities: string[];
}

export const STUDIO_PLANS: StudioPlan[] = [
  {
    path: "/studio/models",
    title: "Models & training",
    studio: "Model and Learning Studio",
    phase: 6,
    summary: "Model registry, document/model comparison and experiment tracking. Fine-tuning itself is deferred.",
    capabilities: ["Model and version registry", "Side-by-side model output comparison", "Dataset snapshots and training experiments", "W&B run links"],
  },
];

