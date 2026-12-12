import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { renderApp } from "../render";
import { server } from "../server";

const draft = {
  id: "rv-1",
  rule_id: "r-1",
  rule_code: "need_pay_stub",
  rule_name: "Pay stub needed",
  category: "document_requirement",
  version_number: 1,
  status: "draft",
  definition: { when: { fact: "case.stage", op: "exists" }, then: [] },
  config_hash: "x",
  guideline_section_id: null,
  effective_from: "2026-01-01",
  effective_to: null,
  created_by: null,
  approved_by: null,
  applicability: [],
  tests: [],
};

describe("rules page forms", () => {
  it("adds a test case through a dialog and refuses invalid JSON instead of crashing", async () => {
    const user = userEvent.setup();
    const posted: unknown[] = [];
    server.use(
      http.get("*/api/v1/mortgage/guidelines", () => HttpResponse.json([])),
      http.get("*/api/v1/mortgage/rules", () => HttpResponse.json([draft])),
      http.post("*/api/v1/mortgage/rule-versions/rv-1/tests", async ({ request }) => {
        posted.push(await request.json());
        return HttpResponse.json(draft, { status: 201 });
      }),
    );
    renderApp("/rules");
    await user.click(await screen.findByRole("button", { name: "Add test…" }));
    const dialog = screen.getByRole("dialog", { name: "Add a test case" });
    const add = within(dialog).getByRole("button", { name: "Add test" });
    expect(add).toBeDisabled(); // a name is required

    await user.type(within(dialog).getByLabelText("Test name"), "fires");
    const facts = within(dialog).getByLabelText("Facts (JSON object)");
    await user.clear(facts);
    await user.type(facts, "not json");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(/JSON/i);
    expect(add).toBeDisabled();

    await user.clear(facts);
    await user.click(facts);
    await user.paste('{"case.stage": "verification"}');
    await waitFor(() => expect(add).toBeEnabled());
    await user.click(add);
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toEqual({ name: "fires", context: { "case.stage": "verification" }, expect_match: true });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("checks the new rule's JSON as you type and keeps Create disabled until it parses", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("*/api/v1/mortgage/guidelines", () => HttpResponse.json([])),
      http.get("*/api/v1/mortgage/rules", () => HttpResponse.json([])),
    );
    renderApp("/rules");
    const definition = await screen.findByLabelText("Definition (JSON)");
    const create = screen.getByRole("button", { name: "Create draft" });
    expect(create).toBeEnabled();
    await user.clear(definition);
    await user.type(definition, "{{ nope");
    expect(await screen.findByText(/JSON|Expected/i, { selector: ".field-error" })).toBeInTheDocument();
    expect(create).toBeDisabled();
  });
});
