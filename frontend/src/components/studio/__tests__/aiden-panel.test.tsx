// @vitest-environment jsdom
import { AidenPage } from "@/components/studio/aiden-page";
import { AidenPanel } from "@/components/studio/aiden-panel";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(cleanup);

describe("Aiden's panel", () => {
  it("says Aiden is ready, coming soon and in pilot trials, and closes", () => {
    const close = vi.fn();
    render(<AidenPanel onClose={close} />);
    expect(screen.getByRole("complementary", { name: "Aiden" })).toBeTruthy();
    expect(
      screen.getByRole("heading", {
        name: "Aiden, Qaulium's own AI, is ready to assist you.",
      }),
    ).toBeTruthy();
    expect(screen.getByText("Coming soon")).toBeTruthy();
    expect(screen.getByText("In pilot trials now.")).toBeTruthy();
    // The message box is there, off: nothing can be sent.
    expect(
      (
        screen.getByRole("button", {
          name: /Send to Aiden/,
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Close Aiden" }));
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("the page (an old tab) says the same thing", () => {
    render(<AidenPage />);
    expect(screen.getByText("In pilot trials now.")).toBeTruthy();
    expect(screen.getByText(/does not include it yet/)).toBeTruthy();
  });
});
