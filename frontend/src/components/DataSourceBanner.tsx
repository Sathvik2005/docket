import type { DataSource } from "../api/client";

/**
 * Shown above any section whose data came from the dev mock layer. Driven by the
 * response header, so live data is never labelled mock and mock data never passes as live.
 */
export function DataSourceBanner({ sources, endpoint, milestone }: { sources: (DataSource | undefined)[]; endpoint: string; milestone: string }) {
  if (!sources.includes("mock")) return null;
  return (
    <div className="mock-banner" role="note" aria-label="Mock data notice">
      <strong>Mock data.</strong> This section shows seeded synthetic responses from the development mock layer, not the
      live API. The server endpoint <code>{endpoint}</code> arrives in {milestone}. Nothing you do here changes real records.
    </div>
  );
}
