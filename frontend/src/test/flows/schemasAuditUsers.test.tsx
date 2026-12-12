import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http } from "msw";
import { describe, expect, it } from "vitest";
import { renderApp } from "../render";
import { server, testMe } from "../server";

describe("schemas (live API)", () => {
  it("shows the active version's fields, rules and review policy", async () => {
    renderApp("/schemas");
    const card = (await screen.findByRole("heading", { name: "Claim form" })).closest("section")!;
    await waitFor(() => expect(card).toHaveTextContent("Claim Reference"));
    expect(screen.queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    expect(card).toHaveTextContent("pattern CLM-\\d{4}-\\d{6}");
    expect(card).toHaveTextContent("amount_limit (max_amount): Amount exceeds the limit");
    expect(card).toHaveTextContent("a human must always approve");
    expect(within(card).getByLabelText("Version")).toHaveValue("2");
  });

  it("edits a draft, surfaces server validation, then activates after confirmation", async () => {
    const user = userEvent.setup();
    renderApp("/schemas");
    const card = (await screen.findByRole("heading", { name: "Claim form" })).closest("section")!;
    await user.selectOptions(within(card).getByLabelText("Version"), "3");
    await user.click(await within(card).findByRole("button", { name: "Edit draft…" }));
    const editor = within(card).getByLabelText("Schema definition (JSON)");
    await user.clear(editor);
    await user.click(editor);
    await user.paste("{ not json");
    await user.click(within(card).getByRole("button", { name: "Save draft" }));
    expect(within(card).getByRole("alert")).toHaveTextContent("not valid JSON");

    await user.clear(editor);
    await user.paste(JSON.stringify({ document_type: "repair_invoice", fields: [] }));
    await user.click(within(card).getByRole("button", { name: "Save draft" }));
    expect(within(card).getByRole("alert")).toHaveTextContent('document_type must stay "claim_form"');

    await user.clear(editor);
    await user.paste(JSON.stringify({ document_type: "claim_form", description: "Edited", fields: [{ name: "claim_reference", label: "Claim Reference", type: "reference", required: true }] }));
    await user.click(within(card).getByRole("button", { name: "Save draft" }));
    expect(await screen.findByText("Draft saved")).toBeInTheDocument();
    await waitFor(() => expect(card).toHaveTextContent("Edited"));

    await user.click(within(card).getByRole("button", { name: "Activate v3…" }));
    await user.click(within(screen.getByRole("dialog", { name: "Activate Claim form v3?" })).getByRole("button", { name: "Activate" }));
    expect(await screen.findByText("Claim form v3 is now active")).toBeInTheDocument();
    await waitFor(() => expect(within(card).queryByRole("button", { name: "Activate v3…" })).not.toBeInTheDocument());
  });

  it("shows the server's reason when a draft is invalid", async () => {
    const user = userEvent.setup();
    renderApp("/schemas");
    await user.click(await screen.findByRole("button", { name: "New document type…" }));
    const editor = screen.getByLabelText("Schema definition (JSON)");
    await user.clear(editor);
    await user.click(editor);
    await user.paste(JSON.stringify({ document_type: "police_report", fields: [] }));
    await user.click(screen.getByRole("button", { name: "Create draft" }));
    expect(await screen.findByText(/Schema configuration is invalid: fields: List should have at least 1 item/)).toBeInTheDocument();
  });

  it("dry-runs sample values without storing anything", async () => {
    let calls = 0;
    server.use(http.post("*/api/v1/schemas/dry-run", () => { calls++; return undefined; }));
    const user = userEvent.setup();
    renderApp("/schemas");
    const card = (await screen.findByRole("heading", { name: "Claim form" })).closest("section")!;
    await user.click(await within(card).findByText("Try sample values (dry run)"));
    await user.type(within(card).getByLabelText("Claim Amount *"), "12,x");
    await user.click(within(card).getByRole("button", { name: "Validate" }));
    expect(await within(card).findByText("Validation found problems.")).toBeInTheDocument();
    expect(card).toHaveTextContent("Not a valid amount");
    expect(card).toHaveTextContent("Required field is missing");
    expect(calls).toBe(1);
  });

  it("hides editing without schemas:manage", async () => {
    testMe.current = { ...testMe.current, permissions: ["schemas:read"] };
    renderApp("/schemas");
    const card = (await screen.findByRole("heading", { name: "Claim form" })).closest("section")!;
    await waitFor(() => expect(card).toHaveTextContent("Claim Reference"));
    expect(screen.queryByRole("button", { name: /New document type|New draft from/ })).not.toBeInTheDocument();
  });
});

describe("audit log (live API)", () => {
  it("resolves actor names from /users and filters by outcome", async () => {
    const user = userEvent.setup();
    renderApp("/audit");
    const table = await screen.findByRole("table", { name: "Audit events" });
    await waitFor(() => expect(table).toHaveTextContent("Avery Admin"));
    expect(table).toHaveTextContent("schema.activated");
    expect(screen.queryByRole("note", { name: "Mock data notice" })).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Outcome"), "denied");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(screen.getByRole("table", { name: "Audit events" })).not.toHaveTextContent("schema.activated"));
    expect(screen.getByRole("table", { name: "Audit events" })).toHaveTextContent("users.roles_changed");
  });

  it("shows actor ids when the viewer cannot list users", async () => {
    testMe.current = { ...testMe.current, permissions: ["audit:read"] };
    renderApp("/audit");
    const table = await screen.findByRole("table", { name: "Audit events" });
    await waitFor(() => expect(table).toHaveTextContent("user u-admin"));
  });
});

describe("users and roles (live API)", () => {
  it("changes a user's roles with a reason after confirmation", async () => {
    let body: unknown = null;
    server.use(http.put("*/api/v1/users/:id/roles", async ({ request }) => { body = await request.clone().json(); return undefined; }));
    const user = userEvent.setup();
    renderApp("/settings");
    const section = (await screen.findByRole("heading", { name: "Users and access" })).closest("section")!;
    const row = (await within(section).findByText("Indra Intake")).closest("tr")!;
    await user.click(within(row).getByRole("button", { name: "Change roles…" }));
    const dialog = screen.getByRole("dialog", { name: "Change roles for Indra Intake" });
    await user.click(within(dialog).getByRole("checkbox", { name: /Reviewer/ }));
    await user.type(within(dialog).getByLabelText("Reason for the change"), "Covering review queue");
    await user.click(within(dialog).getByRole("button", { name: "Save roles" }));
    expect(await screen.findByText("Roles updated for Indra Intake")).toBeInTheDocument();
    expect(body).toEqual({ roles: ["intake_operator", "reviewer"], reason: "Covering review queue" });
    await waitFor(() => expect(within(section).getByText("Indra Intake").closest("tr")!).toHaveTextContent("Intake operator, Reviewer"));
  });
});
