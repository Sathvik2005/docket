import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SystemStatus } from "./SystemStatus";

function respond(map: Record<string, { status: number; body: unknown }>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const key = Object.keys(map).find((k) => url.endsWith(k));
      if (!key) throw new TypeError("network down");
      const { status, body } = map[key];
      return new Response(JSON.stringify(body), { status, headers: { "x-correlation-id": "corr-123456" } });
    }),
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SystemStatus", () => {
  it("shows operational state when all checks pass", async () => {
    respond({
      "/health": { status: 200, body: { status: "ok", version: "0.2.0" } },
      "/ready": {
        status: 200,
        body: { status: "ok", checks: { database: { status: "ok", required: true } } },
      },
    });
    render(<SystemStatus />);
    expect(await screen.findByText("is running")).toBeInTheDocument();
    expect(screen.getAllByText("Operational")).toHaveLength(2);
  });

  it("renders a 503 readiness report instead of treating it as an error", async () => {
    respond({
      "/health": { status: 200, body: { status: "ok", version: "0.2.0" } },
      "/ready": {
        status: 503,
        body: {
          status: "fail",
          checks: { database: { status: "fail", required: true, error: "database_unreachable" } },
        },
      },
    });
    render(<SystemStatus />);
    expect(await screen.findByText("database_unreachable")).toBeInTheDocument();
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0);
  });

  it("shows an error with retry when the API is unreachable", async () => {
    respond({});
    render(<SystemStatus />);
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be reached");
    respond({
      "/health": { status: 200, body: { status: "ok", version: "0.2.0" } },
      "/ready": { status: 200, body: { status: "ok", checks: {} } },
    });
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("is running")).toBeInTheDocument();
  });
});
