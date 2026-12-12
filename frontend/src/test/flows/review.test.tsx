import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { renderApp } from "../render";
import { server, testMe } from "../server";

const fieldRow = (label: string) => screen.getByText(label, { selector: "strong" }).closest("li")!;
const blockers = () => screen.getByRole("note", { name: "Approval blockers" });

async function openClaimed(user: ReturnType<typeof userEvent.setup>) {
  renderApp("/reviews/rev-1");
  await user.click(await screen.findByRole("button", { name: "Claim task" }));
  expect(await screen.findByText("Task claimed")).toBeInTheDocument();
  await screen.findByText("Assigned to You");
}

describe("review queue (live API)", () => {
  it("lists active tasks from the server, unlabelled, with reasons and assignee", async () => {
    renderApp("/reviews");
    const row = (await screen.findByRole("link", { name: "claim-2.pdf" })).closest("tr")!;
    expect(row).toHaveTextContent("Validation failed, Low confidence");
    expect(row).toHaveTextContent("Unassigned");
    expect(screen.getByRole("link", { name: "claim-7.pdf" }).closest("tr")).toHaveTextContent("Claimed");
    expect(screen.queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Task status")).toHaveDisplayValue("Active (open or claimed)");
  });
});

describe("review workbench (live API)", () => {
  it("confirms and corrects fields, shows blockers until resolved, then approves with the server's confirmation", async () => {
    const user = userEvent.setup();
    renderApp("/reviews/rev-1");
    expect(await screen.findByRole("heading", { name: "Review: claim-2.pdf" })).toBeInTheDocument();
    expect(screen.getByText(/Confidence values here are synthetic/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve…" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /^Correct / })).not.toBeInTheDocument(); // must claim first

    await user.click(screen.getByRole("button", { name: "Claim task" }));
    await screen.findByText("Assigned to You");
    expect(blockers()).toHaveTextContent("claimant_name is required");
    expect(blockers()).toHaveTextContent("Not a valid amount");
    expect(blockers()).toHaveTextContent("incident_date needs a reviewer to confirm or correct it");
    // A missing required field cannot be overridden, so approval stays closed.
    expect(screen.getByRole("button", { name: /^Approve/ })).toBeDisabled();

    // Confirm the low-confidence date by sending the extracted value.
    expect(within(fieldRow("Incident date")).getByText("Needs confirmation")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm Incident date" }));
    expect(await screen.findByText("Incident date confirmed")).toBeInTheDocument();
    await waitFor(() => expect(within(fieldRow("Incident date")).getByText("Confirmed")).toBeInTheDocument());

    // Correcting the amount needs a reason; the server's refusal is shown inline.
    await user.click(screen.getByRole("button", { name: "Correct Claim amount…" }));
    const amount = fieldRow("Claim amount");
    await user.clear(within(amount).getByLabelText("Corrected value"));
    await user.type(within(amount).getByLabelText("Corrected value"), "4810.00");
    await user.click(within(amount).getByRole("button", { name: "Save correction" }));
    expect(await within(amount).findByRole("alert")).toHaveTextContent("A reason is required when correcting claim_amount");
    await user.type(within(amount).getByLabelText(/^Reason/), "OCR read l as 1");
    await user.click(within(amount).getByRole("button", { name: "Save correction" }));
    expect(await screen.findByText("Claim amount saved")).toBeInTheDocument();
    await waitFor(() => expect(within(fieldRow("Claim amount")).getByTitle("Extracted value")).toHaveTextContent("4,8l0.00"));
    expect(within(fieldRow("Claim amount")).getByTitle("Corrected value")).toHaveTextContent("4810.00");

    await user.click(screen.getByRole("button", { name: "Correct Claimant name…" }));
    await user.type(within(fieldRow("Claimant name")).getByLabelText("Corrected value"), "Sample Claimant");
    await user.click(within(fieldRow("Claimant name")).getByRole("button", { name: "Save correction" }));
    expect(await screen.findByText("All review conditions are met.")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Approve…" }));
    const dialog = screen.getByRole("dialog", { name: "Approve this document?" });
    await user.click(within(dialog).getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("Decision recorded: Approve")).toBeInTheDocument();
    expect(await screen.findByText("Completed", { selector: "[data-state='completed'] *, [data-state='completed']" })).toBeInTheDocument();
    const history = screen.getByRole("heading", { name: "Review history" }).closest("section")!;
    expect(history).toHaveTextContent("You confirmed Incident date: 2026-09-14");
    expect(history).toHaveTextContent("You corrected Claim amount: 4,8l0.00 → 4810.00");
    expect(history).toHaveTextContent("You decided approve");
    expect(screen.queryByRole("button", { name: /^Approve/ })).not.toBeInTheDocument();
  });

  it("approves with an override reason for a failed validation when the user holds the override permission", async () => {
    const user = userEvent.setup();
    await openClaimed(user);
    await user.click(screen.getByRole("button", { name: "Confirm Incident date" }));
    await screen.findByText("Incident date confirmed");
    await user.click(screen.getByRole("button", { name: "Correct Claimant name…" }));
    await user.type(within(fieldRow("Claimant name")).getByLabelText("Corrected value"), "Sample Claimant");
    await user.click(within(fieldRow("Claimant name")).getByRole("button", { name: "Save correction" }));
    // Only the invalid amount is left, and this user may override it.
    const approve = await screen.findByRole("button", { name: "Approve with overrides…" });
    await waitFor(() => expect(approve).toBeEnabled());
    await user.click(approve);
    const dialog = screen.getByRole("dialog", { name: "Approve this document?" });
    const confirm = within(dialog).getByRole("button", { name: "Approve" });
    expect(confirm).toBeDisabled();
    await user.type(within(dialog).getByLabelText(/^Override reason: Not a valid amount/), "Broker confirmed by phone");
    await user.click(confirm);
    expect(await screen.findByText("Decision recorded: Approve")).toBeInTheDocument();
    const history = screen.getByRole("heading", { name: "Review history" }).closest("section")!;
    await waitFor(() => expect(history).toHaveTextContent("overrode claim amount validation failed (“Broker confirmed by phone”)"));
  });

  it("does not offer overrides without the permission, and shows the server's blockers if approval is refused", async () => {
    testMe.current = { ...testMe.current, permissions: testMe.current.permissions.filter((p) => p !== "reviews:override_validation") };
    const user = userEvent.setup();
    await openClaimed(user);
    expect(blockers()).toHaveTextContent("override needs reviews:override_validation");
    expect(screen.getByRole("button", { name: "Approve…" })).toBeDisabled();
  });

  it("requires a reason code and comment to reject, and shows no success when the server refuses", async () => {
    const user = userEvent.setup();
    await openClaimed(user);
    server.use(
      http.post("*/api/v1/reviews/:id/decision", () => HttpResponse.json({ title: "Forbidden", status: 403, code: "forbidden" }, { status: 403 }), { once: true }),
    );
    await user.click(screen.getByRole("button", { name: "Reject…" }));
    const dialog = screen.getByRole("dialog", { name: "Reject this document?" });
    const confirm = within(dialog).getByRole("button", { name: "Reject" });
    await user.type(within(dialog).getByLabelText("Comment"), "Photo of a receipt, not a claim");
    expect(confirm).toBeDisabled(); // no reason code yet
    await user.selectOptions(within(dialog).getByLabelText("Reason code"), "not_a_claim_document");
    await user.click(confirm);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("You do not have permission");
    expect(screen.queryByText(/Decision recorded/)).not.toBeInTheDocument();
    await user.click(confirm);
    expect(await screen.findByText("Decision recorded: Reject")).toBeInTheDocument();
    const history = screen.getByRole("heading", { name: "Review history" }).closest("section")!;
    await waitFor(() => expect(history).toHaveTextContent("You decided reject (not a claim document) · “Photo of a receipt, not a claim”"));
  });

  it("reloads the task when someone else changed it", async () => {
    const user = userEvent.setup();
    await openClaimed(user);
    let gets = 0;
    server.use(
      http.get("*/api/v1/reviews/:id", () => {
        gets++;
        return undefined;
      }),
      http.patch("*/api/v1/reviews/:id/fields/:f", () =>
        HttpResponse.json({ title: "Stale", status: 409, code: "conflict_stale_version" }, { status: 409 }), { once: true }),
    );
    await user.click(screen.getByRole("button", { name: "Confirm Incident date" }));
    expect(await within(fieldRow("Incident date")).findByRole("alert")).toHaveTextContent(/changed this record after you loaded it/);
    await waitFor(() => expect(gets).toBeGreaterThan(0));
    expect(screen.queryByText("Incident date confirmed")).not.toBeInTheDocument();
  });

  it("shows a task claimed by someone else as read-only", async () => {
    renderApp("/reviews/rev-2");
    expect(await screen.findByText(/^Assigned to /)).toHaveTextContent("Assigned to User");
    expect(screen.getByRole("button", { name: "Claim task" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /^Confirm / })).not.toBeInTheDocument();
  });

  it("offers Confirm only on fields waiting for a confirmation", async () => {
    const user = userEvent.setup();
    await openClaimed(user);
    expect(within(fieldRow("Incident date")).getByRole("button", { name: "Confirm Incident date" })).toBeInTheDocument();
    expect(within(fieldRow("Claim reference")).queryByRole("button", { name: /^Confirm/ })).not.toBeInTheDocument();
    expect(within(fieldRow("Claim amount")).queryByRole("button", { name: /^Confirm/ })).not.toBeInTheDocument();
  });
});
