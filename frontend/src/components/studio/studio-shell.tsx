import { api } from "@/lib/api/client";
import { currentRunId, runLinkTarget } from "@/lib/run-route";
import { ArtifactsView } from "@/components/artifacts/artifacts-view";
import { BatteriesPage } from "@/components/batteries/batteries-page";
import { GiftCard } from "@/components/batteries/gift-card";
import { PlansPage } from "@/components/batteries/plans-page";
import { DatasetPage } from "@/components/datasets/dataset-page";
import {
  OPEN_DATASET,
  OPEN_MARKETPLACE,
} from "@/components/datasets/dataset-params";
import {
  MarketplacePage,
  type UseDataset,
} from "@/components/marketplace/marketplace-page";
import {
  type Command,
  CommandPalette,
} from "@/components/studio/command-palette";
import { ComponentDetail } from "@/components/studio/component-detail";
import {
  NotebookSidebarContext,
  type RailPanel,
} from "@/components/notebook/tool-rail";
import { StudioEditor } from "@/components/studio/studio-editor";
import { AidenPage } from "@/components/studio/aiden-page";
import { AidenPanel } from "@/components/studio/aiden-panel";
import { StudioRail } from "@/components/studio/studio-rail";
import { StudioRightRail } from "@/components/studio/studio-right-rail";
import { RIGHT_PANEL_TITLES } from "@/components/workflow/right-panel";
import { StudioSidebar } from "@/components/studio/studio-sidebar";
import { StudioStatusBar } from "@/components/studio/studio-status-bar";
import { StudioTabBar } from "@/components/studio/studio-tab-bar";
import {
  AccountMenu,
  type ExportFormat,
  type FileSignal,
  type ProjectSwitch,
  StudioTopBar,
} from "@/components/studio/studio-top-bar";
import {
  type EditorCommand,
  VIEWS,
  type View,
  WorkflowEditor,
} from "@/components/workflow/workflow-editor";
import { nodeDefinition } from "@/data/node-catalog";
import { PALETTE_NODES, defaultParams, qsId } from "@/data/qstudio-catalog";
import type { Account } from "@/hooks/use-account";
import { useBatteries } from "@/hooks/use-batteries";
import type { Workspace } from "@/hooks/use-workspace";
import type { PanelId, RightPanelId } from "@/types";
import { cn } from "@/lib/cn";
import { applyCosmetics } from "@/lib/cosmetics";
import { SHOW_DATASETS } from "@/lib/datasets/upload-queue";
import type { ThemeChoice } from "@/lib/theme";
import { TemplatesGallery } from "@/components/templates/templates-gallery";
import { TriageDialog } from "@/components/studio/triage-dialog";
import { useNotice } from "@/components/ui/notices";
import { AboutDialog } from "@/components/about/about-dialog";
import { SettingsPage } from "@/components/settings/settings-page";
import { BottomPanel, OutputView, ProblemsView } from "@/components/studio/bottom-panel";
import { ExtensionView, setShellAccess } from "@/components/extensions/extension-frame";
import {
  ExtensionsPage,
  type ExtensionsTab,
} from "@/components/extensions/extensions-page";
import { DOCS_URL } from "@/components/studio/top-menus";
import type { LayoutPart } from "@/components/studio/view-menu";
import { useVsxBridge } from "@/hooks/use-vsx-bridge";
import { UpdatePrompt } from "@/components/updates/update-prompt";
import {
  runCommand,
  setShellBridge,
  syncExtensions,
  useExtensionHost,
} from "@/lib/extension-host";
import {
  OPEN_PALETTE,
  openPalette,
  useCommandList,
  useCommands,
} from "@/lib/commands";
import { contribute } from "@/lib/contributions";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

const BOTTOM_PANEL_KEY = "qstudio.bottomPanel";
const AIDEN_KEY = "qstudio.aiden";
/** The editor keeps at least this (px) whatever panels are open beside it. */
const MIN_EDITOR_WIDTH = 440;
/** The right panel's and Aiden's width (px), as their classes draw them (22rem). */
const RIGHT_PANEL_WIDTH = 352;
/** The left panel's usual width (studio-sidebar.tsx DEFAULT_WIDTH), until it is measured. */
const LEFT_PANEL_WIDTH = 292;
/** The two rails, folded or not, plus the gaps between the areas. */
const RAILS_WIDTH = 96;

/** The width (px) the editor would have with these areas open, from the window and the real sidebar. */
function editorWidth(open: {
  sidebar: boolean;
  right: boolean;
  aiden: boolean;
}): number {
  const sidebar = open.sidebar
    ? (document
        .querySelector('[data-studio-area="sidebar"]')
        ?.getBoundingClientRect().width ?? LEFT_PANEL_WIDTH)
    : 0;
  return (
    window.innerWidth -
    RAILS_WIDTH -
    sidebar -
    (open.right ? RIGHT_PANEL_WIDTH : 0) -
    (open.aiden ? RIGHT_PANEL_WIDTH : 0)
  );
}

/** A phone-width window: the sidebar and the editor take turns. */
function narrowWindow(): boolean {
  return (
    typeof window !== "undefined" &&
    !!window.matchMedia?.("(max-width: 767px)").matches
  );
}

/** A tab showing one extension's details: `page:extension:` + its key. */
const EXTENSION_TAB = "page:extension:";
/** A tab showing one of the Extensions browsing views: `page:extensions:` + the view. */
const EXTENSIONS_VIEW_TAB = "page:extensions:";

export function StudioShell({
  workspace: ws,
  account,
  theme,
  onRenameProject,
  onCloseProject,
  projects,
}: {
  workspace: Workspace;
  account: Account;
  theme: { choice: ThemeChoice; choose: (c: ThemeChoice) => void };
  onRenameProject: (name: string) => void;
  onCloseProject: () => void;
  /** The account's projects, for the switcher. */
  projects?: ProjectSwitch;
}) {
  const notice = useNotice();
  const { conflictNote, clearConflictNote } = ws;
  useEffect(() => {
    if (!conflictNote) return;
    notice({ message: conflictNote, timeout: 12000 });
    clearConflictNote();
  }, [conflictNote, clearConflictNote, notice]);
  const [templatesOpen, setTemplatesOpen] = useState(false);
  const { deleteWorkflow, restoreWorkflow, workflowById } = ws;
  /** Soft delete with Undo (the workflow is in the Trash for 30 days). */
  const deleteWithUndo = useCallback(
    (id: string) => {
      const name = workflowById(id)?.name ?? "Workflow";
      deleteWorkflow(id)
        .then(() =>
          notice({
            message: `Moved “${name}” to the Trash.`,
            action: { label: "Undo", run: () => restoreWorkflow(id) },
          }),
        )
        .catch((e: Error) =>
          notice({
            tone: "error",
            message: `Could not delete “${name}”: ${e.message}`,
          }),
        );
    },
    [deleteWorkflow, restoreWorkflow, workflowById, notice],
  );
  // On a narrow window (a phone) the sidebar and the editor do not fit side by side: the sidebar starts
  // hidden, a rail button shows it, and opening a workflow from it hides it again.
  const [sidebarVisible, setSidebarVisible] = useState(() => !narrowWindow());
  // The rails fold to a thin edge (View > Appearance, or the chevron at their foot).
  const [leftRailVisible, setLeftRailVisible] = useState(true);
  const [rightRailVisible, setRightRailVisible] = useState(true);
  // The right panel (the far-right rail's views) and the element the workflow editor renders it into.
  const [rightPanel, setRightPanel] = useState<RightPanelId | null>(null);
  // Mod+Alt+B reopens the panel that was open last.
  const lastRightPanel = useRef<RightPanelId>("inspector");
  useEffect(() => {
    if (rightPanel) lastRightPanel.current = rightPanel;
  }, [rightPanel]);
  // Aiden's panel at the far right (the top bar's Aiden button), remembered per window.
  const [aidenOpen, setAidenOpen] = useState(() => {
    try {
      return localStorage.getItem(AIDEN_KEY) === "1";
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(AIDEN_KEY, aidenOpen ? "1" : "0");
    } catch {
      // remembered for this session only
    }
  }, [aidenOpen]);
  // The editor keeps MIN_EDITOR_WIDTH whatever is open beside it. Opening a panel that does not
  // fit closes the other right-hand panel, then hides the left panel; a window that shrinks with
  // panels open gives Aiden up first, then the right panel, then the left panel. Nothing is ever
  // drawn over anything else, and nothing is cut off.
  const openRightPanel = useCallback(
    (id: RightPanelId | null) => {
      setRightPanel(id);
      if (!id) return;
      let aiden = aidenOpen;
      if (
        aiden &&
        editorWidth({ sidebar: sidebarVisible, right: true, aiden }) <
          MIN_EDITOR_WIDTH
      ) {
        aiden = false;
        setAidenOpen(false);
      }
      if (
        sidebarVisible &&
        editorWidth({ sidebar: true, right: true, aiden }) < MIN_EDITOR_WIDTH
      )
        setSidebarVisible(false);
    },
    [aidenOpen, sidebarVisible],
  );
  const toggleAiden = useCallback(() => {
    if (aidenOpen) {
      setAidenOpen(false);
      return;
    }
    setAidenOpen(true);
    let right = !!rightPanel;
    if (
      right &&
      editorWidth({ sidebar: sidebarVisible, right, aiden: true }) <
        MIN_EDITOR_WIDTH
    ) {
      right = false;
      setRightPanel(null);
    }
    if (
      sidebarVisible &&
      editorWidth({ sidebar: true, right, aiden: true }) < MIN_EDITOR_WIDTH
    )
      setSidebarVisible(false);
  }, [aidenOpen, rightPanel, sidebarVisible]);
  const fitLayout = useCallback(() => {
    let aiden = aidenOpen;
    let right = !!rightPanel;
    const sidebar = sidebarVisible;
    if (editorWidth({ sidebar, right, aiden }) >= MIN_EDITOR_WIDTH) return;
    if (aiden) {
      aiden = false;
      setAidenOpen(false);
      if (editorWidth({ sidebar, right, aiden }) >= MIN_EDITOR_WIDTH) return;
    }
    if (right) {
      right = false;
      setRightPanel(null);
      if (editorWidth({ sidebar, right, aiden }) >= MIN_EDITOR_WIDTH) return;
    }
    if (sidebar) setSidebarVisible(false);
  }, [aidenOpen, rightPanel, sidebarVisible]);
  const [contentEl, setContentEl] = useState<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!contentEl || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width < MIN_EDITOR_WIDTH) fitLayout();
    });
    ro.observe(contentEl);
    return () => ro.disconnect();
  }, [contentEl, fitLayout]);
  const toggleRightPanel = useCallback(
    () => openRightPanel(rightPanel ? null : lastRightPanel.current),
    [openRightPanel, rightPanel],
  );
  const toggleLayout = useCallback(
    (part: LayoutPart) => {
      if (part === "leftRail") setLeftRailVisible((v) => !v);
      else if (part === "leftPanel") setSidebarVisible((v) => !v);
      else if (part === "rightPanel") toggleRightPanel();
      else if (part === "aiden") toggleAiden();
      else setRightRailVisible((v) => !v);
    },
    [toggleRightPanel, toggleAiden],
  );
  const [rightHost, setRightHost] = useState<HTMLDivElement | null>(null);
  // The bottom panel (Output; extensions add tabs): hidden until asked for, remembered per window.
  const [bottomPanel, setBottomPanel] = useState(() => {
    try {
      return localStorage.getItem(BOTTOM_PANEL_KEY) === "1";
    } catch {
      return false;
    }
  });
  const toggleBottomPanel = useCallback(
    () =>
      setBottomPanel((open) => {
        try {
          localStorage.setItem(BOTTOM_PANEL_KEY, open ? "0" : "1");
        } catch {
          // remembered for this session only
        }
        return !open;
      }),
    [],
  );
  const [aboutOpen, setAboutOpen] = useState(false);
  useEffect(() => {
    const output = contribute("panel", {
      id: "core.output",
      owner: "core",
      label: "Output",
      order: 100,
      render: () => <OutputView />,
    });
    const problems = contribute("panel", {
      id: "core.problems",
      owner: "core",
      label: "Problems",
      order: 90,
      render: () => <ProblemsView />,
    });
    return () => {
      if (output.ok) output.dispose();
      if (problems.ok) problems.dispose();
    };
  }, []);
  const {
    renameWorkflow,
    duplicateWorkflow,
    patchWorkflow,
    exportWorkflow,
    trash,
    purgeWorkflow,
    openWorkflow,
    createWorkflow,
  } = ws;
  const workflowList = useMemo(
    () => ({
      projectId: ws.project.id,
      unsaved: ws.unsaved,
      status: ws.listStatus,
      onRetry: ws.retryList,
      actions: {
        open: openWorkflow,
        create: createWorkflow,
        browseTemplates: () => setTemplatesOpen(true),
        rename: renameWorkflow,
        duplicate: (id: string) => void duplicateWorkflow(id),
        remove: deleteWithUndo,
        patch: patchWorkflow,
        exportAs: (id: string, format: ExportFormat) =>
          void exportWorkflow(id, format)
            .then((files) =>
              notice({ message: `Downloaded ${files.join(", ")}.` }),
            )
            .catch((e: Error) =>
              notice({ tone: "error", message: `Export failed: ${e.message}` }),
            ),
        trash,
        restore: restoreWorkflow,
        purge: purgeWorkflow,
      },
    }),
    [
      ws.project.id,
      ws.unsaved,
      ws.listStatus,
      ws.retryList,
      openWorkflow,
      createWorkflow,
      renameWorkflow,
      duplicateWorkflow,
      deleteWithUndo,
      patchWorkflow,
      exportWorkflow,
      trash,
      restoreWorkflow,
      purgeWorkflow,
      notice,
    ],
  );
  // The chrome draws itself in once, on entry from the welcome screens.
  const [entered, setEntered] = useState(false);
  useEffect(() => {
    const frame = requestAnimationFrame(() => setEntered(true));
    return () => cancelAnimationFrame(frame);
  }, []);

  // Ctrl/⌘-K: the command palette, and the signals it sends.
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteOnly, setPaletteOnly] = useState<string | null>(null);
  const [fileSignal, setFileSignal] = useState<FileSignal | null>(null);
  const [editorCommand, setEditorCommand] = useState<EditorCommand | null>(
    null,
  );
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const k = e.key.toLowerCase();
      if (
        (e.ctrlKey || e.metaKey) &&
        ((k === "k" && !e.shiftKey) || (k === "p" && e.shiftKey))
      ) {
        e.preventDefault();
        setPaletteOnly(null);
        setPaletteOpen((v) => !v);
      } else if ((e.ctrlKey || e.metaKey) && k === "p" && !e.shiftKey) {
        // Quick open: the palette, workflows only.
        e.preventDefault();
        setPaletteOnly("Workflow");
        setPaletteOpen(true);
      }
    };
    // The notebook's Commands button (and anything else) opens it by event.
    const onOpen = () => {
      setPaletteOnly(null);
      setPaletteOpen(true);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener(OPEN_PALETTE, onOpen);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener(OPEN_PALETTE, onOpen);
    };
  }, []);

  const me = account.me;
  const batteries = useBatteries(me?.batteries ? `${me.org_id}` : null);
  // A plan change (admin, or a boost) changes the allowed cosmetics in /me.
  const planKey =
    batteries.status?.enabled === true ? batteries.status.plan.key : null;
  const refreshAccount = account.refresh;
  useEffect(() => {
    if (planKey) refreshAccount();
  }, [planKey, refreshAccount]);
  const profile = me?.profile;
  useEffect(() => {
    applyCosmetics(profile ?? null);
  }, [profile]);
  // Synced workflows: a link from `qstudio sync` (?workflow=…) opens one on entry.
  const [syncMessage, setSyncMessage] = useState<string | null>(null);
  const { openSynced } = ws;
  useEffect(() => {
    const url = new URL(window.location.href);
    const id = url.searchParams.get("workflow");
    if (!id) return;
    url.searchParams.delete("workflow");
    window.history.replaceState(null, "", url.toString());
    openSynced(id).then((err) => err && setSyncMessage(err));
  }, [openSynced]);
  // A Run page link or a reload of /runs/<id>: open the run's workflow; its editor re-attaches to the run.
  // Once per link, after this project's workflow list is known (the list changing must not look it up again).
  const runLinkHandled = useRef<string | null>(null);
  const listKnown = ws.listStatus.state !== "loading";
  const { workflows: projectWorkflows, project: wsProject } = ws;
  useEffect(() => {
    const id = currentRunId();
    if (!id || !listKnown || runLinkHandled.current === id) return;
    runLinkHandled.current = id;
    api
      .run(id)
      .then((rec) => {
        const target = runLinkTarget(rec, {
          projectId: wsProject.id,
          workflowIds: projectWorkflows.map((w) => w.id),
        });
        if (target.kind === "project") openWorkflow(target.id);
        else if (target.kind === "synced")
          return openSynced(target.id).then(
            (err) => err && setSyncMessage(err),
          );
        else if (target.kind === "deleted")
          setSyncMessage("That run's workflow was deleted from this project.");
        else if (target.kind === "other-project")
          setSyncMessage(
            "That run belongs to another project: open it from the project list.",
          );
        else setSyncMessage("That run belongs to no saved workflow here.");
      })
      .catch((e: Error) =>
        setSyncMessage(`The run could not be opened: ${e.message}`),
      );
  }, [listKnown, projectWorkflows, wsProject.id, openWorkflow, openSynced]);
  const syncNotice = ws.syncNote ?? syncMessage;
  const openBatteries = () => ws.openPage("batteries", "Batteries");
  const openPlans = () => ws.openPage("plans", "Plans and perks");
  const openDataset = (id: string, name: string) =>
    ws.openPage(`dataset:${id}`, name);
  /** This project's workflows whose graph names the dataset. */
  const datasetUsage = (id: string) =>
    ws.workflows
      .filter((w) =>
        JSON.stringify(ws.workflowGraph(w.id) ?? {}).includes(`"${id}"`),
      )
      .map((w) => ({ id: w.id, name: w.name }));
  // The Run view's "Compare plans" link (it sits deep inside the editor).
  useEffect(() => {
    const open = () => ws.openPage("plans", "Plans and perks");
    window.addEventListener("qstudio:open-plans", open);
    return () => window.removeEventListener("qstudio:open-plans", open);
  }, [ws.openPage]);
  // The Dataset node's inspector links to its dataset's page.
  useEffect(() => {
    const open = (e: Event) => {
      const d = (e as CustomEvent<{ id: string; name: string }>).detail;
      ws.openPage(`dataset:${d.id}`, d.name);
    };
    window.addEventListener(OPEN_DATASET, open);
    return () => window.removeEventListener(OPEN_DATASET, open);
  }, [ws.openPage]);
  // Files dropped on the canvas upload with their progress in the Datasets panel.
  useEffect(() => {
    const show = () => ws.selectPanel("datasets");
    window.addEventListener(SHOW_DATASETS, show);
    return () => window.removeEventListener(SHOW_DATASETS, show);
  }, [ws.selectPanel]);

  const { activeTab } = ws;
  const activeWorkflow =
    activeTab?.kind === "workflow" ? ws.workflowById(activeTab.id) : undefined;
  const component =
    activeTab?.kind === "component" ? nodeDefinition(activeTab.id) : undefined;
  // Ctrl/⌘-Z, Ctrl/⌘-Shift-Z and Ctrl-Y: graph undo/redo for the open
  // workflow, shared by Flow and Code. A text field or code editor keeps its
  // own undo while it has focus.
  const activeWorkflowId = activeWorkflow?.id;

  // When the active workflow is in Code mode (Build view), the left sidebar
  // switches to the Notebook's named tools and panels (while the leftmost StudioRail stays as-is).
  const [editorViewState, setEditorViewState] = useState<{
    workflowId: string | undefined;
    view: View;
  }>({ workflowId: activeWorkflowId, view: "Build" });
  const editorView: View =
    editorViewState.workflowId === activeWorkflowId
      ? editorViewState.view
      : "Build";
  const handleEditorViewChange = useCallback(
    (view: View) =>
      setEditorViewState((prev) =>
        prev.workflowId === activeWorkflowId && prev.view === view
          ? prev
          : { workflowId: activeWorkflowId, view },
      ),
    [activeWorkflowId],
  );
  const codeViewActive =
    !!activeWorkflow &&
    (activeWorkflow.notebook?.view ?? "flow") === "code" &&
    editorView === "Build";
  const [codeSidebarChoice, setCodeSidebarChoice] = useState<{
    workflowId: string | undefined;
    show: boolean;
  }>({ workflowId: activeWorkflowId, show: true });
  const showCodeSidebar =
    codeSidebarChoice.workflowId === activeWorkflowId
      ? codeSidebarChoice.show
      : true;
  useEffect(() => {
    if (codeViewActive) {
      setCodeSidebarChoice((prev) =>
        prev.workflowId === activeWorkflowId && prev.show
          ? prev
          : { workflowId: activeWorkflowId, show: true },
      );
    }
  }, [codeViewActive, activeWorkflowId]);
  const codeSidebarActive = codeViewActive && showCodeSidebar;
  const [codePanelOpen, setCodePanelOpen] = useState<RailPanel | null>(null);
  const [codePanelHost, setCodePanelHost] = useState<HTMLDivElement | null>(
    null,
  );
  const notebookSidebar = useMemo(
    () => ({
      active: codeSidebarActive,
      sidebarHost: codePanelHost,
      onPanelChange: setCodePanelOpen,
    }),
    [codeSidebarActive, codePanelHost],
  );

  // Extensions: tell the host how to reach the shell, then keep the interface in step with the server.
  const host = useExtensionHost();
  // The workflow extensions work on: the open one, or (while an extension's own page is in front) the last
  // workflow you were in.
  const extensionWorkflowId = useRef<string | undefined>(undefined);
  if (activeWorkflowId) extensionWorkflowId.current = activeWorkflowId;
  const shellRef = useRef({ ws, activeWorkflowId: activeWorkflowId ?? extensionWorkflowId.current });
  shellRef.current = { ws, activeWorkflowId: activeWorkflowId ?? extensionWorkflowId.current };
  useEffect(() => {
    const activeGraph = () => {
      const { ws: w, activeWorkflowId: id } = shellRef.current;
      if (!id) return null;
      const wf = w.workflowById(id);
      if (!wf) return null;
      try {
        return { id, name: wf.name, graph: JSON.parse(w.workflowFileText(id)).graph };
      } catch {
        return null;
      }
    };
    setShellBridge({
      project: () => shellRef.current.ws.project.id,
      activeWorkflow: activeGraph,
      openView: (viewId, title) => shellRef.current.ws.openPage(`ext:${viewId}`, title),
    });
    setShellAccess({ activeWorkflow: activeGraph });
    void syncExtensions();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void syncExtensions();
    }, 2500);
    return () => {
      window.clearInterval(timer);
      setShellBridge(null);
      setShellAccess(null);
    };
  }, []);
  const extensionCommands = useMemo(() => {
    const keys = new Map(host.items.filter((c) => c.kind === "keybindings").map((c) => [c.command, c.key]));
    return host.items
      .filter((c) => c.kind === "commands" && c.id)
      .map((c) => ({
        id: `ext:${c.id}`,
        group: c.category ?? host.names[c.extension] ?? c.extension,
        label: c.title ?? c.id ?? "",
        keybinding: keys.get(c.id),
        keywords: `${c.extension} extension`,
        run: () => void runCommand(c),
      }));
  }, [host.items, host.names]);
  useCommands("extensions", extensionCommands);
  useVsxBridge();

  // The Marketplace: a page; "Use in workflow" adds a pinned Dataset node to the
  // workflow you were last in (it opens first, so its document is loaded).
  const [marketContext, setMarketContext] = useState<{
    qubits: number | null;
    task: string | null;
  } | null>(null);
  const openMarketplace = useCallback(
    (context: { qubits: number | null; task: string | null } | null = null) => {
      setMarketContext(context);
      ws.openPage("marketplace", "Marketplace");
    },
    [ws.openPage],
  );
  useEffect(() => {
    const open = (e: Event) =>
      openMarketplace(
        (e as CustomEvent<{ qubits: number | null; task: string | null }>)
          .detail,
      );
    window.addEventListener(OPEN_MARKETPLACE, open);
    return () => window.removeEventListener(OPEN_MARKETPLACE, open);
  }, [openMarketplace]);
  const lastWorkflowId = useRef<string | null>(null);
  useEffect(() => {
    if (activeWorkflowId) lastWorkflowId.current = activeWorkflowId;
  }, [activeWorkflowId]);
  const [placing, setPlacing] = useState<
    (Parameters<UseDataset>[0] & { workflowId: string }) | null
  >(null);
  const useMarketDataset = useCallback<UseDataset>(
    (d) => {
      const last = lastWorkflowId.current;
      const target = last && ws.workflowById(last) ? last : ws.workflows[0]?.id;
      if (!target) {
        notice({
          message: `"${d.name}" is in your datasets. Create a workflow to use it in.`,
        });
        return;
      }
      setPlacing({ ...d, workflowId: target });
      ws.openWorkflow(target);
    },
    [ws.workflowById, ws.workflows, ws.openWorkflow, notice],
  );
  const { isLoaded, flowFor, setFlow } = ws;
  useEffect(() => {
    if (!placing || !isLoaded(placing.workflowId)) return;
    const def = nodeDefinition(qsId("dataset"));
    if (!def) return;
    const flow = flowFor(placing.workflowId);
    const xs = flow.nodes.map((n) => n.position.x);
    const ys = flow.nodes.map((n) => n.position.y);
    setFlow(placing.workflowId, {
      nodes: [
        ...flow.nodes,
        {
          id: `dataset-${Date.now().toString(36)}`,
          type: "crystal",
          position: {
            x: xs.length ? Math.min(...xs) - 300 : 0,
            y: ys.length ? Math.min(...ys) : 0,
          },
          data: {
            definition: def.id,
            params: {
              ...defaultParams(def),
              dataset_id: placing.datasetId,
              version: placing.version,
            },
          },
        },
      ],
      edges: flow.edges,
    });
    notice({
      message: `Added a Dataset node for "${placing.name}" v${placing.version}, pinned to that version. Wire its data output into your workflow.`,
    });
    setPlacing(null);
  }, [placing, isLoaded, flowFor, setFlow, notice]);

  const { undoFlow, redoFlow } = ws;
  useEffect(() => {
    if (!activeWorkflowId) return;
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      const key = e.key.toLowerCase();
      const isUndo = key === "z" && !e.shiftKey;
      const isRedo = (key === "z" && e.shiftKey) || (key === "y" && e.ctrlKey);
      if (!isUndo && !isRedo) return;
      if (ownsUndo(e.target)) return;
      e.preventDefault();
      if (isUndo) undoFlow(activeWorkflowId);
      else redoFlow(activeWorkflowId);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [activeWorkflowId, undoFlow, redoFlow]);
  const fileWorkflow =
    activeTab?.kind === "file"
      ? ws.workflowById(activeTab.id.replace(/^file:/, ""))
      : undefined;

  const { selectPanel } = ws;
  const showPanel = useCallback(
    (id: PanelId) => {
      selectPanel(id);
      setCodeSidebarChoice({ workflowId: activeWorkflowId, show: false });
      setSidebarVisible(true);
    },
    [selectPanel, activeWorkflowId],
  );
  const showPalette = useCallback((only: string | null) => {
    setPaletteOnly(only);
    setPaletteOpen(true);
  }, []);
  const showView = useCallback(
    (view: View) =>
      setEditorCommand((c) => ({ type: "view", view, n: (c?.n ?? 0) + 1 })),
    [],
  );
  const runWorkflow = useCallback(
    () => setEditorCommand((c) => ({ type: "run", n: (c?.n ?? 0) + 1 })),
    [],
  );

  const commands = useMemo((): Command[] => {
    const file = (action: FileSignal["action"], format?: ExportFormat) => () =>
      setFileSignal((s) => ({ action, format, n: (s?.n ?? 0) + 1 }));
    const editor =
      (
        cmd:
          | { type: "view"; view: View }
          | { type: "add"; definition: string }
          | { type: "run" },
      ) =>
      () =>
        setEditorCommand(
          (c) => ({ ...cmd, n: (c?.n ?? 0) + 1 }) as EditorCommand,
        );
    const id = activeWorkflow?.id;
    const none = !id;
    return [
      {
        id: "new",
        group: "File",
        label: "New workflow",
        run: ws.createWorkflow,
      },
      { id: "open", group: "File", label: "Open file…", run: file("open") },
      {
        id: "save",
        group: "File",
        label: "Save to file",
        disabled: none,
        run: () => id && ws.saveWorkflowFile(id),
      },
      {
        id: "dup",
        group: "File",
        label: "Duplicate workflow",
        disabled: none,
        run: () => id && ws.duplicateWorkflow(id),
      },
      {
        id: "settings",
        group: "Go to",
        label: "Settings",
        keybinding: "Mod+,",
        keywords: "preferences options network updates extensions",
        run: () => ws.openPage("settings", "Settings"),
      },
      {
        id: "bottom-panel",
        group: "View",
        label: "Toggle the bottom panel",
        keybinding: "Mod+J",
        keywords: "output problems",
        run: toggleBottomPanel,
      },
      {
        id: "extensions",
        group: "Go to",
        label: "Extensions",
        keywords: "plugins install add-ons",
        run: () => showPanel("extensions"),
      },
      ...(
        [
          ["explorer", "Project panel", "workflows synced files"],
          ["components", "Components panel", "nodes palette blocks"],
          ["files", "Files panel", "json"],
          ["datasets", "Datasets panel", "data"],
        ] as const
      ).map(([id, label, keywords]) => ({
        id: `panel-${id}`,
        group: "Go to",
        label,
        keywords,
        run: () => showPanel(id),
      })),
      {
        id: "marketplace",
        group: "Go to",
        label: "Marketplace",
        keywords: "datasets listings",
        run: () => openMarketplace(),
      },
      {
        id: "artifacts-page",
        group: "Go to",
        label: "Artifacts",
        keywords: "results files outputs",
        run: () => ws.openPage("artifacts", "Artifacts"),
      },
      ...(
        [
          ["inspector", "Inspector", "node settings parameters"],
          ["artifacts", "Artifacts of this workflow", "outputs"],
          ["runs", "Runs", "history re-run"],
          ["checks", "Checks report", "stages problems"],
        ] as const
      ).map(([id, label, keywords]) => ({
        id: `right-${id}`,
        group: "Go to",
        label,
        keywords,
        disabled: none,
        run: () => openRightPanel(id),
      })),
      ...(projects?.list ?? [])
        .filter((p) => p.id !== ws.project.id)
        .map((p) => ({
          id: `project-${p.id}`,
          group: "Project",
          label: p.name,
          keywords: "switch open project",
          run: () => projects?.open(p.id),
        })),
      ...(["system", "light", "dark"] as const).map((c) => ({
        id: `theme-${c}`,
        group: "Theme",
        label: { system: "System", light: "Light", dark: "Dark" }[c],
        keywords: "theme colour appearance",
        hint: theme.choice === c ? "current" : undefined,
        run: () => theme.choose(c),
      })),
      {
        id: "layout-left-panel",
        group: "View",
        label: "Toggle the left panel",
        keybinding: "Mod+B",
        keywords: "sidebar hide show",
        run: () => setSidebarVisible((v) => !v),
      },
      {
        id: "layout-right-panel",
        group: "View",
        label: "Toggle the right panel",
        keybinding: "Mod+Alt+B",
        keywords: "inspector hide show",
        disabled: none,
        run: toggleRightPanel,
      },
      {
        id: "layout-aiden",
        group: "View",
        label: "Toggle Aiden",
        keywords: "assistant panel hide show",
        run: toggleAiden,
      },
      {
        id: "layout-left-rail",
        group: "View",
        label: "Toggle the left rail",
        keywords: "hide show",
        run: () => setLeftRailVisible((v) => !v),
      },
      {
        id: "layout-right-rail",
        group: "View",
        label: "Toggle the right rail",
        keywords: "hide show",
        run: () => setRightRailVisible((v) => !v),
      },
      {
        id: "run-workflow",
        group: "Run",
        label: "Run workflow",
        keywords: "start execute",
        disabled: none,
        run: editor({ type: "run" }),
      },
      {
        id: "docs",
        group: "Help",
        label: "Documentation",
        keywords: "docs guide manual help",
        run: () => window.open(DOCS_URL, "_blank", "noopener"),
      },
      {
        id: "about",
        group: "Help",
        label: "About Qaulium Studio",
        keywords: "version licence",
        run: () => setAboutOpen(true),
      },
      {
        id: "rename",
        group: "File",
        label: "Rename workflow…",
        disabled: none,
        run: file("rename"),
      },
      {
        id: "share",
        group: "File",
        label: "Share link…",
        disabled: none,
        run: file("share"),
      },
      ...(["qiskit", "pennylane", "qasm3", "notebook"] as const).map((f) => ({
        id: `export-${f}`,
        group: "Export",
        label: {
          qiskit: "Qiskit script",
          pennylane: "PennyLane script",
          qasm3: "OpenQASM 3",
          notebook: "Jupyter notebook",
        }[f],
        disabled: none,
        run: file("export", f),
      })),
      ...VIEWS.map((view) => ({
        id: `view-${view}`,
        group: "View",
        label:
          view === "Run"
            ? "Run settings and log"
            : view === "Build"
              ? "Canvas / notebook"
              : view,
        disabled: none,
        run: editor({ type: "view", view }),
      })),
      ...PALETTE_NODES.map((def) => ({
        id: `add-${def.id}`,
        group: "Add node",
        label: def.label,
        keywords: `${def.description} ${def.nodeType}`,
        hint: def.nodeType.replace("_", " "),
        disabled: none,
        run: editor({ type: "add", definition: def.id }),
      })),
      ...ws.workflows.map((w) => ({
        id: `wf-${w.id}`,
        group: "Workflow",
        label: w.name,
        keywords: w.description,
        run: () => ws.openWorkflow(w.id),
      })),
      {
        id: "templates",
        group: "File",
        label: "Browse templates",
        run: () => setTemplatesOpen(true),
      },
    ];
  }, [
    ws,
    activeWorkflow,
    toggleBottomPanel,
    showPanel,
    toggleRightPanel,
    openRightPanel,
    toggleAiden,
    openMarketplace,
    projects,
    theme,
  ]);
  useCommands("shell", commands);
  const registered = useCommandList();


  return (
    <div className="h-full w-full bg-background">
      <TriageDialog
        owner={me?.user.id ?? null}
        projectId={ws.project.id}
        onKeep={(doc, name, template) => ws.addFromDoc(doc, name, template)}
      />
      <TemplatesGallery
        open={templatesOpen}
        onOpenChange={setTemplatesOpen}
        onUse={(id) => ws.addFromTemplate(id)}
      />
      <div
        className={cn(
          "flex h-full w-full flex-col overflow-hidden bg-background",
          "transition-opacity duration-300 ease-shell",
          entered ? "opacity-100" : "opacity-0",
        )}
      >
        <StudioTopBar
          projectName={ws.project.name}
          onRenameProject={onRenameProject}
          onCloseProject={onCloseProject}
          projects={projects}
          projectId={ws.project.id}
          batteries={batteries}
          onOpenBatteries={openBatteries}
          fileSignal={fileSignal}
          view={{
            onOpenPalette: openPalette,
            onOpenSettings: () => ws.openPage("settings", "Settings"),
            onToggleBottomPanel: toggleBottomPanel,
            bottomPanelOpen: bottomPanel,
            onOpenAbout: () => setAboutOpen(true),
            layout: {
              leftRail: leftRailVisible,
              leftPanel: sidebarVisible,
              rightPanel: !!rightPanel,
              aiden: aidenOpen,
              rightRail: rightRailVisible,
              rightPanelEnabled: !!activeWorkflow,
              toggle: toggleLayout,
            },
          }}
          aiden={{ open: aidenOpen, toggle: toggleAiden }}
          edit={{
            enabled: !!activeWorkflowId,
            onUndo: () => activeWorkflowId && ws.undoFlow(activeWorkflowId),
            onRedo: () => activeWorkflowId && ws.redoFlow(activeWorkflowId),
            onAddNode: () => showPalette("Add node"),
            onRename: () =>
              setFileSignal((s) => ({ action: "rename", n: (s?.n ?? 0) + 1 })),
            onDuplicate: () =>
              activeWorkflowId && void ws.duplicateWorkflow(activeWorkflowId),
          }}
          go={{
            onQuickOpen: () => showPalette("Workflow"),
            onPanel: showPanel,
            onMarketplace: () => openMarketplace(),
            onArtifacts: () => ws.openPage("artifacts", "Artifacts"),
            onSettings: () => ws.openPage("settings", "Settings"),
            workflowOpen: !!activeWorkflow,
            onView: showView,
          }}
          run={{
            workflowOpen: !!activeWorkflow,
            onRun: runWorkflow,
            onView: showView,
            onRightPanel: openRightPanel,
          }}
          help={{
            onPalette: () => showPalette(null),
            onAbout: () => setAboutOpen(true),
          }}
          onSearch={() => showPalette(null)}
          file={{
            activeWorkflow: activeWorkflow
              ? { id: activeWorkflow.id, name: activeWorkflow.name }
              : null,
            savedAt: ws.savedAt,
            saveFailed: ws.saveFailed,
            onNew: ws.createWorkflow,
            onOpenFile: ws.openWorkflowFile,
            onSaveFile: ws.saveWorkflowFile,
            onDuplicate: ws.duplicateWorkflow,
            onRename: ws.renameWorkflow,
            onDelete: deleteWithUndo,
            onBrowseTemplates: () => setTemplatesOpen(true),
            onShare: ws.shareWorkflow,
            onExport: ws.exportWorkflow,
          }}
        />

        <NotebookSidebarContext.Provider value={notebookSidebar}>
        <div className="flex min-h-0 flex-1 gap-1.5 px-1 pb-1">
          <StudioRail
            activePanelId={ws.activePanelId}
            onSelectPanel={showPanel}
            collapsed={!leftRailVisible}
            onToggleCollapsed={() => setLeftRailVisible((v) => !v)}
            accountMenu={
              <AccountMenu
                placement="rail"
                account={account}
                onOpenBatteries={openBatteries}
                onOpenPlans={openPlans}
                theme={theme}
              />
            }
            onOpenArtifacts={() => ws.openPage("artifacts", "Artifacts")}
            onOpenMarketplace={() => openMarketplace()}
            onOpenAiden={toggleAiden}
            aidenOpen={aidenOpen}
            onOpenSettings={() => ws.openPage("settings", "Settings")}
          />

          {sidebarVisible ? (
            <StudioSidebar
              codeMode={codeSidebarActive}
              codeWide={codePanelOpen === "data"}
              codePanelHostRef={setCodePanelHost}
              onShowCodeTools={
                codeViewActive && !showCodeSidebar
                  ? () =>
                      setCodeSidebarChoice({
                        workflowId: activeWorkflowId,
                        show: true,
                      })
                  : undefined
              }
              panelId={ws.activePanelId}
              projectName={ws.project.name}
              crystalOpen={activeTab?.kind === "workflow"}
              activeObjectId={ws.activeTabId}
              workflows={ws.workflows}
              runs={ws.runs}
              onNewWorkflow={ws.createWorkflow}
              onOpenWorkflow={(id) => {
                ws.openWorkflow(id);
                if (narrowWindow()) setSidebarVisible(false);
              }}
              onOpenRun={(id) => {
                // A recent run opens its workflow on History (clicking it on the open workflow did nothing).
                ws.openWorkflow(id);
                setEditorCommand((c) => ({
                  type: "view",
                  view: "History",
                  n: (c?.n ?? 0) + 1,
                }));
                if (narrowWindow()) setSidebarVisible(false);
              }}
              onOpenComponent={ws.openComponent}
              onOpenSynced={(id) => {
                ws.openSynced(id).then((err) => err && setSyncMessage(err));
              }}
              tree={ws.tree}
              expanded={ws.expanded}
              selectedId={ws.activeTabId}
              onToggle={ws.toggleFolder}
              onOpenFile={ws.openFile}
              onCollapseAll={ws.collapseAll}
              onOpenDataset={openDataset}
              extensions={{
                projectId: ws.project.id,
                selectedKey: activeTab?.id.startsWith(EXTENSION_TAB)
                  ? activeTab.id.slice(EXTENSION_TAB.length)
                  : null,
                onOpen: (key, label) => ws.openPage(`extension:${key}`, label),
                onBrowse: (tab, label) => ws.openPage(`extensions:${tab}`, label),
              }}
              workflowList={workflowList}
            />
          ) : null}

          <div
            ref={setContentEl}
            data-studio-area="content"
            className="relative flex min-w-0 flex-1 flex-col overflow-hidden rounded-lg bg-background"
          >
            {host.safeMode || host.unsigned.length ? (
              <div className="flex shrink-0 items-center gap-3 border-b border-divider bg-panel px-3 py-1 text-[12px] text-foreground">
                <output>
                  {host.safeMode
                    ? "Safe Mode: every extension is off for this session."
                    : `Developer mode: running unsigned ${host.unsigned.length === 1 ? "extension" : "extensions"} ${host.unsigned.join(", ")}.`}
                </output>
                <button
                  type="button"
                  onClick={() => {
                    ws.selectPanel("extensions");
                    setSidebarVisible(true);
                  }}
                  className="ml-auto text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  Extensions
                </button>
              </div>
            ) : null}
            <StudioTabBar
              tabs={ws.tabs}
              activeTabId={ws.activeTabId}
              onSelect={ws.selectTab}
              onClose={ws.closeTab}
              onNew={ws.createWorkflow}
            />

            <div className="relative min-h-0 flex-1 overflow-hidden">
              {activeWorkflow && !ws.isLoaded(activeWorkflow.id) ? (
                <output className="flex h-full items-center justify-center">
                  <p className="text-[13px] text-muted-foreground motion-safe:animate-pulse">
                    {ws.loadErrors[activeWorkflow.id]
                      ? `Could not open ${activeWorkflow.name}: ${ws.loadErrors[activeWorkflow.id]}`
                      : `Opening ${activeWorkflow.name}…`}
                  </p>
                </output>
              ) : activeWorkflow ? (
                <WorkflowEditor
                  // Remount per workflow so the canvas re-runs fitView.
                  key={activeWorkflow.id}
                  workflow={activeWorkflow}
                  state={ws.flowFor(activeWorkflow.id)}
                  onChange={ws.setFlow}
                  onRunRecorded={ws.recordRun}
                  projectId={ws.project.id}
                  command={editorCommand}
                  onCompileChange={ws.setWorkflowCompile}
                  historyVersion={ws.historyVersion[activeWorkflow.id] ?? 0}
                  onViewChange={ws.setWorkflowView}
                  onEditorViewChange={handleEditorViewChange}
                  onTextChange={ws.setNotebookText}
                  saveState={
                    ws.savingId === activeWorkflow.id
                      ? "saving"
                      : ws.saveFailed
                        ? "failed"
                        : ws.conflicted.has(activeWorkflow.id)
                          ? "conflict"
                          : ws.unsaved.has(activeWorkflow.id)
                            ? "unsaved"
                            : "saved"
                  }
                  files={{
                    workflows: ws.workflows.map((w) => ({
                      id: w.id,
                      name: w.name,
                      updatedAt: w.updatedAt,
                    })),
                    onOpenWorkflow: ws.openWorkflow,
                    onOpenDataset: openDataset,
                  }}
                  rightPanel={rightPanel}
                  onRightPanel={openRightPanel}
                  rightHost={rightHost}
                  onOpenAllArtifacts={() => ws.openPage("artifacts", "Artifacts")}
                  onDuplicate={(id) =>
                    void Promise.resolve(ws.duplicateWorkflow(id)).catch(
                      (e: Error) =>
                        notice({
                          tone: "error",
                          message: `Could not duplicate: ${e.message}`,
                        }),
                    )
                  }
                  onExport={(id, format) =>
                    void ws
                      .exportWorkflow(id, format)
                      .then((files) =>
                        notice({ message: `Downloaded ${files.join(", ")}.` }),
                      )
                      .catch((e: Error) =>
                        notice({
                          tone: "error",
                          message: `Export failed: ${e.message}`,
                        }),
                      )
                  }
                />
              ) : activeTab?.id === "page:aiden" ? (
                <AidenPage />
              ) : activeTab?.id === "page:settings" ? (
                <SettingsPage />
              ) : activeTab?.id === "page:extensions" ? (
                <ExtensionsPage projectId={ws.project.id} />
              ) : activeTab?.id.startsWith(EXTENSION_TAB) ? (
                <ExtensionsPage
                  key={activeTab.id}
                  projectId={ws.project.id}
                  selected={activeTab.id.slice(EXTENSION_TAB.length)}
                />
              ) : activeTab?.id.startsWith(EXTENSIONS_VIEW_TAB) ? (
                <ExtensionsPage
                  key={activeTab.id}
                  projectId={ws.project.id}
                  initialTab={
                    activeTab.id.slice(EXTENSIONS_VIEW_TAB.length) as ExtensionsTab
                  }
                />
              ) : activeTab?.id.startsWith("page:ext:") ? (
                <ExtensionView key={activeTab.id} viewId={activeTab.id.slice("page:ext:".length)} />
              ) : activeTab?.id === "page:artifacts" ? (
                <ArtifactsView />
              ) : activeTab?.id === "page:marketplace" ? (
                <MarketplacePage
                  context={marketContext}
                  onUse={useMarketDataset}
                  onOpenDataset={openDataset}
                />
              ) : activeTab?.id.startsWith("page:dataset:") ? (
                <DatasetPage
                  key={activeTab.id}
                  datasetId={activeTab.id.slice("page:dataset:".length)}
                  localUsage={datasetUsage(
                    activeTab.id.slice("page:dataset:".length),
                  )}
                  onDeleted={() => ws.closeTab(activeTab.id)}
                  onRenamed={(name) => ws.renameTab(activeTab.id, name)}
                />
              ) : activeTab?.kind === "page" && me ? (
                activeTab.id === "page:plans" ? (
                  <PlansPage
                    batteries={batteries}
                    me={me}
                    onProfileChanged={account.refresh}
                  />
                ) : (
                  <BatteriesPage
                    batteries={batteries}
                    me={me}
                    onOpenPlans={openPlans}
                    projectNames={{ [ws.project.id]: ws.project.name }}
                  />
                )
              ) : component ? (
                <ComponentDetail key={component.id} component={component} />
              ) : fileWorkflow && activeTab ? (
                <StudioEditor
                  path={activeTab.label}
                  source={ws.workflowFileText(fileWorkflow.id)}
                />
              ) : (
                <div className="flex h-full items-center justify-center">
                  <p className="text-[13px] text-muted-foreground">
                    {activeTab
                      ? "This workflow no longer exists."
                      : "Nothing open. Pick a workflow from the Project panel, or File → New workflow."}
                  </p>
                </div>
              )}
            </div>
            {bottomPanel ? (
              <BottomPanel onClose={() => setBottomPanel(false)} />
            ) : null}
          </div>

          {rightPanel && activeWorkflow ? (
            <aside
              data-studio-area="right"
              aria-label={RIGHT_PANEL_TITLES[rightPanel]}
              className="qs-panel-in flex w-[22rem] shrink-0 flex-col overflow-hidden rounded-lg bg-panel"
            >
              <div ref={setRightHost} className="flex min-h-0 flex-1 flex-col" />
            </aside>
          ) : null}
          {aidenOpen ? <AidenPanel onClose={toggleAiden} /> : null}
          <StudioRightRail
            active={activeWorkflow ? rightPanel : null}
            enabled={!!activeWorkflow}
            onSelect={openRightPanel}
            collapsed={!rightRailVisible}
            onToggleCollapsed={() => setRightRailVisible((v) => !v)}
          />

        </div>
        </NotebookSidebarContext.Provider>
        <AboutDialog open={aboutOpen} onOpenChange={setAboutOpen} />
        <UpdatePrompt />
        <GiftCard batteries={batteries} />

        <CommandPalette
          open={paletteOpen}
          only={paletteOnly}
          commands={registered.commands}
          recent={registered.recent}
          onRan={registered.ran}
          onClose={() => setPaletteOpen(false)}
        />

        {syncNotice ? (
          <output
            aria-live="polite"
            className="flex items-center gap-3 border-t border-ink/[0.06] bg-panel px-3 py-1.5 text-caption text-muted-foreground"
          >
            {syncNotice}
            <button
              type="button"
              className="ml-auto text-faint hover:text-foreground"
              onClick={() => {
                setSyncMessage(null);
                ws.clearSyncNote();
              }}
            >
              Dismiss
            </button>
          </output>
        ) : null}
        <StudioStatusBar
          onToggleSidebar={() => setSidebarVisible((v) => !v)}
          savedAt={ws.savedAt}
          saveFailed={ws.saveFailed}
          onToggleRightPanel={activeWorkflow ? toggleRightPanel : undefined}
          rightPanelOpen={!!rightPanel}
        />
      </div>
    </div>
  );
}

/** Text fields and code editors have their own undo. */
function ownsUndo(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement
  );
}
