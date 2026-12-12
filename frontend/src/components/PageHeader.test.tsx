import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { PageHeader } from "./PageHeader";

describe("PageHeader", () => {
  it("renders a breadcrumb to the parent list, marks the current page, and shows status beside the title", () => {
    render(
      <MemoryRouter>
        <PageHeader title="Case LN-1" breadcrumb={[{ label: "Loan cases", to: "/cases" }]} status={<span>Open</span>} />
      </MemoryRouter>,
    );
    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getByRole("link", { name: "Loan cases" })).toHaveAttribute("href", "/cases");
    expect(within(crumbs).getByText("Case LN-1")).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { level: 1, name: "Case LN-1" })).toBeInTheDocument();
    expect(screen.getByText("Open")).toBeInTheDocument();
  });

  it("has no breadcrumb unless asked", () => {
    render(
      <MemoryRouter>
        <PageHeader title="Overview" />
      </MemoryRouter>,
    );
    expect(screen.queryByRole("navigation", { name: "Breadcrumb" })).not.toBeInTheDocument();
  });
});
