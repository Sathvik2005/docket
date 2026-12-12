// Fictional users seeded by `python -m intakeflow.seed` (backend/src/intakeflow/seed.py).
export const SEEDED_TENANT = "acme-insurance";
export const SEEDED_USERS = [
  { email: "admin@acme.example", name: "Avery Admin", role: "Administrator" },
  { email: "intake@acme.example", name: "Indra Intake", role: "Intake operator" },
  { email: "reviewer@acme.example", name: "Riley Reviewer", role: "Document reviewer" },
  { email: "senior.reviewer@acme.example", name: "Sam Senior", role: "Senior reviewer (may override failed validations)" },
  { email: "integrations@acme.example", name: "Ines Integrations", role: "Integration operator" },
];
