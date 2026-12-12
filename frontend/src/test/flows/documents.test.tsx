import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { renderApp } from "../render";
import { server, testMe } from "../server";

const rowCount = () => within(screen.getByRole("table")).getAllByRole("row").length - 1;

describe("document inbox (live API)", () => {
  it("is labelled live, pages through cursors and goes back", async () => {
    const user = userEvent.setup();
    renderApp("/documents");
    await waitFor(() => expect(rowCount()).toBe(25));
    expect(screen.queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    const pager = () => screen.getByRole("navigation", { name: "Documents pages" });
    expect(within(pager()).getByRole("button", { name: "Previous" })).toBeDisabled();
    await user.click(within(pager()).getByRole("button", { name: "Next" }));
    await waitFor(() => expect(rowCount()).toBe(5)); // 30 documents
    expect(within(pager()).getByText("Page 2")).toBeInTheDocument();
    expect(within(pager()).getByRole("button", { name: "Next" })).toBeDisabled();
    await user.click(within(pager()).getByRole("button", { name: "Previous" }));
    await waitFor(() => expect(rowCount()).toBe(25));
  });

  it("filters by the server's derived status and search, with an empty state", async () => {
    const user = userEvent.setup();
    renderApp("/documents");
    await waitFor(() => expect(rowCount()).toBe(25));
    await user.selectOptions(screen.getByLabelText("Status"), "failed");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(rowCount()).toBe(6));
    await user.type(screen.getByLabelText("Search"), "no-such-ref");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByText("No documents match")).toBeInTheDocument();
  });

  it("wraps wide tables in a keyboard-focusable scroll region for narrow screens", async () => {
    renderApp("/documents");
    const region = await screen.findByRole("region", { name: "Documents table" });
    expect(region).toHaveAttribute("tabindex", "0");
    expect(within(region).getByRole("table", { name: "Documents" })).toBeInTheDocument();
  });

  it("shows processing, review and delivery as separate badges", async () => {
    renderApp("/documents");
    await waitFor(() => expect(rowCount()).toBe(25));
    // doc-4 is approved while delivery is retrying.
    const row = screen.getByRole("link", { name: "claim-4.pdf" }).closest("tr")!;
    expect(row).toHaveTextContent("Status: Ready for delivery");
    expect(row).toHaveTextContent("Review: Approved");
    expect(row).toHaveTextContent("Delivery: Retry scheduled");
  });

  it("uploads with an Idempotency-Key, shows failures inline, and reports success only after the 202", async () => {
    const keys: (string | null)[] = [];
    server.use(
      http.post("*/api/v1/documents", ({ request }) => {
        keys.push(request.headers.get("idempotency-key"));
        return HttpResponse.json({ title: "Unsupported media type", status: 415, code: "unsupported_media_type", detail: "Only PDF and images are accepted" }, { status: 415 });
      }, { once: true }),
    );
    const user = userEvent.setup();
    renderApp("/documents");
    await screen.findByRole("heading", { name: "Upload a document" });
    await user.upload(screen.getByLabelText(/^File/), new File(["%PDF-1.4 synthetic"], "claim.pdf", { type: "application/pdf" }));
    await user.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Only PDF and images are accepted");
    expect(screen.queryByText(/Upload accepted/)).not.toBeInTheDocument();

    let retryKey: string | null = null;
    server.use(
      http.post("*/api/v1/documents", ({ request }) => {
        retryKey = request.headers.get("idempotency-key");
        return undefined; // fall through to the live stand-in
      }, { once: true }),
    );
    await user.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByText("Upload accepted and queued for processing")).toBeInTheDocument();
    expect(retryKey).toBe(keys[0]); // the same intent retried keeps its key
    expect(await screen.findByRole("heading", { name: "new-claim.pdf" })).toBeInTheDocument();
  });

  it("hides upload without documents:upload", async () => {
    testMe.current = { ...testMe.current, permissions: ["documents:read"] };
    renderApp("/documents");
    await waitFor(() => expect(rowCount()).toBe(25));
    expect(screen.queryByRole("heading", { name: "Upload a document" })).not.toBeInTheDocument();
  });
});

describe("document detail (live API)", () => {
  it("shows versions with attempts, the merged timeline and no result for a failed document", async () => {
    renderApp("/documents/doc-3");
    expect(await screen.findByRole("heading", { name: "claim-3.pdf" })).toBeInTheDocument();
    expect(await screen.findByText("No result yet")).toBeInTheDocument();
    const versions = (await screen.findByRole("heading", { name: /Version 1/ })).closest("section")!;
    await waitFor(() => expect(versions).toHaveTextContent("unreadable_document"));
    expect(versions).toHaveTextContent("No text on any page");
    expect(versions).toHaveTextContent("2 pages");
    const timeline = screen.getByRole("heading", { name: "Processing timeline" }).closest("section")!;
    await waitFor(() => expect(timeline).toHaveTextContent("processing: received → queued"));
    expect(timeline).toHaveTextContent("document.uploaded by user");
  });

  it("shows extraction results with grades as levels, confidence with its source, and invalid fields flagged", async () => {
    renderApp("/documents/doc-2");
    const card = (await screen.findByRole("heading", { name: "Classification and extraction" })).closest("section")!;
    expect(await within(card).findByRole("heading", { name: /Claim form/ })).toBeInTheDocument();
    expect(card).toHaveTextContent("Routing: Proceed with flag");
    expect(within(card).getByRole("list", { name: "Classification grades" })).toHaveTextContent(/Missing page: (Grade: )?Medium/);
    expect(card).toHaveTextContent("confidence source: synthetic");
    const invalid = within(card).getByRole("rowheader", { name: "Loss date" }).closest("tr")!;
    expect(invalid).toHaveTextContent("as read: 2026-13-40");
    expect(invalid).toHaveTextContent("Not a valid date");
    expect(invalid).toHaveTextContent("Review");
    expect(card).not.toHaveTextContent(/HIGH|%.*grade/);
    expect(await within(card).findByText("Classification run")).toBeInTheDocument();
  });

  it("shows the end-to-end trace with correlation IDs, entity links and reported gaps (M12)", async () => {
    renderApp("/documents/doc-2");
    const card = (await screen.findByRole("heading", { name: "Trace" })).closest("section")!;
    const table = await within(card).findByRole("table", { name: "Document trace" });
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(within(card).getByRole("alert")).toHaveTextContent("Missing links: approved but no outbox event.");
    expect(within(table).getByRole("link", { name: "Review task rt-doc-2" })).toHaveAttribute("href", "/reviews/rt-doc-2");
    expect(within(table).getByRole("row", { name: /Processing attempt/ })).toHaveTextContent("Usage record ids: 3 items");
    expect(card).toHaveTextContent("2 correlation IDs across 3 steps");
  });

  it("says when a re-approval was not resubmitted because the partner already holds the claim (M13)", async () => {
    server.use(
      http.get("*/api/v1/documents/doc-3/timeline", () =>
        HttpResponse.json([
          { at: "2026-10-25T12:00:00Z", kind: "audit", entity_type: "document", entity_id: "doc-3", action: "delivery.resubmission_blocked", from_state: null, to_state: null, cause: null, actor_type: "system", actor_id: null, correlation_id: "c", outcome: "success" },
        ]),
      ),
    );
    renderApp("/documents/doc-3");
    expect(await screen.findByText(/did not send it a second time/)).toBeInTheDocument();
  });

  it("requires a reason to reprocess and confirms only after the server accepts", async () => {
    let body: unknown = null;
    server.use(
      http.post("*/api/v1/documents/:id/process", async ({ request }) => {
        body = await request.clone().json();
        return undefined;
      }),
    );
    const user = userEvent.setup();
    renderApp("/documents/doc-3");
    await user.click(await screen.findByRole("button", { name: "Reprocess…" }));
    const dialog = screen.getByRole("dialog", { name: "Reprocess this document?" });
    const confirm = within(dialog).getByRole("button", { name: "Queue reprocessing" });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText("Reason"), "OCR fixed");
    await user.click(confirm);
    expect(await screen.findByText("Reprocessing queued")).toBeInTheDocument();
    expect(body).toEqual({ reason: "OCR fixed", version_id: null });
  });

  it("archives with a reason and shows the server's refusal when forbidden", async () => {
    server.use(
      http.post("*/api/v1/documents/:id/archive", () => HttpResponse.json({ title: "Forbidden", status: 403, code: "forbidden" }, { status: 403 }), { once: true }),
    );
    const user = userEvent.setup();
    renderApp("/documents/doc-3");
    await user.click(await screen.findByRole("button", { name: "Archive…" }));
    const dialog = screen.getByRole("dialog", { name: "Archive this document?" });
    await user.type(within(dialog).getByLabelText("Reason"), "Duplicate submission");
    await user.click(within(dialog).getByRole("button", { name: "Archive" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("You do not have permission");
    expect(within(dialog).getByLabelText("Reason")).toHaveValue("Duplicate submission"); // kept after the refusal
    await user.click(within(dialog).getByRole("button", { name: "Archive" }));
    expect(await screen.findByText("Document archived")).toBeInTheDocument();
    expect(await screen.findByText("Archived", { selector: "[data-state='archived'], [data-state='archived'] *" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archive…" })).not.toBeInTheDocument();
  });
});
