import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderApp } from "../render";
import { server, testMe } from "../server";

describe("delivery attempt detail and replay (live API)", () => {
  it("shows attempts with redacted responses and the record sent, unlabelled", async () => {
    renderApp("/deliveries/del-2");
    expect(await screen.findByRole("heading", { name: "Delivery to northwind-claims-system" })).toBeInTheDocument();
    expect(screen.queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    const attempts = screen.getByRole("table", { name: "Delivery attempts" });
    expect(within(attempts).getAllByRole("row")).toHaveLength(9);
    expect(attempts).toHaveTextContent("[REDACTED]");
    expect(attempts).not.toHaveTextContent(/Bearer/i);
    expect(screen.getByText(/"claim_reference": "CLM-2026-004802"/)).toBeInTheDocument();
    expect(screen.getByText(/Eligible · Dead-lettered, and the document is still approved/)).toBeInTheDocument();
    // M12: the server masks claimant_name for display and lists it.
    expect(screen.getByText(/"claimant_name": "\[REDACTED\]"/)).toBeInTheDocument();
    expect(screen.getByText(/Masked here for privacy/)).toHaveTextContent("claimant_name");
  });

  it("explains a delivery cancelled because the claim was approved again (M13)", async () => {
    server.use(
      http.get("*/api/v1/deliveries/del-9", () =>
        HttpResponse.json({
          operation: { id: "del-9", document_id: "doc-9", result_id: "r", decision_id: "d", partner_slug: "northwind-claims-system", operation_kind: "claim.submit", idempotency_key: "k".repeat(64), state: "cancelled", attempts: 0, max_attempts: 8, max_age_s: 86400, first_attempt_at: null, next_attempt_at: null, last_status_code: null, last_outcome: null, last_error_category: null, last_error_code: null, receipt_reference: null, replay_count: 0, delivered_at: null, dead_lettered_at: null, correlation_id: null, created_at: "2026-10-25T12:00:00Z", updated_at: "2026-10-25T12:00:00Z" },
          payload: null, redacted_fields: [], receipt: null, attempts: [],
          replay: { eligible: false, reason: "only dead-lettered deliveries can be replayed (cancelled)" },
          history: [
            { at: "2026-10-25T12:00:00Z", kind: "transition", from_state: null, to_state: "dead_lettered", cause: "retries_exhausted", actor_type: "system", actor_id: "delivery-worker", correlation_id: null },
            { at: "2026-10-25T12:05:00Z", kind: "transition", from_state: "dead_lettered", to_state: "cancelled", cause: "superseded_by_new_approval", actor_type: "system", actor_id: null, correlation_id: null },
          ],
        }),
      ),
    );
    renderApp("/deliveries/del-9");
    expect(await screen.findByText(/approved again before the partner could have received this delivery/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "History and operator actions" }).closest("section")).toHaveTextContent("Dead lettered → Cancelled (Superseded by new approval)");
  });

  it("shows the delivery's history and operator actions without audit:read", async () => {
    testMe.current = { ...testMe.current, permissions: testMe.current.permissions.filter((p) => p !== "audit:read") };
    const user = userEvent.setup();
    renderApp("/deliveries/del-2");
    const history = (await screen.findByRole("heading", { name: "History and operator actions" })).closest("section")!;
    expect(history).toHaveTextContent("Ready → Dead lettered (Worker claimed)");
    expect(within(history).queryByRole("link", { name: /Full audit log/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Replay…" }));
    const dialog = screen.getByRole("dialog", { name: "Replay this delivery?" });
    await user.type(within(dialog).getByLabelText("Reason for replay"), "Partner outage resolved per ticket");
    await user.click(within(dialog).getByRole("button", { name: "Replay" }));
    await waitFor(() => expect(history).toHaveTextContent("delivery.replayed"));
    expect(history).toHaveTextContent("by You");
    expect(history).toHaveTextContent("Dead lettered → Ready (Operator replay)");
  });

  it("replays with a reason and one idempotency key, and confirms only after the server answers", async () => {
    const keys: (string | null)[] = [];
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    server.use(
      http.post("*/api/v1/deliveries/:id/replay", async ({ request }) => {
        keys.push(request.headers.get("idempotency-key"));
        await gate;
        return undefined;
      }),
    );
    const user = userEvent.setup();
    renderApp("/deliveries/del-2");
    await user.click(await screen.findByRole("button", { name: "Replay…" }));
    const dialog = screen.getByRole("dialog", { name: "Replay this delivery?" });
    await user.type(within(dialog).getByLabelText("Reason for replay"), "Partner outage resolved per ticket");
    const confirm = within(dialog).getByRole("button", { name: "Replay" });
    confirm.click();
    confirm.click(); // double click while the first request is in flight
    expect(await within(dialog).findByRole("button", { name: "Working…" })).toBeDisabled();
    expect(screen.queryByText("Delivery replay accepted")).not.toBeInTheDocument();
    release();
    expect(await screen.findByText("Delivery replay accepted")).toBeInTheDocument();
    expect(keys).toHaveLength(1);
    expect(keys[0]).toMatch(/^[0-9a-f-]{36}$/);
    await waitFor(() => expect(screen.getByText("Ready", { selector: "[data-state='ready'], [data-state='ready'] *" })).toBeInTheDocument());
  });

  it("explains the server's reason when a dead-lettered delivery is no longer eligible", async () => {
    renderApp("/deliveries/del-4");
    expect(await screen.findByText(/Not eligible · approval_superseded/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Replay…" })).toBeDisabled();
  });

  it("reloads when the server refuses a replay because the delivery changed", async () => {
    server.use(
      http.post("*/api/v1/deliveries/:id/replay", () =>
        HttpResponse.json({ title: "Not replayable", status: 409, code: "not_replayable", detail: "Only dead-lettered deliveries can be replayed (ready)" }, { status: 409 }), { once: true }),
    );
    let gets = 0;
    server.use(http.get("*/api/v1/deliveries/:id", () => { gets++; return undefined; }));
    const user = userEvent.setup();
    renderApp("/deliveries/del-2");
    await user.click(await screen.findByRole("button", { name: "Replay…" }));
    const dialog = screen.getByRole("dialog", { name: "Replay this delivery?" });
    await user.type(within(dialog).getByLabelText("Reason for replay"), "Partner outage resolved");
    await user.click(within(dialog).getByRole("button", { name: "Replay" }));
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument();
    await waitFor(() => expect(gets).toBeGreaterThan(1));
  });

  it("hides the replay control without deliveries:replay (the server still enforces it)", async () => {
    testMe.current = { ...testMe.current, permissions: ["deliveries:read"] };
    renderApp("/deliveries/del-2");
    expect(await screen.findByRole("heading", { name: "Attempt history" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Replay…" })).not.toBeInTheDocument();
  });
});

describe("watching a delivery in progress", () => {
  afterEach(() => vi.useRealTimers());

  it("polls while the worker is still retrying and stops when it settles", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let gets = 0;
    server.use(
      http.get("*/api/v1/deliveries/:id", ({ params }) => {
        if (params.id !== "del-3") return undefined;
        gets++;
        return undefined;
      }),
    );
    renderApp("/deliveries/del-3");
    expect(await screen.findByText(/refreshes every 2 seconds until it settles/)).toBeInTheDocument();
    const before = gets;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4100);
    });
    expect(gets).toBeGreaterThanOrEqual(before + 2);
  });
});

describe("failed events and DLQ (live API)", () => {
  it("lists dead-lettered deliveries and switches failed event kinds", async () => {
    const user = userEvent.setup();
    renderApp("/failures");
    const dlq = await screen.findByRole("table", { name: "Dead-lettered deliveries" });
    await waitFor(() => expect(within(dlq).getAllByRole("row")).toHaveLength(3));
    for (const b of dlq.querySelectorAll("tbody [data-state]")) expect(b).toHaveAttribute("data-state", "dead_lettered");
    await user.selectOptions(screen.getByLabelText("Failure kind"), "rejected");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    const events = await screen.findByRole("table", { name: "Failed inbound events" });
    await waitFor(() => expect(events).toHaveTextContent("invalid_signature"));
    expect(events).toHaveTextContent("stale_timestamp");
    expect(screen.queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
  });
});

describe("delivery operations dashboard (live API)", () => {
  it("shows live metrics with their definitions, partners, queues and latency, unlabelled", async () => {
    const user = userEvent.setup();
    renderApp("/deliveries");
    const health = (await screen.findByRole("heading", { name: "Health" })).closest("section")!;
    expect(await within(health).findByText("Dead-lettered in window")).toBeInTheDocument();
    expect(within(health).queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    expect(within(health).getByText("Current operations in the dead-letter queue (not windowed).")).toBeInTheDocument();
    const partner = within(health).getByRole("table", { name: "Partner health" });
    expect(within(partner).getByRole("row", { name: /northwind-claims-system/ })).toHaveTextContent("30.0%");
    expect(within(within(health).getByRole("table", { name: "Queues" })).getByRole("row", { name: /delivery \(operations\)/ })).toHaveTextContent("61.2 s");
    expect(within(within(health).getByRole("table", { name: "Latency" })).getByRole("row", { name: /Upload to delivery/ })).toHaveTextContent("No data");
    expect(within(health).getByRole("list", { name: "Retry distribution" })).toHaveTextContent("3 attempts: 1 operation");
    expect(within(health).getByText("Delivered in window").nextSibling).toHaveTextContent("4");
    await user.selectOptions(within(health).getByLabelText(/Window/), "1h");
    await waitFor(() => expect(within(health).getByText("Delivered in window").nextSibling).toHaveTextContent("1"));
    const list = screen.getByRole("heading", { name: "Delivery operations", level: 2 }).closest("section")!;
    await waitFor(() => expect(within(list).getAllByRole("row")).toHaveLength(5));
    expect(within(list).queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
  });

  it("shows alerts, workflow rates with their counts, usage kinds kept apart and evaluation disclaimers (M12)", async () => {
    renderApp("/deliveries");
    const health = (await screen.findByRole("heading", { name: "Health" })).closest("section")!;
    const alerts = await within(health).findByRole("region", { name: "Alerts" });
    expect(alerts).toHaveTextContent("1 of 2 alerts firing");
    expect(within(alerts).getByRole("row", { name: /Partner availability/ })).toHaveTextContent(/Firing.*30\.0%.*95\.0%/);
    const workflow = screen.getByRole("heading", { name: /^Workflow/ }).closest("section")!;
    expect(within(workflow).getByText("Upload acceptance").parentElement).toHaveTextContent(/91\.7%.*11 of 12/);
    expect(within(workflow).getByRole("row", { name: /Review turnaround/ })).toHaveTextContent("54.1 s");
    expect(within(workflow).getByRole("list", { name: "Provider failures" })).toHaveTextContent("ocr_timeout: 2");
    const usage = screen.getByRole("heading", { name: /^Provider usage and cost/ }).closest("section")!;
    expect(within(usage).getByText("No actual usage in this window.")).toBeInTheDocument();
    expect(within(usage).getByRole("table", { name: "Estimated usage" })).toHaveTextContent("0.004200 USD (estimate)");
    expect(within(usage).getByRole("table", { name: "Synthetic (local, no bill) usage" })).toHaveTextContent("0.000000 USD (local, no bill)");
    expect(usage).not.toHaveTextContent(/total/i);
    const evaluation = screen.getByRole("heading", { name: "Offline evaluation" }).closest("section")!;
    expect(within(evaluation).getByRole("note", { name: /Classification.*disclaimer/ })).toHaveTextContent("describe these fixtures only");
    expect(evaluation).toHaveTextContent("1 page identity accuracy100.0% (59 of 59)");
    expect(evaluation).toHaveTextContent("No evaluation run stored yet");
  });

  it("queues a reconciliation run after confirmation, follows it to completion and shows the findings it saw again", async () => {
    let posts = 0;
    server.use(
      http.post("*/api/v1/operations/reconciliation", () => {
        posts++;
        return undefined;
      }),
    );
    const user = userEvent.setup();
    renderApp("/deliveries");
    const recon = (await screen.findByRole("heading", { name: "Reconciliation" })).closest("section")!;
    const findings = await within(recon).findByRole("table", { name: "Reconciliation findings" });
    const row = within(findings).getByRole("row", { name: /Receiver accepted missing local/ });
    expect(row).toHaveTextContent("2×");
    expect(within(row).getByRole("link", { name: "Delivery del-2" })).toHaveAttribute("href", "/deliveries/del-2");
    expect(within(findings).queryByText(/Stuck delivery/)).not.toBeInTheDocument();
    await user.click(within(recon).getByRole("button", { name: "Run reconciliation…" }));
    const confirm = within(screen.getByRole("dialog")).getByRole("button", { name: "Start run" });
    confirm.click();
    confirm.click();
    expect(await screen.findByText("Reconciliation run queued")).toBeInTheDocument();
    expect(posts).toBe(1);
    await waitFor(() => expect(within(recon).getByText(/Latest run/)).toHaveTextContent(/Completed.*1 findings, 0 new/), { timeout: 6000 });
    await waitFor(() => expect(within(recon).getByRole("row", { name: /Receiver accepted missing local/ })).toHaveTextContent("3×"));
    await user.selectOptions(within(recon).getByLabelText("Resolution"), "cleared");
    await user.click(within(recon).getByRole("button", { name: "Apply filters" }));
    expect(await within(recon).findByRole("row", { name: /Stuck delivery/ })).toHaveTextContent("Cleared");
    await user.selectOptions(within(recon).getByLabelText("Resolution"), "all");
    await user.click(within(recon).getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(within(within(recon).getByRole("table", { name: "Reconciliation findings" })).getAllByRole("row")).toHaveLength(3));
  });

  it("shows the run already in progress instead of starting a second one", async () => {
    server.use(
      http.post("*/api/v1/operations/reconciliation", () =>
        HttpResponse.json({ title: "A reconciliation run is already in progress", status: 409, code: "reconciliation_running", run_id: "run-1" }, { status: 409 }),
      ),
    );
    const user = userEvent.setup();
    renderApp("/deliveries");
    const recon = (await screen.findByRole("heading", { name: "Reconciliation" })).closest("section")!;
    await within(recon).findByText(/Latest run/);
    await user.click(within(recon).getByRole("button", { name: "Run reconciliation…" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Start run" }));
    expect(await screen.findByText("A run is already in progress")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("offers no run button without operations:reconcile", async () => {
    testMe.current = { ...testMe.current, permissions: testMe.current.permissions.filter((p) => p !== "operations:reconcile") };
    renderApp("/deliveries");
    const recon = (await screen.findByRole("heading", { name: "Reconciliation" })).closest("section")!;
    await within(recon).findByText(/Latest run/);
    expect(within(recon).queryByRole("button", { name: "Run reconciliation…" })).not.toBeInTheDocument();
  });
});

describe("settings and demo scenarios (live proxy)", () => {
  it("switches the partner scenario through the server-side proxy after confirmation", async () => {
    let sent: unknown = null;
    server.use(
      http.put("*/api/v1/demo/partner-scenario", async ({ request }) => {
        sent = await request.clone().json();
        return undefined;
      }),
    );
    const user = userEvent.setup();
    renderApp("/settings");
    expect(await screen.findByText(/Current scenario:/)).toHaveTextContent("Success (no fault)");
    expect(screen.getByText("No duplicate claims at the partner.")).toBeInTheDocument();
    const lab = screen.getByRole("heading", { name: /Failure laboratory/ }).closest("section")!;
    expect(within(lab).queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Server error/ }));
    await user.type(screen.getByLabelText(/Recover after this many requests/), "3");
    await user.selectOptions(screen.getByLabelText("Status code"), "503");
    await user.click(screen.getByRole("button", { name: "Apply scenario…" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Apply" }));
    expect(await screen.findByText("Partner scenario set: Server error")).toBeInTheDocument();
    expect(sent).toEqual({ mode: "server_error", fail_count: 3, duration_s: null, status_code: 503 });
    await waitFor(() => expect(screen.getByText(/Current scenario:/)).toHaveTextContent("Server error (3 failures remaining)"));
    // Applying a scenario arms the watch list, so a delivery created elsewhere shows up.
    expect(screen.getByText(/Watching|Not watching/)).toBeInTheDocument();
  });

  it("sends a response delay longer than the read timeout for commit-then-timeout", async () => {
    let sent: unknown = null;
    server.use(
      http.put("*/api/v1/demo/partner-scenario", async ({ request }) => {
        sent = await request.clone().json();
        return undefined;
      }),
    );
    const user = userEvent.setup();
    renderApp("/settings");
    await screen.findByText(/Current scenario:/);
    await user.click(screen.getByRole("radio", { name: /Commit then timeout/i }));
    expect(screen.getByLabelText("Response delay (milliseconds)")).toHaveValue(12000);
    await user.type(screen.getByLabelText(/Recover after this many requests/), "1");
    await user.click(screen.getByRole("button", { name: "Apply scenario…" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(sent).toEqual({ mode: "commit_then_timeout", fail_count: 1, duration_s: null, delay_ms: 12000 }));
  });

  it("picks up a delivery created after the panel loaded once a scenario is applied", async () => {
    let calls = 0;
    server.use(
      http.get("*/api/v1/deliveries", () => {
        calls++;
        // Nothing exists when the panel loads; the stand-in's deliveries appear afterwards.
        return calls === 1 ? HttpResponse.json({ items: [], next_cursor: null }) : undefined;
      }),
    );
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderApp("/settings");
    expect(await screen.findByText("No deliveries yet.")).toBeInTheDocument();
    expect(screen.getByText(/Not watching/)).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Outage/ }));
    await user.click(screen.getByRole("button", { name: "Apply scenario…" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Apply" }));
    expect(await screen.findByText(/Watching for new deliveries/)).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(await screen.findByRole("table", { name: "Watch deliveries" })).toBeInTheDocument();
    vi.useRealTimers();
  });

  it("shows recent deliveries to watch and links to the review workbench", async () => {
    renderApp("/settings");
    expect(await screen.findByRole("heading", { name: "Watch deliveries" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "review workbench" })).toHaveAttribute("href", "/reviews");
    const watch = await screen.findByRole("table", { name: "Watch deliveries" });
    await waitFor(() => expect(within(watch).getAllByRole("row")).toHaveLength(5));
    expect(screen.getByText("Watching: a delivery is still in progress.")).toBeInTheDocument();
  });

  it("says so when fault injection is disabled and shows the server's refusal", async () => {
    server.use(
      http.get("*/api/v1/demo/partner-status", () =>
        HttpResponse.json({ fault_injection_enabled: false, scenario: null, claims_total: 0, duplicate_external_document_ids: [], receipts: [], requests_total: 0, requests_by_outcome: {} })),
      http.put("*/api/v1/demo/partner-scenario", () =>
        HttpResponse.json({ title: "Fault injection is not enabled", status: 404, code: "fault_injection_disabled" }, { status: 404 })),
    );
    const user = userEvent.setup();
    renderApp("/settings");
    expect(await screen.findByText(/Fault injection is disabled on the simulated partner/)).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Outage/ }));
    await user.click(screen.getByRole("button", { name: "Apply scenario…" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Apply" }));
    expect(await within(screen.getByRole("dialog")).findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText(/Partner scenario set/)).not.toBeInTheDocument();
  });

  it("hides the failure laboratory without demo:manage", async () => {
    testMe.current = { ...testMe.current, permissions: ["documents:read"] };
    renderApp("/settings");
    expect(await screen.findByRole("heading", { name: "Your session" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Failure laboratory/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Users and access" })).not.toBeInTheDocument();
  });
});
