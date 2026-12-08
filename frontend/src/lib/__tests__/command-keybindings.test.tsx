// @vitest-environment jsdom
import { CommandProvider, useCommandList, useCommands } from "@/lib/commands";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(cleanup);

function Probe({ run, disabled = false }: { run: () => void; disabled?: boolean }) {
  useCommands("probe", [
    { id: "settings", group: "Go to", label: "Settings", keybinding: "Mod+,", disabled, run },
  ]);
  const { commands } = useCommandList();
  return <span data-testid="shortcut">{commands.find((c) => c.id === "settings")?.shortcut}</span>;
}

describe("registry key bindings", () => {
  it("runs the command for its chord and shows the chord", () => {
    const run = vi.fn();
    render(
      <CommandProvider>
        <Probe run={run} />
      </CommandProvider>,
    );
    expect(screen.getByTestId("shortcut").textContent).toBe("Ctrl+,");
    act(() => {
      fireEvent.keyDown(window, { key: ",", ctrlKey: true });
    });
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("does nothing for a disabled command or after unmount", () => {
    const run = vi.fn();
    const { unmount } = render(
      <CommandProvider>
        <Probe run={run} disabled />
      </CommandProvider>,
    );
    fireEvent.keyDown(window, { key: ",", ctrlKey: true });
    unmount();
    fireEvent.keyDown(window, { key: ",", ctrlKey: true });
    expect(run).not.toHaveBeenCalled();
  });
});
