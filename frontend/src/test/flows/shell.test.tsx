import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { MOCK_SOURCE_HEADER } from "../../api/client";
import { makeMetrics } from "../liveOperations";
import { renderApp } from "../render";
import { server, testMe } from "../server";

describe("sign-in", () => {
  it("signs in a seeded user through dev-token and /me", async () => {
    const user = userEvent.setup();
    renderApp("/", { signedIn: false });
    expect(screen.getByRole("heading", { name: "Sign in to IntakeFlow" })).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Riley Reviewer/ }));
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Overview", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("Riley Reviewer")).toBeInTheDocument();
  });

  it("shows the server's error when sign-in is refused", async () => {
    server.use(http.post("*/api/v1/auth/dev-token", () => HttpResponse.json({ title: "Not found", status: 404, code: "not_found" }, { status: 404 })));
    const user = userEvent.setup();
    renderApp("/", { signedIn: false });
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not found");
  });

  it("returns to sign-in with a notice when the server rejects the session", async () => {
    renderApp("/documents");
    expect(await screen.findByRole("heading", { name: "Document inbox" })).toBeInTheDocument();
    server.use(http.get("*/api/v1/documents", () => HttpResponse.json({ title: "Authentication required", status: 401, code: "unauthenticated" }, { status: 401 })));
    // The button reads "Refreshing…" until the first list has loaded; wait for it to settle.
    await userEvent.click(await screen.findByRole("button", { name: "Refresh" }, { timeout: 5000 }));
    expect(await screen.findByRole("heading", { name: "Sign in to IntakeFlow" })).toBeInTheDocument();
    expect(screen.getByText(/session expired or was rejected/)).toBeInTheDocument();
  });
});

describe("shell and navigation", () => {
  it("lists all twelve page entry points and is keyboard navigable", async () => {
    const user = userEvent.setup();
    renderApp("/");
    await screen.findByRole("heading", { name: "Overview", level: 1 });
    const nav = screen.getByRole("navigation", { name: "Primary" });
    const links = within(nav).getAllByRole("link").map((l) => l.textContent);
    expect(links).toEqual([
      "Overview",
      "Loan cases",
      "Document inbox",
      "Review workbench",
      "Rules & guidelines",
      "Datasets",
      "Improvement & replay",
      "Models & training",
      "Webhook & event explorer",
      "Delivery operations",
      "Failed events & DLQ",
      "Integration partners",
      "Schemas & validation",
      "Audit log",
      "Settings & demo scenarios",
    ]);
    // Roadmap items are tagged, and groups can be collapsed (the active group cannot).
    expect(within(nav).getByText("Soon")).toBeInTheDocument();
    // First Tab reaches the skip link, which moves focus to the main region.
    await user.tab();
    const skip = screen.getByRole("link", { name: "Skip to content" });
    expect(skip).toHaveFocus();
    // Keyboard-only: tab to "Document inbox" and press Enter.
    const inbox = within(nav).getByRole("link", { name: "Document inbox" });
    for (let i = 0; i < 20 && document.activeElement !== inbox; i++) await user.tab();
    expect(inbox).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: "Document inbox" })).toBeInTheDocument();
    expect(inbox).toHaveAttribute("aria-current", "page");
  });

  it("collapses nav groups and remembers it, but never hides the active page's group", async () => {
    const user = userEvent.setup();
    const store = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    });
    renderApp("/");
    await screen.findByRole("heading", { name: "Overview", level: 1 });
    const nav = screen.getByRole("navigation", { name: "Primary" });
    const docs = within(nav).getByRole("button", { name: "Documents" });
    expect(docs).toHaveAttribute("aria-expanded", "true");
    await user.click(docs);
    expect(docs).toHaveAttribute("aria-expanded", "false");
    expect(within(nav).queryByRole("link", { name: "Document inbox" })).not.toBeInTheDocument();
    expect(JSON.parse(store.get("intakeflow.nav.collapsed") ?? "[]")).toContain("Documents");
    expect(within(nav).getByRole("button", { name: "Monitor" })).toBeDisabled(); // holds the active page
    await user.click(docs);
    expect(within(nav).getByRole("link", { name: "Document inbox" })).toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("is light by default and cycles light, dark, system from the top bar", async () => {
    const user = userEvent.setup();
    renderApp("/");
    await screen.findByRole("heading", { name: "Overview", level: 1 });
    await user.click(screen.getByRole("button", { name: /^Theme: light/ }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    await user.click(screen.getByRole("button", { name: /^Theme: dark/ }));
    expect(document.documentElement.dataset.theme).toBeUndefined(); // follows the OS
    await user.click(screen.getByRole("button", { name: /^Theme: system/ }));
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  it("hides navigation the user's permissions do not allow (server still enforces)", async () => {
    testMe.current = { ...testMe.current, permissions: ["documents:read", "reviews:read", "reviews:decide"] };
    renderApp("/");
    await screen.findByRole("heading", { name: "Overview", level: 1 });
    const nav = screen.getByRole("navigation", { name: "Primary" });
    expect(within(nav).queryByRole("link", { name: "Delivery operations" })).not.toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Review workbench" })).toBeInTheDocument();
  });

  it("does not ask for the review queue on the overview without reviews:read", async () => {
    testMe.current = { ...testMe.current, permissions: ["events:read", "integrations:read"] };
    renderApp("/");
    await screen.findByRole("heading", { name: "Overview", level: 1 });
    expect(screen.queryByRole("heading", { name: "Review queue" })).not.toBeInTheDocument();
  });

  it("opens the mobile menu with an expandable toggle", async () => {
    const user = userEvent.setup();
    renderApp("/");
    await screen.findByRole("heading", { name: "Overview", level: 1 });
    const toggle = screen.getByRole("button", { name: "Menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });
});

describe("data source labelling", () => {
  it("labels mocked sections and leaves live sections unlabelled", async () => {
    // Nothing is mocked since M11, so stand in a mock-labelled metrics answer to check the banner.
    server.use(http.get("*/api/v1/operations/metrics", () => HttpResponse.json(makeMetrics("24h"), { headers: { [MOCK_SOURCE_HEADER]: "mock" } })));
    renderApp("/");
    // System status comes from the live /health and /ready.
    expect(await screen.findByText("is running")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByRole("note", { name: "Mock data notice" })).toHaveLength(1));
    const metrics = screen.getByRole("heading", { name: "Last 24 hours" }).closest("section")!;
    expect(within(metrics).getByRole("note", { name: "Mock data notice" })).toBeInTheDocument();
    const queue = screen.getByRole("heading", { name: "Review queue" }).closest("section")!;
    expect(await within(queue).findByRole("link", { name: "claim-2.pdf" })).toBeInTheDocument();
    expect(within(queue).queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    const status = screen.getByRole("heading", { name: "System status" }).closest("section")!;
    expect(within(status).queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
  });

  it("shows live metrics unlabelled on the overview, and hides them without operations:read", async () => {
    renderApp("/");
    const metrics = (await screen.findByRole("heading", { name: "Last 24 hours" })).closest("section")!;
    expect(await within(metrics).findByText("Approval to delivery p95")).toBeInTheDocument();
    expect(within(metrics).getByText("39.9 s")).toBeInTheDocument();
    expect(within(metrics).getByRole("region", { name: "Alerts" })).toHaveTextContent("1 of 2 alerts firing");
    expect(within(metrics).getByText("Human review rate").parentElement).toHaveTextContent("100.0% (11 of 11)");
    expect(within(metrics).queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    cleanup();
    testMe.current = { ...testMe.current, permissions: testMe.current.permissions.filter((p) => !p.startsWith("operations:")) };
    renderApp("/");
    expect(await screen.findByText("is running")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Last 24 hours" })).not.toBeInTheDocument();
  });

  it("shows an honest error, not mock data, when an endpoint is not built and no mock answers", async () => {
    server.use(http.get("*/api/v1/deliveries", () => HttpResponse.json({ title: "Not Found", status: 404, code: "http_404" }, { status: 404 })));
    renderApp("/failures");
    expect(await screen.findByText(/not available on the server yet/)).toBeInTheDocument();
    const dlq = screen.getByRole("heading", { name: "Dead-lettered deliveries" }).closest("section")!;
    expect(within(dlq).queryByRole("table")).not.toBeInTheDocument();
  });
});
