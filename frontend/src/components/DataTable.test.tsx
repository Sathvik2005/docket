import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Page } from "../api/types";
import type { Resource } from "../hooks/useResource";
import { DataTable, FilterBar, type Column } from "./DataTable";
import { Empty } from "./States";

interface Row {
  id: string;
  name: string;
  count: number;
}

const columns: Column<Row>[] = [
  { header: "Name", primary: true, render: (r) => r.name },
  { header: "Count", numeric: true, render: (r) => r.count },
];

function resource(state: Resource<Page<Row>>["state"]): Resource<Page<Row>> {
  return { state, refreshing: false, refreshError: null, refresh: () => {} } as Resource<Page<Row>>;
}

describe("DataTable", () => {
  it("marks the identifying and numeric columns", () => {
    const page = { items: [{ id: "1", name: "Alpha", count: 3 }], next_cursor: null } as Page<Row>;
    render(
      <DataTable caption="Things" resource={resource({ kind: "loaded", data: page, source: "live", loadedAt: new Date() })} columns={columns} rowKey={(r) => r.id} emptyTitle="None" />,
    );
    const table = screen.getByRole("table", { name: "Things" });
    expect(within(table).getByRole("columnheader", { name: "Count" })).toHaveClass("num");
    expect(within(table).getByRole("cell", { name: "Alpha" })).toHaveClass("cell-primary");
    expect(within(table).getByRole("cell", { name: "3" })).toHaveClass("num");
  });

  it("shows a loading status with a skeleton, then the empty state with its action", () => {
    const { rerender } = render(
      <DataTable caption="Things" resource={resource({ kind: "loading" })} columns={columns} rowKey={(r) => r.id} emptyTitle="None" />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Loading");
    rerender(
      <DataTable
        caption="Things"
        resource={resource({ kind: "loaded", data: { items: [], next_cursor: null } as Page<Row>, source: "live", loadedAt: new Date() })}
        columns={columns}
        rowKey={(r) => r.id}
        emptyTitle="Nothing here"
      />,
    );
    expect(screen.getByText("Nothing here")).toBeInTheDocument();
    rerender(<Empty title="Empty" action={<button type="button">Create one</button>} />);
    expect(screen.getByRole("button", { name: "Create one" })).toBeInTheDocument();
  });
});

describe("FilterBar chips", () => {
  const fields = [{ name: "stage", label: "Stage", type: "select" as const, options: [{ value: "application", label: "Application" }] }];

  it("shows applied filters as removable chips and hides Clear when nothing is active", async () => {
    const user = userEvent.setup();
    const onApply = vi.fn();
    const { rerender } = render(<FilterBar fields={fields} values={{}} onApply={onApply} />);
    expect(screen.queryByRole("button", { name: "Clear" })).not.toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Active filters" })).not.toBeInTheDocument();

    rerender(<FilterBar fields={fields} values={{ stage: "application" }} onApply={onApply} />);
    const chips = screen.getByRole("list", { name: "Active filters" });
    expect(within(chips).getByText("Application")).toBeInTheDocument();
    await user.click(within(chips).getByRole("button", { name: "Remove filter Stage" }));
    expect(onApply).toHaveBeenCalledWith({});
  });
});
