import { listPartners } from "../api/endpoints";
import type { Partner } from "../api/types";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { DataTable, RefreshButton, type Column } from "../components/DataTable";
import { PageHeader } from "../components/PageHeader";
import { useResource } from "../hooks/useResource";

const dash = <span className="muted">—</span>;

const columns: Column<Partner>[] = [
  { header: "Partner", primary: true, render: (p) => <><strong>{p.name}</strong> <span className="muted small">({p.slug})</span></> },
  { header: "Webhook endpoint", secondary: true, render: (p) => <code>{p.webhook_url}</code> },
  { header: "Delivery endpoint", secondary: true, render: (p) => (p.base_url ? <code>{p.base_url}</code> : dash) },
  { header: "Rate limit", numeric: true, render: (p) => (p.rate_limit_per_sec === null ? dash : `${p.rate_limit_per_sec}/s`) },
  {
    header: "Secrets (references only)",
    secondary: true,
    render: (p) => (
      <span className="small">
        outbound {p.auth_secret_ref ? <code>{p.auth_secret_ref}</code> : "none"}
        <br />
        inbound HMAC {p.inbound_hmac_secret_ref ? <code>{p.inbound_hmac_secret_ref}</code> : "none"}
      </span>
    ),
  },
  { header: "State", render: (p) => <span className={`badge ${p.is_enabled ? "badge-ok" : "badge-neutral"}`}>{p.is_enabled ? "Enabled" : "Disabled"}</span> },
];

export function PartnersPage() {
  // The API returns a plain list; the table works on pages.
  const partners = useResource(() => listPartners().then((r) => ({ ...r, body: { items: r.body, next_cursor: null } })), []);
  return (
    <>
      <PageHeader
        title="Integration partners"
        description="Brokers that send signed webhooks and claims systems we deliver to. Secret values are never shown; only the name of the secret-store entry."
        actions={<RefreshButton resource={partners} />}
      />
      <DataSourceBanner sources={[partners.state.kind === "loaded" ? partners.state.source : undefined]} endpoint="GET /integrations" milestone="M08" />
      <section className="card">
        <p className="muted small">
          Partners are configured on the server. Adding, editing, enabling or disabling a partner from the console is not available yet because
          the API does not offer it.
        </p>
        <DataTable caption="Integration partners" resource={partners} columns={columns} rowKey={(p) => p.id} emptyTitle="No partners configured" />
      </section>
    </>
  );
}
