import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { useMutation } from "./useMutation";

function Btn({ fn }: { fn: () => Promise<string> }) {
  const m = useMutation(fn);
  return (
    <>
      <button type="button" onClick={() => void m.run()}>
        Go
      </button>
      {m.pending && <span>pending</span>}
    </>
  );
}

describe("useMutation", () => {
  it("sends one request when clicked twice before the first finishes", async () => {
    let calls = 0;
    let release!: () => void;
    const fn = () => {
      calls++;
      return new Promise<string>((r) => (release = () => r("ok")));
    };
    render(<Btn fn={fn} />);
    const btn = screen.getByRole("button", { name: "Go" });
    // fireEvent-level double click: both land before React re-renders.
    btn.click();
    btn.click();
    expect(calls).toBe(1);
    release();
    await waitFor(() => expect(screen.queryByText("pending")).not.toBeInTheDocument());
    await userEvent.click(btn);
    expect(calls).toBe(2);
    release();
  });
});
