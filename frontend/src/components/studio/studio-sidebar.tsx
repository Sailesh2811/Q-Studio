import { DatasetsPanel } from "@/components/datasets/datasets-panel";
import { ExtensionsPanel } from "@/components/extensions/extensions-panel";
import { ComponentPalette } from "@/components/studio/component-palette";
import { ProjectNavigator } from "@/components/studio/project-navigator";
import { RecentRunsFooter, recentRuns } from "@/components/studio/recent-runs";
import { StudioFileTree } from "@/components/studio/studio-file-tree";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { SessionRun } from "@/hooks/use-workspace";
import { projectsApi } from "@/lib/api/projects";
import { cn } from "@/lib/cn";
import type { PanelId, TreeNode, Workflow } from "@/types";
import { ChevronsUp, Plus } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

const MIN_WIDTH = 200;
const MAX_WIDTH = 420;
const DEFAULT_WIDTH = 292;
const RAIL_WIDTH = 40;

const HEADER_ACTIONS = [
  { id: "new", label: "New workflow", icon: Plus },
  { id: "collapse", label: "Collapse all", icon: ChevronsUp },
] as const;

const TITLES: Record<PanelId, string> = {
  explorer: "Project",
  components: "Components",
  files: "Files",
  datasets: "Datasets",
  extensions: "Extensions",
};

/**
 * The project explorer panel. A tonal step above the ground rather than a
 * bordered region — the target uses almost no 1px lines.
 */
export function StudioSidebar({
  panelId,
  projectName,
  crystalOpen,
  activeObjectId,
  workflows,
  runs,
  onNewWorkflow,
  onOpenWorkflow,
  onOpenRun,
  onOpenComponent,
  onOpenSynced,
  tree,
  expanded,
  selectedId,
  onToggle,
  onOpenFile,
  onCollapseAll,
  onOpenDataset,
  workflowList,
  codeMode,
  codeWide,
  codePanelHostRef,
  onShowCodeTools,
  extensions,
}: {
  /** The Project panel's workflow list (see WorkflowList). */
  workflowList?: React.ComponentProps<typeof ProjectNavigator>["list"];
  /** Which panel the rail has selected. */
  panelId: PanelId;
  projectName: string;
  /** Whether a workflow tab is open to receive palette drops. */
  crystalOpen: boolean;
  /** Workflow or component id the workspace is currently showing. */
  activeObjectId: string | null;
  workflows: Workflow[];
  runs: SessionRun[];
  onNewWorkflow: () => void;
  onOpenWorkflow: (id: string) => void;
  /** A recent run: its workflow, on its run history (not just the canvas it may already show). */
  onOpenRun?: (workflowId: string) => void;
  onOpenComponent: (id: string) => void;
  onOpenSynced?: (id: string) => void;
  tree: TreeNode[];
  expanded: Set<string>;
  selectedId: string | null;
  onToggle: (id: string) => void;
  onOpenFile: (node: TreeNode) => void;
  onCollapseAll: () => void;
  onOpenDataset: (id: string, name: string) => void;
  /** Show the Code view's named tools and active panel instead of Flow's sidebar panels. */
  codeMode?: boolean;
  /** The Code view's Data panel needs extra width. */
  codeWide?: boolean;
  codePanelHostRef?: (el: HTMLDivElement | null) => void;
  /** Shown in the header when Code view is open while viewing a StudioRail panel. */
  onShowCodeTools?: () => void;
  /** The Extensions view: what is installed; details and browsing open in the middle. */
  extensions?: React.ComponentProps<typeof ExtensionsPanel>;
}) {
  const [width, setWidth] = useState(DEFAULT_WIDTH);
  // The width is a per-user setting: loaded once, saved a moment after a change.
  const loadedWidth = useRef(false);
  useEffect(() => {
    let live = true;
    projectsApi
      .getSetting<number>("panel_width")
      .then((w) => {
        if (live && typeof w === "number")
          setWidth(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, w)));
      })
      .catch(() => undefined)
      .finally(() => {
        loadedWidth.current = true;
      });
    return () => {
      live = false;
    };
  }, []);
  useEffect(() => {
    if (!loadedWidth.current) return;
    const t = window.setTimeout(
      () => void projectsApi.putSetting("panel_width", width).catch(() => {}),
      600,
    );
    return () => window.clearTimeout(t);
  }, [width]);
  const dragging = useRef(false);
  const recent = useMemo(() => recentRuns(workflows, runs), [workflows, runs]);
  const summary = useMemo(() => {
    const today = new Date().toDateString();
    const ranToday = runs.filter(
      (r) => new Date(r.startedAt).toDateString() === today,
    ).length;
    const n = workflows.length;
    return [
      `${n} workflow${n === 1 ? "" : "s"}`,
      ranToday ? `${ranToday} run${ranToday === 1 ? "" : "s"} today` : null,
    ]
      .filter(Boolean)
      .join(" · ");
  }, [workflows, runs]);

  const onPointerDown = useCallback((event: React.PointerEvent) => {
    dragging.current = true;
    event.currentTarget.setPointerCapture(event.pointerId);
  }, []);

  useEffect(() => {
    const onMove = (event: PointerEvent) => {
      if (!dragging.current) return;
      setWidth(
        Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, event.clientX - RAIL_WIDTH)),
      );
    };
    const onUp = () => {
      dragging.current = false;
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, []);

  return (
    <div
      data-studio-area="sidebar"
      className="qs-panel-in-left relative flex shrink-0 flex-col overflow-hidden rounded-lg bg-panel"
      style={{ width: codeMode && codeWide ? Math.max(width, 480) : width }}
    >
      {codeMode ? (
        <>
          <div className="flex h-[34px] shrink-0 items-center pl-3 pr-2">
            <span className="min-w-0 truncate text-mmd font-medium text-foreground">
              Code
            </span>
          </div>
          <div
            ref={codePanelHostRef}
            className="flex min-h-0 flex-1 flex-col"
          />
        </>
      ) : (
        <>
          <div
            className={cn(
              "flex shrink-0 items-center gap-1 pl-3 pr-2",
              panelId === "explorer" ? "h-[46px]" : "h-[34px]",
            )}
          >
            {panelId === "explorer" ? (
              <span className="flex min-w-0 flex-col">
                <span
                  className="min-w-0 truncate text-mmd font-semibold leading-tight text-foreground"
                  title={projectName}
                >
                  {projectName || TITLES.explorer}
                </span>
                <span className="min-w-0 truncate text-xxs leading-tight text-faint">
                  {summary}
                </span>
              </span>
            ) : (
              <span className="min-w-0 truncate text-mmd font-medium text-foreground">
                {TITLES[panelId]}
              </span>
            )}

            <div className="ml-auto flex shrink-0 items-center">
              {onShowCodeTools ? (
                <button
                  type="button"
                  onClick={onShowCodeTools}
                  className="mr-1 rounded px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  Code tools
                </button>
              ) : null}
              {/* "Collapse all" folds the Files tree, so it is offered there only (elsewhere it did nothing). */}
              {(panelId === "datasets" || panelId === "extensions"
                ? []
                : HEADER_ACTIONS.filter(
                    (a) => a.id !== "collapse" || panelId === "files",
                  )
              ).map((action) => {
                const Icon = action.icon;
                return (
                  <Tooltip key={action.id} delayDuration={400}>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        aria-label={action.label}
                        disabled={
                          action.id === "collapse" && expanded.size === 0
                        }
                        title={
                          action.id === "collapse" && expanded.size === 0
                            ? "Nothing is expanded"
                            : undefined
                        }
                        onClick={
                          action.id === "collapse"
                            ? onCollapseAll
                            : action.id === "new"
                              ? onNewWorkflow
                              : undefined
                        }
                        className="flex h-6 w-6 items-center justify-center rounded text-faint transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-40"
                      >
                        <Icon
                          className="h-3.5 w-3.5"
                          strokeWidth={1.5}
                          aria-hidden="true"
                        />
                      </button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom">
                      {action.label}
                    </TooltipContent>
                  </Tooltip>
                );
              })}
            </div>
          </div>

          {panelId === "components" ? (
            <div className="min-h-0 flex-1">
              <ComponentPalette canDrop={crystalOpen} />
            </div>
          ) : panelId === "datasets" ? (
            <div className="custom-scroll min-h-0 flex-1 overflow-y-auto">
              <DatasetsPanel onOpenDataset={onOpenDataset} />
            </div>
          ) : panelId === "extensions" ? (
            extensions ? (
              <ExtensionsPanel {...extensions} />
            ) : null
          ) : (
            <div className="custom-scroll min-h-0 flex-1 overflow-y-auto">
              {panelId === "files" ? (
                <StudioFileTree
                  nodes={tree}
                  expanded={expanded}
                  selectedId={selectedId}
                  onToggle={onToggle}
                  onOpenFile={onOpenFile}
                />
              ) : (
                <ProjectNavigator
                  workflows={workflows}
                  activeId={activeObjectId}
                  onOpenWorkflow={onOpenWorkflow}
                  onOpenComponent={onOpenComponent}
                  onOpenSynced={onOpenSynced}
                  list={workflowList}
                />
              )}
            </div>
          )}

          {panelId === "explorer" ? (
            <RecentRunsFooter
              runs={recent}
              onOpen={onOpenRun ?? onOpenWorkflow}
            />
          ) : null}
        </>
      )}

      {/* Resize sash: draggable and nudgeable with the arrow keys. */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize sidebar"
        aria-valuenow={width}
        aria-valuemin={MIN_WIDTH}
        aria-valuemax={MAX_WIDTH}
        tabIndex={0}
        onPointerDown={onPointerDown}
        onKeyDown={(event) => {
          const step = event.shiftKey ? 32 : 8;
          if (event.key === "ArrowLeft") {
            event.preventDefault();
            setWidth((w) => Math.max(MIN_WIDTH, w - step));
          } else if (event.key === "ArrowRight") {
            event.preventDefault();
            setWidth((w) => Math.min(MAX_WIDTH, w + step));
          }
        }}
        className={cn(
          "absolute right-0 top-0 z-10 h-full w-[5px] cursor-col-resize",
          "transition-colors hover:bg-ink/10 focus-visible:bg-ink/20 focus-visible:outline-none",
        )}
      />
    </div>
  );
}
