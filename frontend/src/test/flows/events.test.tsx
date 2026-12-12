import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { renderApp } from "../render";
import { server, testMe } from "../server";

const rows = () => within(screen.getByRole("table", { name: "Inbound events" })).getAllByRole("row").slice(1);

describe("event explorer (live API)", () => {
  it("lists every delivery unlabelled, including rejected and duplicate ones, and filters by state and event ID", async () => {
    const user = userEvent.setup();
    renderApp("/events");
    await waitFor(() => expect(rows()).toHaveLength(7));
    expect(screen.queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    const forged = screen.getByRole("link", { name: "hb-evt-5103" }).closest("tr")!;
    expect(forged).toHaveTextContent("Rejected");
    expect(forged).toHaveTextContent("HTTP 401");
    expect(forged).toHaveTextContent("Invalid signature");
    await user.selectOptions(screen.getByLabelText("State"), "dead_lettered");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(rows()).toHaveLength(2));
    await user.selectOptions(screen.getByLabelText("State"), "");
    await user.type(screen.getByLabelText("Partner event ID"), "hb-evt-5105");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(rows()[0]).toHaveTextContent("Conflict");
  });

  it("shows how a duplicate relates to the original, with the original's repeat deliveries", async () => {
    renderApp("/events/evt-2");
    expect(await screen.findByRole("heading", { name: "Event hb-evt-5101" })).toBeInTheDocument();
    expect(screen.getByText(/nothing was queued twice/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^evt-1/ })).toHaveAttribute("href", "/events/evt-1");
  });

  it("hides payloads without events:read_payload and says that viewing is audited when shown", async () => {
    renderApp("/events/evt-1");
    expect(await screen.findByText(/Viewing the payload is recorded in the audit log/)).toBeInTheDocument();
    expect(screen.getByText(/"claim_reference": "CLM-2026-004801"/)).toBeInTheDocument();
  });

  it("hides the payload without permission", async () => {
    testMe.current = { ...testMe.current, permissions: testMe.current.permissions.filter((p) => p !== "events:read_payload") };
    renderApp("/events/evt-1");
    expect(await screen.findByText(/needs the events:read_payload permission/)).toBeInTheDocument();
    expect(screen.queryByText(/claim_reference/)).not.toBeInTheDocument();
  });

  it("replays a dead-lettered event with a reason and the event's version, once", async () => {
    let bodies: unknown[] = [];
    server.use(
      http.post("*/api/v1/events/:id/replay", async ({ request }) => {
        bodies = [...bodies, await request.clone().json()];
        return undefined;
      }),
    );
    const user = userEvent.setup();
    renderApp("/events/evt-6");
    expect(await screen.findByText(/Eligible · Dead-lettered and the payload is still retained/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Replay…" }));
    const dialog = screen.getByRole("dialog", { name: "Replay this event?" });
    await user.type(within(dialog).getByLabelText("Reason for replay"), "Storage restored after outage");
    const confirm = within(dialog).getByRole("button", { name: "Replay" });
    confirm.click();
    confirm.click();
    expect(await screen.findByText("Event replay accepted")).toBeInTheDocument();
    expect(bodies).toEqual([{ reason: "Storage restored after outage", expected_version: 1 }]);
    const history = screen.getByRole("heading", { name: "State history" }).closest("section")!;
    await waitFor(() => expect(history).toHaveTextContent("replayed → queued"));
    expect(screen.getByRole("button", { name: "Replay…" })).toBeDisabled();
  });

  it("explains why a purged dead-lettered event cannot be replayed and resolves it with a reason", async () => {
    const user = userEvent.setup();
    renderApp("/events/evt-7");
    expect(await screen.findByText(/Not eligible · The payload is no longer retained/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Replay…" })).toBeDisabled();
    expect(screen.getByText(/Removed by retention/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Resolve…" }));
    const dialog = screen.getByRole("dialog", { name: "Resolve this event?" });
    await user.type(within(dialog).getByLabelText("Reason"), "Broker resent the document by email");
    await user.click(within(dialog).getByRole("button", { name: "Resolve" }));
    expect(await screen.findByText("Event resolved")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Resolve…" })).toBeDisabled());
  });

  it("reloads when the event changed underneath the operator", async () => {
    server.use(
      http.post("*/api/v1/events/:id/resolve", () => HttpResponse.json({ title: "Stale", status: 409, code: "conflict_stale_version" }, { status: 409 }), { once: true }),
    );
    let gets = 0;
    server.use(
      http.get("*/api/v1/events/:id", () => {
        gets++;
        return undefined;
      }),
    );
    const user = userEvent.setup();
    renderApp("/events/evt-6");
    await user.click(await screen.findByRole("button", { name: "Resolve…" }));
    const dialog = screen.getByRole("dialog", { name: "Resolve this event?" });
    await user.type(within(dialog).getByLabelText("Reason"), "Handled manually");
    await user.click(within(dialog).getByRole("button", { name: "Resolve" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(/changed this record after you loaded it/);
    await waitFor(() => expect(gets).toBeGreaterThan(1));
  });
});

describe("integration partners (live API)", () => {
  it("lists partners with secret references only, and offers no editing the API does not support", async () => {
    renderApp("/partners");
    expect(await screen.findByText("NORTHWIND_API_TOKEN")).toBeInTheDocument();
    expect(screen.getByText("/api/v1/webhooks/harbor-brokers")).toBeInTheDocument();
    expect(screen.queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    expect(screen.getByText(/not available yet because the API does not offer it/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add partner|Edit|Disable/ })).not.toBeInTheDocument();
  });
});
