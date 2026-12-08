// @vitest-environment jsdom
import {
  NotebookSidebarContext,
  type RailPanel,
  ToolRail,
} from "@/components/notebook/tool-rail";
import { StudioRail } from "@/components/studio/studio-rail";
import { StudioSidebar } from "@/components/studio/studio-sidebar";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { PanelId } from "@/types";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { useMemo, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/projects", () => ({
  projectsApi: {
    getSetting: vi.fn().mockResolvedValue(undefined),
    putSetting: vi.fn().mockResolvedValue(undefined),
  },
}));

afterEach(cleanup);

function Harness({ initialCode }: { initialCode: boolean }) {
  const [codeMode, setCodeMode] = useState(initialCode);
  const [showCodeSidebar, setShowCodeSidebar] = useState(true);
  const [panelId, setPanelId] = useState<PanelId>("files");
  const [railPanel, setRailPanel] = useState<RailPanel | null>("contents");
  const [codePanelOpen, setCodePanelOpen] = useState<RailPanel | null>(null);
  const [panelHost, setPanelHost] = useState<HTMLDivElement | null>(null);

  const codeSidebarActive = codeMode && showCodeSidebar;
  const ctx = useMemo(
    () => ({
      active: codeSidebarActive,
      sidebarHost: panelHost,
      onPanelChange: setCodePanelOpen,
    }),
    [codeSidebarActive, panelHost],
  );

  return (
    <TooltipProvider>
      <NotebookSidebarContext.Provider value={ctx}>
        <button
          type="button"
          onClick={() => {
            setCodeMode((v) => {
              const next = !v;
              if (next) setShowCodeSidebar(true);
              return next;
            });
          }}
        >
          Switch mode
        </button>
        <div className="flex">
          <StudioRail
            activePanelId={panelId}
            onSelectPanel={(id) => {
              setPanelId(id);
              setShowCodeSidebar(false);
            }}
          />
          <StudioSidebar
            codeMode={codeSidebarActive}
            codeWide={codePanelOpen === "data"}
            codePanelHostRef={setPanelHost}
            onShowCodeTools={
              codeMode && !showCodeSidebar
                ? () => setShowCodeSidebar(true)
                : undefined
            }
            panelId={panelId}
            projectName="Demo"
            crystalOpen={!codeMode}
            activeObjectId={null}
            workflows={[]}
            runs={[]}
            onNewWorkflow={() => {}}
            onOpenWorkflow={() => {}}
            onOpenComponent={() => {}}
            tree={[]}
            expanded={new Set()}
            selectedId={null}
            onToggle={() => {}}
            onOpenFile={() => {}}
            onCollapseAll={() => {}}
            onOpenDataset={() => {}}
          />
          <main data-testid="editor-body">
            {codeMode ? (
              <ToolRail
                open={railPanel}
                onOpen={setRailPanel}
                wide={railPanel === "data"}
              >
                <div>Panel body: {railPanel}</div>
              </ToolRail>
            ) : (
              <div>Flow canvas</div>
            )}
          </main>
        </div>
      </NotebookSidebarContext.Provider>
    </TooltipProvider>
  );
}

describe("Flow / Code sidebar switching", () => {
  it("keeps the leftmost StudioRail unchanged and switches the left sidebar to named Code tools", () => {
    render(<Harness initialCode={false} />);

    // In Flow mode, StudioRail shows Project/Components/Files/Datasets and StudioSidebar shows Files.
    const nav = screen.getByRole("navigation", { name: "Studio sections" });
    expect(within(nav).getByRole("button", { name: "Project" })).toBeTruthy();
    expect(within(nav).getByRole("button", { name: "Files" })).toBeTruthy();
    const sidebar = document.querySelector<HTMLElement>(
      '[data-studio-area="sidebar"]',
    );
    if (!sidebar) throw new Error("expected sidebar container");
    expect(within(sidebar).getByText("Files")).toBeTruthy();

    // Switch to Code mode: leftmost StudioRail stays unchanged; StudioSidebar shows named Notebook tools + Contents.
    fireEvent.click(screen.getByRole("button", { name: "Switch mode" }));
    expect(within(nav).getByRole("button", { name: "Project" })).toBeTruthy();
    expect(within(nav).getByRole("button", { name: "Datasets" })).toBeTruthy();
    expect(
      within(nav).queryByRole("toolbar", { name: "Notebook tools" }),
    ).toBeNull();
    expect(
      within(screen.getByTestId("editor-body")).queryByRole("toolbar", {
        name: "Notebook tools",
      }),
    ).toBeNull();

    const nbToolbar = within(sidebar).getByRole("toolbar", {
      name: "Notebook tools",
    });
    for (const label of [
      "Contents",
      "Find and replace",
      "Snippets",
      "Variables",
      "Secrets",
      "Files",
      "Data",
    ]) {
      expect(
        within(nbToolbar).getByRole("button", { name: label }).textContent,
      ).toContain(label);
    }
    expect(
      within(sidebar).getByRole("region", { name: "Contents" }),
    ).toBeTruthy();
    expect(within(sidebar).getByText("Panel body: contents")).toBeTruthy();

    // Clicking another named tool switches the panel inside StudioSidebar.
    fireEvent.click(
      within(nbToolbar).getByRole("button", { name: "Find and replace" }),
    );
    expect(
      within(sidebar).getByRole("region", { name: "Find and replace" }),
    ).toBeTruthy();

    // Escape closes the active panel region while keeping the named tools list available.
    fireEvent.keyDown(
      within(nbToolbar).getByRole("button", { name: "Find and replace" }),
      { key: "Escape" },
    );
    expect(
      within(sidebar).queryByRole("region", { name: "Find and replace" }),
    ).toBeNull();
    expect(
      within(nbToolbar).getByRole("button", { name: "Find and replace" }),
    ).toBeTruthy();

    // Clicking a leftmost StudioRail button while in Code mode shows that panel with a "Code tools" return button.
    fireEvent.click(within(nav).getByRole("button", { name: "Project" }));
    expect(within(sidebar).getByText("Demo")).toBeTruthy();
    fireEvent.click(within(sidebar).getByRole("button", { name: "Code tools" }));
    expect(
      within(sidebar).getByRole("toolbar", { name: "Notebook tools" }),
    ).toBeTruthy();

    // Switching back to Flow mode restores Flow's sidebar.
    fireEvent.click(screen.getByRole("button", { name: "Switch mode" }));
    expect(within(sidebar).getByText("Demo")).toBeTruthy();
  });
});
