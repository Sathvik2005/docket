// Primary navigation, grouped by how the product is used: watch, do the work, improve the
// intelligence, connect, administer. Detail pages are reached from their lists.

export interface NavItem {
  to: string;
  label: string;
  /** Hide the link when /me says the user lacks this permission. Display only; the server enforces. */
  permission?: string;
  /** Planned, not built: rendered with a "Soon" tag beside the link. */
  soon?: boolean;
}

export interface NavGroup {
  group: string;
  items: NavItem[];
}

export const NAV: NavGroup[] = [
  { group: "Monitor", items: [{ to: "/", label: "Overview" }] },
  {
    group: "Loans",
    items: [{ to: "/cases", label: "Loan cases", permission: "cases:read" }],
  },
  {
    group: "Documents",
    items: [
      { to: "/documents", label: "Document inbox", permission: "documents:read" },
      { to: "/reviews", label: "Review workbench", permission: "reviews:read" },
    ],
  },
  {
    group: "Knowledge & AI",
    items: [
      { to: "/rules", label: "Rules & guidelines", permission: "rules:read" },
      { to: "/datasets", label: "Datasets", permission: "ai:read" },
      { to: "/improvement", label: "Improvement & replay", permission: "improvement:read" },
      { to: "/studio/models", label: "Models & training", soon: true },
    ],
  },
  {
    group: "Integrations",
    items: [
      { to: "/events", label: "Webhook & event explorer", permission: "events:read" },
      { to: "/deliveries", label: "Delivery operations", permission: "deliveries:read" },
      { to: "/failures", label: "Failed events & DLQ", permission: "deliveries:read" },
      { to: "/partners", label: "Integration partners", permission: "integrations:read" },
    ],
  },
  {
    group: "Admin",
    items: [
      { to: "/schemas", label: "Schemas & validation", permission: "schemas:read" },
      { to: "/audit", label: "Audit log", permission: "audit:read" },
      { to: "/settings", label: "Settings & demo scenarios" },
    ],
  },
];
