import { Link } from "react-router";
import { stateLabel } from "../components/format";
import { getMetrics, listReviews } from "../api/endpoints";
import { useAuth, useMe } from "../auth/AuthContext";
import { DataSourceBanner } from "../components/DataSourceBanner";
import { MetricsGrid } from "../components/MetricsGrid";
import { AlertsPanel } from "../components/ObservabilityPanels";
import { PageHeader } from "../components/PageHeader";
import { ErrorState, Loading } from "../components/States";
import { SystemStatus } from "../components/SystemStatus";
import { useResource } from "../hooks/useResource";

const OVERVIEW_METRICS = ["pending", "retry_scheduled", "dead_lettered", "delivered_in_window", "webhooks_failed", "oldest_due", "approval_to_delivery_p95", "human_review_rate", "processing_completion_rate"];

export function OverviewPage() {
  const me = useMe();
  const { can } = useAuth();
  const canMetrics = can("operations:read");
  const canReviews = can("reviews:read");
  const metrics = useResource(() => (canMetrics ? getMetrics("24h") : new Promise<never>(() => {})), [canMetrics]);
  // Only ask for the queue when the user may read it; otherwise the section is hidden.
  const reviews = useResource(() => (canReviews ? listReviews({ status: "open", limit: 5 }) : new Promise<never>(() => {})), [canReviews]);
  return (
    <>
      <PageHeader title="Overview" description={`Signed in as ${me.display_name}. Everything below is read from the API.`} />
      <SystemStatus />
      {canMetrics && (
        <section className="card" aria-labelledby="ov-metrics">
          <div className="card-header">
            <h2 id="ov-metrics">Last 24 hours</h2>
            <Link to="/deliveries">Delivery operations →</Link>
          </div>
          <DataSourceBanner
            sources={[metrics.state.kind === "loaded" ? metrics.state.source : undefined]}
            endpoint="GET /operations/metrics"
            milestone="M11"
          />
          {metrics.state.kind === "loading" && <Loading />}
          {metrics.state.kind === "error" && (
            <ErrorState message={metrics.state.message} correlationId={metrics.state.correlationId} onRetry={metrics.refresh} />
          )}
          {metrics.state.kind === "loaded" && (
            <>
              <AlertsPanel alerts={metrics.state.data.alerts} compact />
              <MetricsGrid report={metrics.state.data} only={OVERVIEW_METRICS} />
            </>
          )}
        </section>
      )}
      {canReviews && (
        <section className="card" aria-labelledby="ov-review">
          <div className="card-header">
            <h2 id="ov-review">Review queue</h2>
            <Link to="/reviews">Open workbench →</Link>
          </div>
          <DataSourceBanner
            sources={[reviews.state.kind === "loaded" ? reviews.state.source : undefined]}
            endpoint="GET /reviews"
            milestone="M07"
          />
          {reviews.state.kind === "loading" && <Loading />}
          {reviews.state.kind === "error" && <ErrorState message={reviews.state.message} onRetry={reviews.refresh} />}
          {reviews.state.kind === "loaded" &&
            (reviews.state.data.items.length === 0 ? (
              <p>No open review tasks.</p>
            ) : (
              <ul className="plain-list">
                {reviews.state.data.items.map((t) => (
                  <li key={t.id}>
                    <Link to={`/reviews/${t.id}`}>{t.document_title}</Link>{" "}
                    <span className="muted">
                      {t.external_reference && <>· {t.external_reference} </>}· {t.reasons.map(stateLabel).join(", ") || "review required"}
                    </span>
                  </li>
                ))}
              </ul>
            ))}
        </section>
      )}
    </>
  );
}
