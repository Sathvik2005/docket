import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { ConfirmDialog } from "./ConfirmDialog";

function Harness({ onConfirm, withReason = false, pending = false }: { onConfirm: (r: string) => void; withReason?: boolean; pending?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open
      </button>
      <ConfirmDialog
        open={open}
        title="Replay it?"
        confirmLabel="Replay"
        reason={withReason ? { label: "Reason", minLength: 10 } : undefined}
        pending={pending}
        onConfirm={onConfirm}
        onCancel={() => setOpen(false)}
      >
        <p>Body</p>
      </ConfirmDialog>
    </>
  );
}

describe("ConfirmDialog", () => {
  it("moves focus in, traps Tab, and restores focus on Escape", async () => {
    const user = userEvent.setup();
    render(<Harness onConfirm={vi.fn()} />);
    const opener = screen.getByRole("button", { name: "Open" });
    await user.click(opener);
    const dialog = screen.getByRole("dialog", { name: "Replay it?" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    const cancel = screen.getByRole("button", { name: "Cancel" });
    const confirm = screen.getByRole("button", { name: "Replay" });
    expect(cancel).toHaveFocus();
    await user.tab();
    expect(confirm).toHaveFocus();
    await user.tab();
    expect(cancel).toHaveFocus(); // wrapped
    await user.tab({ shift: true });
    expect(confirm).toHaveFocus(); // wrapped backwards
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("requires a reason of the minimum length before confirming", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} withReason />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    const reason = screen.getByLabelText("Reason");
    expect(reason).toHaveFocus();
    const confirm = screen.getByRole("button", { name: "Replay" });
    expect(confirm).toBeDisabled();
    await user.type(reason, "too short");
    expect(confirm).toBeDisabled();
    await user.type(reason, " but now long enough");
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledWith("too short but now long enough");
  });

  it("does not close on Escape while a request is in flight", async () => {
    const user = userEvent.setup();
    render(<Harness onConfirm={vi.fn()} pending />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    await user.keyboard("{Escape}");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Working…" })).toBeDisabled();
  });
});
