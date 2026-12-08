// @vitest-environment jsdom
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";

/**
 * Phase 2.0 M9 (accessibility): the Simulation window and the scenario builder open from code, with no Radix
 * Trigger. Radix then returned focus to <body> on close; DialogContent now returns it to the opener.
 */
function OpenedFromCode() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open simulation
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        {open ? (
          <DialogContent aria-describedby="d">
            <DialogTitle>Simulation</DialogTitle>
            <DialogDescription id="d">frames</DialogDescription>
            <button type="button">Play</button>
          </DialogContent>
        ) : null}
      </Dialog>
    </>
  );
}

afterEach(cleanup);

describe("DialogContent focus", () => {
  it("moves focus into the dialog and returns it to the opener on Escape", async () => {
    render(<OpenedFromCode />);
    const opener = screen.getByRole("button", { name: "Open simulation" });
    opener.focus();
    act(() => opener.click());
    const dialog = await screen.findByRole("dialog");
    await waitFor(() =>
      expect(dialog.contains(document.activeElement)).toBe(true),
    );
    fireEvent.keyDown(document.activeElement ?? dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(opener));
  });

  it("returns focus to the opener when closed with its Close button", async () => {
    render(<OpenedFromCode />);
    const opener = screen.getByRole("button", { name: "Open simulation" });
    opener.focus();
    act(() => opener.click());
    const close = await screen.findByRole("button", { name: "Close" });
    act(() => close.click());
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(opener));
  });
});
