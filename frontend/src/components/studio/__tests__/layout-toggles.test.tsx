// @vitest-environment jsdom
import { StudioRail } from "@/components/studio/studio-rail";
import { StudioRightRail } from "@/components/studio/studio-right-rail";
import { StudioStatusBar } from "@/components/studio/studio-status-bar";
import { TooltipProvider } from "@/components/ui/tooltip";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(cleanup);

describe("the rails fold to an edge and unfold", () => {
  it("the left rail hides its buttons when collapsed and keeps one chevron to show it again", () => {
    const toggle = vi.fn();
    const { rerender } = render(
      <TooltipProvider>
        <StudioRail activePanelId="explorer" onSelectPanel={() => {}} onToggleCollapsed={toggle} />
      </TooltipProvider>,
    );
    expect(screen.getByRole("button", { name: "Project" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Hide the left rail" }));
    expect(toggle).toHaveBeenCalledTimes(1);
    rerender(
      <TooltipProvider>
        <StudioRail activePanelId="explorer" onSelectPanel={() => {}} onToggleCollapsed={toggle} collapsed />
      </TooltipProvider>,
    );
    expect(screen.queryByRole("button", { name: "Project" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show the left rail" }));
    expect(toggle).toHaveBeenCalledTimes(2);
  });

  it("the right rail does the same, and its buttons are off without a workflow", () => {
    const toggle = vi.fn();
    render(
      <TooltipProvider>
        <StudioRightRail active={null} enabled={false} onSelect={() => {}} onToggleCollapsed={toggle} />
      </TooltipProvider>,
    );
    expect((screen.getByRole("button", { name: "Inspector" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Hide the right rail" }));
    expect(toggle).toHaveBeenCalledTimes(1);
  });
});

describe("the status bar's panel toggles", () => {
  it("toggles the left panel, and the right one only while a workflow is open", () => {
    const left = vi.fn();
    const right = vi.fn();
    const { rerender } = render(
      <StudioStatusBar onToggleSidebar={left} savedAt={null} saveFailed={false} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Toggle the left panel" }));
    expect(left).toHaveBeenCalledTimes(1);
    expect((screen.getByRole("button", { name: "Toggle the right panel" }) as HTMLButtonElement).disabled).toBe(true);
    rerender(
      <StudioStatusBar onToggleSidebar={left} savedAt={null} saveFailed={false} onToggleRightPanel={right} rightPanelOpen />,
    );
    const btn = screen.getByRole("button", { name: "Toggle the right panel" });
    expect(btn.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(btn);
    expect(right).toHaveBeenCalledTimes(1);
  });
});
