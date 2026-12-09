import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { formatChord } from "@/lib/keys";
import type { PanelId, RightPanelId } from "@/types";

/** The docs site: the copy the web server serves at /docs/. */
export const DOCS_URL = "/docs/";

const TRIGGER =
  "shrink-0 text-[13px] text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

export function Key({ chord }: { chord: string }) {
  return (
    <span className="ml-auto pl-6 font-mono text-[11px] text-faint">
      {formatChord(chord)}
    </span>
  );
}

/** The workflow views the Go and Run menus switch to (the run bar's view menu has the same). */
export type MenuView =
  | "Build"
  | "Run"
  | "Results"
  | "History"
  | "Compare"
  | "Compilers"
  | "Debug";

export type EditActions = {
  /** False while no workflow is open: the items are disabled. */
  enabled: boolean;
  onUndo: () => void;
  onRedo: () => void;
  /** The palette, on "Add node". */
  onAddNode: () => void;
  onRename: () => void;
  onDuplicate: () => void;
};

export type GoActions = {
  /** Quick open: the palette, workflows only. */
  onQuickOpen: () => void;
  onPanel: (id: PanelId) => void;
  onMarketplace: () => void;
  onArtifacts: () => void;
  onSettings: () => void;
  /** A view of the open workflow; disabled while none is open. */
  workflowOpen: boolean;
  onView: (view: MenuView) => void;
};

export type RunActions = {
  workflowOpen: boolean;
  onRun: () => void;
  onView: (view: MenuView) => void;
  onRightPanel: (id: RightPanelId) => void;
};

export type HelpActions = {
  onPalette: () => void;
  onAbout: () => void;
};

/** Edit: undo and redo on the canvas, Add node, and the open workflow's name. */
export function EditMenu(edit: EditActions) {
  const off = !edit.enabled;
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button type="button" className={TRIGGER}>
          Edit
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="min-w-[14rem]">
        <DropdownMenuItem disabled={off} onSelect={edit.onUndo}>
          Undo <Key chord="Mod+Z" />
        </DropdownMenuItem>
        <DropdownMenuItem disabled={off} onSelect={edit.onRedo}>
          Redo <Key chord="Mod+Shift+Z" />
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem disabled={off} onSelect={edit.onAddNode}>
          Add node…
        </DropdownMenuItem>
        <DropdownMenuItem disabled={off} onSelect={edit.onRename}>
          Rename workflow…
        </DropdownMenuItem>
        <DropdownMenuItem disabled={off} onSelect={edit.onDuplicate}>
          Duplicate workflow
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

const PANELS: { id: PanelId; label: string }[] = [
  { id: "explorer", label: "Project" },
  { id: "components", label: "Components" },
  { id: "files", label: "Files" },
  { id: "datasets", label: "Datasets" },
  { id: "extensions", label: "Extensions" },
];

const WORKFLOW_VIEWS: { view: MenuView; label: string }[] = [
  { view: "Build", label: "Canvas / notebook" },
  { view: "Run", label: "Run settings" },
  { view: "Results", label: "Results" },
  { view: "History", label: "History" },
  { view: "Compare", label: "Compare" },
  { view: "Compilers", label: "Compilers" },
  { view: "Debug", label: "Debug" },
];

/** Go: a workflow by name, the left panel's views, the pages, and the open workflow's views. */
export function GoMenu(go: GoActions) {
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button type="button" className={TRIGGER}>
          Go
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="min-w-[15rem]">
        <DropdownMenuItem onSelect={go.onQuickOpen}>
          Go to workflow… <Key chord="Mod+P" />
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuLabel>Left panel</DropdownMenuLabel>
        {PANELS.map((p) => (
          <DropdownMenuItem key={p.id} onSelect={() => go.onPanel(p.id)}>
            {p.label}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={go.onMarketplace}>Marketplace</DropdownMenuItem>
        <DropdownMenuItem onSelect={go.onArtifacts}>Artifacts</DropdownMenuItem>
        <DropdownMenuItem onSelect={go.onSettings}>
          Settings <Key chord="Mod+," />
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuLabel>This workflow</DropdownMenuLabel>
        {WORKFLOW_VIEWS.map((v) => (
          <DropdownMenuItem
            key={v.view}
            disabled={!go.workflowOpen}
            onSelect={() => go.onView(v.view)}
          >
            {v.label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Run: run the open workflow, its run settings, and what a run leaves behind. */
export function RunMenu(run: RunActions) {
  const off = !run.workflowOpen;
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button type="button" className={TRIGGER}>
          Run
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="min-w-[14rem]">
        <DropdownMenuItem disabled={off} onSelect={run.onRun}>
          Run workflow
        </DropdownMenuItem>
        <DropdownMenuItem disabled={off} onSelect={() => run.onView("Run")}>
          Run settings and log
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem disabled={off} onSelect={() => run.onView("Results")}>
          Results
        </DropdownMenuItem>
        <DropdownMenuItem disabled={off} onSelect={() => run.onRightPanel("runs")}>
          Runs
        </DropdownMenuItem>
        <DropdownMenuItem disabled={off} onSelect={() => run.onRightPanel("checks")}>
          Checks report
        </DropdownMenuItem>
        <DropdownMenuItem
          disabled={off}
          onSelect={() => run.onRightPanel("artifacts")}
        >
          Artifacts of this workflow
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem disabled={off} onSelect={() => run.onView("Compare")}>
          Compare backends
        </DropdownMenuItem>
        <DropdownMenuItem disabled={off} onSelect={() => run.onView("Compilers")}>
          Compilers
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

const GUIDES: { label: string; page: string }[] = [
  { label: "Getting started", page: "getting-started" },
  { label: "The workspace", page: "tour" },
  { label: "Running a workflow", page: "running" },
  { label: "Backends", page: "backends" },
  { label: "Keyboard shortcuts (Code view)", page: "code-view#keyboard" },
];

/** Help: the documentation, the palette, and About. */
export function HelpMenu(help: HelpActions) {
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button type="button" className={TRIGGER}>
          Help
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="min-w-[15rem]">
        <DropdownMenuItem asChild>
          <a href={DOCS_URL} target="_blank" rel="noreferrer">
            Documentation
          </a>
        </DropdownMenuItem>
        {GUIDES.map((g) => (
          <DropdownMenuItem key={g.page} asChild>
            <a href={`${DOCS_URL}guide/${g.page}`} target="_blank" rel="noreferrer">
              {g.label}
            </a>
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={help.onPalette}>
          Search commands… <Key chord="Mod+Shift+P" />
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={help.onAbout}>
          About Qaulium Studio
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
