import { currentRunId, leaveRun, pushRun } from "@/lib/run-route";
import type { ExportFormat } from "@/components/studio/studio-top-bar";
import { ArtifactsView } from "@/components/artifacts/artifacts-view";
import {
  type BlockParams,
  CircuitComposer,
} from "@/components/composer/circuit-composer";
import {
  type NodeActivity,
  NodeActivityContext,
  VerificationContext,
} from "@/components/flow/node-activity";
import {
  ADD_SECRET,
  type FlowState,
  StudioFlowCanvas,
} from "@/components/flow/studio-flow-canvas";
import {
  BlockCodePanes,
  MAX_CODE_PANES,
} from "@/components/workflow/block-code-panes";
import { CompareView } from "@/components/workflow/compare-view";
import { CompilersView } from "@/components/workflow/compilers-view";
import {
  RunBar,
  type RunOptionTarget,
  type SaveState,
  onCheckOption,
} from "@/components/workflow/run-bar";
import { DebugView } from "@/components/workflow/debug-view";
import { RunHistoryView } from "@/components/workflow/run-history-view";
import { VerifyDialog } from "@/components/workflow/verify-dialog";
import { ViewSwitch } from "@/components/workflow/view-switch";
import { WorkflowRightPanel } from "@/components/workflow/right-panel";
import { WorkflowLiveResultsView } from "@/components/workflow/workflow-live-results-view";
import { WorkflowLiveRunView } from "@/components/workflow/workflow-live-run-view";
import { nodeDefinition } from "@/data/node-catalog";
import { defaultParams } from "@/data/qstudio-catalog";
import { scopeDiagnostics, useLiveChecks } from "@/hooks/use-live-checks";
import { useNotebookRun } from "@/hooks/use-notebook-run";
import { useQStudioRun } from "@/hooks/use-qstudio-run";
import { useSimulationAutoOpen } from "@/hooks/use-simulation-auto-open";
import type { SessionRun } from "@/hooks/use-workspace";
import { api } from "@/lib/api/client";
import type { RunRecord, VerifyStatus } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { openSimulation, storedFieldRefs } from "@/lib/simulation";
import {
  compositeGraph,
  nodeAtPath,
  toFlow,
  writeComposite,
} from "@/lib/composite";
import { notebookCells } from "@/lib/notebook/cells";
import { clearRunPulse, publishRunPulse } from "@/lib/run-pulse";
import { executingNodes, nodesInScope, runOrb } from "@/lib/orb-state";
import { pruneEdges } from "@/lib/ports";
import { toQStudioGraph } from "@/lib/qstudio-graph";
import type {
  CompileChoice,
  FlowNodeData,
  NotebookText,
  RightPanelId,
  Workflow,
  WorkflowView,
} from "@/types";
import { BarChart3, ChevronRight } from "lucide-react";
import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { PaneLoading } from "@/components/ui/loading";

// The Code view (and its editor, CodeMirror) loads the first time it opens: most sessions start in Flow.
const NotebookView = lazy(() =>
  import("@/components/notebook/notebook-view").then((m) => ({
    default: m.NotebookView,
  })),
);

export type EditorCommand =
  | { type: "view"; view: View; n: number }
  | { type: "add"; definition: string; n: number }
  | { type: "run"; n: number };

export const VIEWS = [
  "Build",
  "Run",
  "Results",
  "History",
  "Compare",
  "Compilers",
  "Debug",
  "Artifacts",
] as const;
export type View = (typeof VIEWS)[number];

/**
 * A workflow, opened as a tab. Build is the canvas; Run and Results are
 * lenses on the same graph. Code is per block: right-click a block → Code
 * opens it in a pane beside the canvas.
 */
export function WorkflowEditor({
  workflow,
  state,
  onChange,
  runSignal = 0,
  onRunRecorded,
  projectId,
  command,
  onCompileChange,
  historyVersion = 0,
  onViewChange,
  onTextChange,
  onDuplicate,
  onExport,
  files,
  saveState = "saved",
  onEditorViewChange,
  rightPanel = null,
  onRightPanel,
  rightHost = null,
  onOpenAllArtifacts,
}: {
  workflow: Workflow;
  /** The shell's right panel: which one is open, and the element to render it into. */
  rightPanel?: RightPanelId | null;
  onRightPanel?: (id: RightPanelId | null) => void;
  rightHost?: HTMLElement | null;
  /** The project's Artifacts page (from the right panel's Artifacts). */
  onOpenAllArtifacts?: () => void;
  /** Whether the platform has this workflow's latest edit. */
  saveState?: SaveState;
  /** The project's files, for the Code view's Files panel. */
  files?: {
    workflows: { id: string; name: string; updatedAt?: string }[];
    onOpenWorkflow: (id: string) => void;
    onOpenDataset: (id: string, name: string) => void;
  };
  /** Save a copy (the Code view's toolbar): duplicate, or export a file. */
  onDuplicate?: (id: string) => void;
  onExport?: (id: string, format: ExportFormat) => void;
  /** Bumped by undo/redo: composite levels are re-read from the graph. */
  historyVersion?: number;
  /** Flow or Code, remembered per workflow. */
  onViewChange?: (id: string, view: WorkflowView) => void;
  /** Notifies the shell when the workflow tab switches between Build, Run, Results, etc. */
  onEditorViewChange?: (view: View) => void;
  /** The Code view's Text cells changed. */
  onTextChange?: (id: string, text: NotebookText[]) => void;
  /** Save the workflow's compile choice (the Compilers view); null resets it. */
  onCompileChange?: (id: string, choice: CompileChoice | null) => void;
  /** From the command palette or the menus: switch view, add a node, or run. */
  command?: EditorCommand | null;
  /** Recorded with each run, so History can be filtered by project. */
  projectId?: string;
  state: FlowState;
  onChange: (id: string, next: FlowState) => void;
  /** Bumped by the top bar's Run button: show the Run view. */
  runSignal?: number;
  /** Reports each run (started, then finished) to the project's run list. */
  onRunRecorded?: (run: SessionRun) => void;
}) {
  const [view, setView] = useState<View>("Build");
  useEffect(() => {
    onEditorViewChange?.(view);
  }, [view, onEditorViewChange]);
  // The right panel's Inspector: the canvas renders the selected node's or
  // connection's settings into this element, and says what is selected.
  const [inspectorHost, setInspectorHost] = useState<HTMLDivElement | null>(
    null,
  );
  const [inspecting, setInspecting] = useState<"node" | "edge" | null>(null);
  const onInspect = useCallback(
    (what: "node" | "edge" | null) => {
      setInspecting(what);
      if (what) onRightPanel?.("inspector");
    },
    [onRightPanel],
  );
  // Where the Artifacts view opens: one run's (from Run), one node's (from a notebook cell).
  const [artifactFocus, setArtifactFocus] = useState<{
    runId?: string;
    node?: string;
    n: number;
  }>();
  const showArtifacts = useCallback((runId?: string, node?: string) => {
    setArtifactFocus((f) => ({ runId, node, n: (f?.n ?? 0) + 1 }));
    setView("Artifacts");
  }, []);
  const run = useQStudioRun();
  // Phase 2.1: a whole-workflow run opens the Run page at /runs/<id> as soon as it exists (no dialog first);
  // Back returns to where the person was; a reload or a shared link re-attaches (lib/run-route.ts). A notebook
  // cell's run stays in place.
  const { attach } = run;
  const runIdRef = useRef<string | null>(null);
  runIdRef.current = run.state.runId;
  const navigatedFor = useRef<string | null>(null);
  useEffect(() => {
    const id = run.state.runId;
    if (!id || run.state.status === "idle" || navigatedFor.current === id)
      return;
    navigatedFor.current = id;
    if (!run.lastWasWhole() && currentRunId() !== id) return;
    setView("Run");
    pushRun(id);
  }, [run.state.runId, run.state.status, run.lastWasWhole]);
  useEffect(() => {
    const sync = () => {
      const id = currentRunId();
      if (!id) {
        setView((v) => (v === "Run" ? "Build" : v));
        return;
      }
      if (id === runIdRef.current) {
        setView("Run");
        return;
      }
      api
        .run(id)
        .then((rec) => {
          if (rec.workflow_id !== workflow.id) return;
          navigatedFor.current = id;
          setView("Run");
          void attach(id);
        })
        .catch(() => undefined);
    };
    sync();
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, [workflow.id, attach]);
  useEffect(() => {
    // Leaving the Run view leaves its address too (without a new history entry).
    if (view !== "Run" && currentRunId() && currentRunId() === runIdRef.current)
      leaveRun();
  }, [view]);
  const workflowRef = useMemo(
    () => ({ id: workflow.id, name: workflow.name, project_id: projectId }),
    [workflow.id, workflow.name, projectId],
  );
  // A run opened from History; otherwise Results shows the latest live run.
  const [shownRecord, setShownRecord] = useState<RunRecord | null>(null);
  useEffect(() => {
    if (run.state.status === "validating" || run.state.status === "checking")
      setShownRecord(null);
  }, [run.state.status]);
  const resultsRecord = shownRecord ?? run.state.record;

  // "Run" runs: the top bar's signal, the Run command, the empty Results
  // page all bump this; the run bar starts the run where the
  // person is, without changing the view. (The view menu's "Run settings
  // and log" still opens the Run page.)
  const [runRequest, setRunRequest] = useState(0);
  const requestRun = useCallback(() => setRunRequest((n) => n + 1), []);
  const firstSignal = useRef(runSignal);
  useEffect(() => {
    if (runSignal !== firstSignal.current) requestRun();
  }, [runSignal, requestRun]);
  // The live run, for anything outside the editor that follows it.
  const lastEvent = run.state.events[run.state.events.length - 1] ?? null;
  useEffect(() => {
    publishRunPulse({
      workflowId: workflow.id,
      status: run.state.status,
      orb: runOrb(run.state.status, run.state.events),
      event: lastEvent,
    });
  }, [workflow.id, run.state.status, run.state.events, lastEvent]);
  useEffect(() => () => clearRunPulse(), []);

  // Report runs to the project's Runs list as they start and finish.
  const runStartedAt = useRef<string | null>(null);
  const { record, status, backend } = run.state;
  useEffect(() => {
    if (!record || !onRunRecorded) return;
    onRunRecorded({
      id: record.id,
      workflowId: workflow.id,
      workflowName: workflow.name,
      status:
        record.status === "succeeded" ||
        record.status === "failed" ||
        record.status === "cancelled"
          ? record.status
          : record.status === "blocked"
            ? "failed"
            : "running",
      backend: backend ?? "",
      startedAt: runStartedAt.current ?? new Date().toISOString(),
    });
  }, [record, backend, onRunRecorded, workflow.id, workflow.name]);
  useEffect(() => {
    if (status === "validating" || status === "checking")
      runStartedAt.current = new Date().toISOString();
  }, [status]);

  const graph = useMemo(
    () =>
      toQStudioGraph(
        state.nodes,
        state.edges,
        workflow.name,
        undefined,
        workflow.compile,
      ),
    [state.nodes, state.edges, workflow.name, workflow.compile],
  );

  // Composite editing: `scope` is the chain of composite ids entered, and
  // `inner` caches each level's canvas state (keeps selection and sizes).
  // Every edit is written back up the chain into the root graph.
  const [scope, setScope] = useState<string[]>([]);
  // Verification badges for the top-level blocks of this version of the graph.
  const [verified, setVerified] = useState<Record<string, VerifyStatus>>({});
  const [verifying, setVerifying] = useState<{
    node: string;
    note?: string;
  } | null>(null);
  const refreshVerified = useCallback(() => {
    api
      .verifyStatus(graph)
      .then(setVerified)
      .catch(() => setVerified({}));
  }, [graph]);
  useEffect(() => {
    const t = window.setTimeout(refreshVerified, 600);
    return () => window.clearTimeout(t);
  }, [refreshVerified]);
  const badges = useMemo(
    () =>
      scope.length
        ? {}
        : Object.fromEntries(
            Object.entries(verified).map(([id, v]) => [id, v.status]),
          ),
    [verified, scope.length],
  );
  // A solver node's stored frames, from the run Results shows (Phase 2.0 M5).
  const simulationFor = useCallback(
    (id: string) => {
      const rec = resultsRecord;
      const node = [...scope, id].join("/");
      if (!rec || !storedFieldRefs(rec).some((f) => f.node === node))
        return null;
      return () =>
        openSimulation({
          runId: rec.id,
          node,
          title: `${node} · simulation`,
        });
    },
    [resultsRecord, scope],
  );
  // The stage executing now lights up its nodes on the canvas (real events only).
  const activity = useMemo<NodeActivity>(() => {
    const orb = runOrb(run.state.status, run.state.events);
    const paths = executingNodes(run.state.status, run.state.events);
    return orb && paths.length
      ? { orb, nodes: nodesInScope(paths, scope) }
      : null;
  }, [run.state.status, run.state.events, scope]);
  const [inner, setInner] = useState<Record<string, FlowState>>({});
  const levelKey = (depth: number) => scope.slice(0, depth).join("/");
  const viewState = scope.length
    ? (inner[levelKey(scope.length)] ?? state)
    : state;

  const onCanvasChange = useCallback(
    (_path: string, next: FlowState) => {
      if (!scope.length) {
        onChange(workflow.id, next);
        return;
      }
      const updates: Record<string, FlowState> = {};
      let child = next;
      updates[scope.join("/")] = next;
      for (let depth = scope.length - 1; depth >= 0; depth--) {
        const key = scope.slice(0, depth).join("/");
        const parent = depth === 0 ? state : inner[key];
        if (!parent) return;
        child = writeComposite(parent, scope[depth], child);
        if (depth > 0) updates[key] = child;
      }
      setInner((cache) => ({ ...cache, ...updates }));
      onChange(workflow.id, child);
    },
    [scope, inner, state, onChange, workflow.id],
  );

  const openComposite = useCallback(
    (id: string) => {
      const node = viewState.nodes.find((n) => n.id === id);
      if (!node) return;
      const next = [...scope, id];
      setInner((cache) => ({
        ...cache,
        [next.join("/")]: toFlow(compositeGraph(node), node.position),
      }));
      setScope(next);
    },
    [scope, viewState],
  );

  const goToDepth = (depth: number) => setScope((s) => s.slice(0, depth));

  // Undo/redo replaced the graph: re-read each open composite level from it,
  // closing levels whose composite is gone.
  const firstHistory = useRef(historyVersion);
  // biome-ignore lint/correctness/useExhaustiveDependencies: on undo/redo only
  useEffect(() => {
    if (historyVersion === firstHistory.current) return;
    firstHistory.current = historyVersion;
    if (!scope.length) return;
    const levels: Record<string, FlowState> = {};
    let level = state;
    let depth = 0;
    for (const id of scope) {
      const node = level.nodes.find((n) => n.id === id);
      if (!node) break;
      level = toFlow(compositeGraph(node), node.position);
      depth += 1;
      levels[scope.slice(0, depth).join("/")] = level;
    }
    setInner(levels);
    if (depth < scope.length) setScope(scope.slice(0, depth));
  }, [historyVersion]);

  // Flow | Code. The notebook shows the whole graph; the cell in focus and
  // the canvas selection follow each other across the switch.
  const mode: WorkflowView = workflow.notebook?.view ?? "flow";
  const [focusPath, setFocusPath] = useState<string | null>(null);
  const [reveal, setReveal] = useState<{
    node?: string;
    edge?: string;
    n: number;
  } | null>(null);
  const canvasArea = useRef<HTMLDivElement>(null);

  /** Open the composite levels down to `parents` and select `id` there. */
  const showInFlow = useCallback(
    (path: string | null, edgeId?: string | null) => {
      onViewChange?.(workflow.id, "flow");
      if (!path || path.startsWith("text:")) return;
      const parts = path.split("/");
      const id = parts[parts.length - 1];
      const parents = parts.slice(0, -1);
      const levels: Record<string, FlowState> = {};
      let level = state;
      for (const [i, p] of parents.entries()) {
        const node = level.nodes.find((n) => n.id === p);
        if (!node) return;
        level = toFlow(compositeGraph(node), node.position);
        levels[parents.slice(0, i + 1).join("/")] = level;
      }
      const select = (l: FlowState): FlowState => ({
        nodes: l.nodes.map((n) =>
          n.selected === (n.id === id && !edgeId)
            ? n
            : { ...n, selected: n.id === id && !edgeId },
        ),
        edges: l.edges.map((e) =>
          e.selected === (e.id === edgeId)
            ? e
            : { ...e, selected: e.id === edgeId },
        ),
      });
      if (parents.length) {
        const key = parents.join("/");
        setInner((cache) => ({ ...cache, ...levels, [key]: select(level) }));
      } else onChange(workflow.id, select(state));
      setScope(parents);
      setReveal((r) => ({
        ...(edgeId ? { edge: edgeId } : { node: id }),
        n: (r?.n ?? 0) + 1,
      }));
    },
    [onViewChange, onChange, state, workflow.id],
  );

  // A canvas diagnostic's "Add secret": the Secrets panel is in the Code view.
  const [secretRequest, setSecretRequest] = useState<{
    name: string;
    n: number;
  } | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: subscribed once per workflow
  useEffect(() => {
    const onAdd = (e: Event) => {
      const name = String(
        (e as CustomEvent<{ name?: string }>).detail?.name ?? "",
      );
      setView("Build");
      onViewChange?.(workflow.id, "code");
      setSecretRequest((r) => ({ name, n: (r?.n ?? 0) + 1 }));
    };
    window.addEventListener(ADD_SECRET, onAdd);
    return () => window.removeEventListener(ADD_SECRET, onAdd);
  }, [workflow.id]);
  // Handled once: back in Flow, a later switch to Code does not reopen it.
  useEffect(() => {
    if (mode !== "code") setSecretRequest(null);
  }, [mode]);

  const switchView = (next: WorkflowView) => {
    if (next === mode) return;
    if (next === "code") {
      const selected = viewState.nodes.find((n) => n.selected);
      if (selected) setFocusPath([...scope, selected.id].join("/"));
      onViewChange?.(workflow.id, "code");
    } else showInFlow(focusPath);
  };

  // Command-palette actions: switch view, or add a node beside the others
  // at the current composite level.
  const handledCommand = useRef(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs per command
  useEffect(() => {
    if (!command || command.n === handledCommand.current) return;
    handledCommand.current = command.n;
    if (command.type === "run") {
      requestRun();
      return;
    }
    if (command.type === "view") {
      setView(command.view);
      return;
    }
    const def = nodeDefinition(command.definition);
    if (!def) return;
    const right = viewState.nodes.reduce(
      (x, n) => Math.max(x, n.position.x),
      -300,
    );
    const node = {
      id: `${def.backendType}-${Date.now().toString(36)}`,
      type: "crystal",
      position: { x: right + 300, y: 80 },
      data: { definition: def.id, params: defaultParams(def) },
    };
    onCanvasChange(workflow.id, {
      nodes: [...viewState.nodes, node],
      edges: viewState.edges,
    });
    setView("Build");
  }, [command]);

  // Live build checks on the whole graph, placed on this composite level.
  const chosen = run.backends?.find((b) => b.name === run.settings.backend);
  const checks = useLiveChecks(graph, {
    unavailableBackend: chosen && !chosen.available ? chosen.name : null,
    projectId,
  });

  const text = workflow.notebook?.text ?? [];
  const rootCells = useMemo(() => notebookCells(state, text), [state, text]);
  const nb = useNotebookRun({
    run,
    graph,
    root: state,
    cells: rootCells,
    workflow: workflowRef,
    active: mode === "code" && view === "Build",
  });
  // A simulation workflow's finished run opens its frames or its Results by itself.
  const showLatestResults = useCallback(() => {
    setShownRecord(null);
    setView("Results");
  }, []);
  useSimulationAutoOpen({
    state: run.state,
    graph,
    place: `${view}:${mode}`,
    inlineResults: mode === "code" && view === "Build",
    onShowResults: showLatestResults,
  });
  const problems = useMemo(
    () => scopeDiagnostics(checks.errors, scope),
    [checks.errors, scope],
  );

  // The inspector's resource estimate for a node at this composite level.
  const estimateNode = useCallback(
    async (id: string) => {
      const res = await api.estimate(graph);
      return res.nodes[[...scope, id].join("/")] ?? null;
    },
    [graph, scope],
  );

  const crumbs = scope.map((id, i) => {
    const parent = i === 0 ? state : inner[levelKey(i)];
    const node = parent?.nodes.find((n) => n.id === id);
    const label = (node?.data as FlowNodeData | undefined)?.params?.label;
    return typeof label === "string" ? label : id;
  });

  // Micro composer for a circuit block in the current scope.
  const [composerFor, setComposerFor] = useState<string | null>(null);
  const composerNode = composerFor
    ? viewState.nodes.find((n) => n.id === composerFor)
    : undefined;
  const saveComposer = (params: BlockParams) => {
    if (!composerNode) return;
    const nodes = viewState.nodes.map((n) =>
      n.id === composerNode.id ? { ...n, data: { ...n.data, params } } : n,
    );
    onCanvasChange(workflow.id, {
      nodes,
      edges: pruneEdges(nodes, viewState.edges),
    });
    setComposerFor(null);
  };

  // Open per-block code panes (oldest first) and the canvas/code split.
  const [codeIds, setCodeIds] = useState<string[]>([]);
  const [split, setSplit] = useState(0.5);
  const body = useRef<HTMLDivElement>(null);

  const openCode = useCallback(
    (id: string) => {
      const path = [...scope, id].join("/");
      setView("Build");
      setCodeIds((ids) =>
        ids.includes(path) ? ids : [...ids, path].slice(-MAX_CODE_PANES),
      );
    },
    [scope],
  );
  const resolve = useCallback(
    (path: string) => nodeAtPath(state, path),
    [state],
  );
  const closeCode = useCallback(
    (id: string) => setCodeIds((ids) => ids.filter((x) => x !== id)),
    [],
  );

  // Panes for deleted blocks close themselves.
  useEffect(() => {
    setCodeIds((ids) => {
      const kept = ids.filter((id) => nodeAtPath(state, id));
      return kept.length === ids.length ? ids : kept;
    });
  }, [state]);

  const startSplitDrag = (event: React.PointerEvent) => {
    event.preventDefault();
    const box = body.current?.getBoundingClientRect();
    if (!box) return;
    const move = (e: PointerEvent) =>
      setSplit(
        Math.min(0.75, Math.max(0.3, (e.clientX - box.left) / box.width)),
      );
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const showCode = view === "Build" && mode === "flow" && codeIds.length > 0;
  // The run bar sends the user to a Run-view control (folded items, a blocked run).
  const [runFocus, setRunFocus] = useState<{
    target: RunOptionTarget;
    n: number;
  } | null>(null);
  useEffect(() => {
    if (view !== "Run") setRunFocus(null);
  }, [view]);
  const openRunOption = (target: RunOptionTarget) => {
    setView("Run");
    setRunFocus((f) => ({ target, n: (f?.n ?? 0) + 1 }));
  };

  return (
    <div className="flex h-full w-full flex-col bg-background">
      <RunBar
        name={workflow.name}
        revision={workflow.revision}
        saveState={saveState}
        crumbs={
          scope.length ? (
            <nav
              aria-label="Composite path"
              className="flex min-w-0 items-center gap-1 text-[12.5px]"
            >
              {crumbs.map((label, i) => (
                <span
                  key={scope[i]}
                  className="flex min-w-0 items-center gap-1"
                >
                  <ChevronRight
                    className="h-3 w-3 shrink-0 text-faint"
                    aria-hidden="true"
                  />
                  <button
                    type="button"
                    onClick={() => goToDepth(i + 1)}
                    className={cn(
                      "truncate",
                      i === crumbs.length - 1
                        ? "font-medium text-foreground"
                        : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {label}
                  </button>
                </span>
              ))}
              <button
                type="button"
                onClick={() => goToDepth(0)}
                className="ml-1 shrink-0 text-[11px] text-faint underline-offset-2 hover:text-foreground hover:underline"
              >
                top level
              </button>
            </nav>
          ) : null
        }
        build={{ status: checks.status, problems: checks.errors.length }}
        run={run}
        graph={graph}
        workflow={workflowRef}
        compile={workflow.compile}
        onCompileChange={
          onCompileChange
            ? (choice) => onCompileChange(workflow.id, choice)
            : undefined
        }
        onCompareCompilers={() => setView("Compilers")}
        view={view}
        onView={(v) => setView(v)}
        onOpenChecks={() => onRightPanel?.("checks")}
        onRunOption={openRunOption}
        runRequest={runRequest}
        leading={
          view === "Build" ? (
            <ViewSwitch value={mode} onChange={switchView} />
          ) : null
        }
        mode={mode}
        onRunHere={
          view === "Build" && mode === "code"
            ? () => nb.start(null, "all")
            : undefined
        }
      />

      <div className="relative min-h-0 flex-1">
        {/* Build stays mounted so the canvas keeps its viewport and React Flow
            does not re-run fitView every time the user checks another view. */}
        <div
          ref={body}
          className={cn("absolute inset-0 flex", view !== "Build" && "hidden")}
        >
          <div
            ref={canvasArea}
            className="relative h-full min-w-0 flex-1"
            style={showCode ? { width: `${split * 100}%` } : undefined}
          >
            {/* The canvas stays mounted (and sized) under the notebook, so
                its viewport survives the switch. */}
            <div
              className={cn("absolute inset-0", mode === "code" && "invisible")}
              aria-hidden={mode === "code" || undefined}
              inert={mode === "code" || undefined}
            >
              <VerificationContext.Provider value={badges}>
                <NodeActivityContext.Provider value={activity}>
                  <StudioFlowCanvas
                    key={scope.join("/") || "root"}
                    path={workflow.id}
                    state={viewState}
                    onChange={onCanvasChange}
                    onOpenCode={openCode}
                    onOpenComposite={openComposite}
                    onOpenComposer={setComposerFor}
                    problems={problems}
                    checkStatus={checks.status}
                    estimateNode={estimateNode}
                    onVerify={
                      scope.length
                        ? undefined
                        : (node, note) => setVerifying({ node, note })
                    }
                    isVerified={(id) => verified[id]?.status === "verified"}
                    reveal={reveal}
                    simulationFor={simulationFor}
                    inspectorHost={
                      onRightPanel
                        ? rightPanel === "inspector"
                          ? inspectorHost
                          : null
                        : undefined
                    }
                    onInspect={onInspect}
                  />
                </NodeActivityContext.Provider>
              </VerificationContext.Provider>
            </div>
            {mode === "code" ? (
              <Suspense fallback={<PaneLoading what="Opening the Code view" />}>
                <NotebookView
                  root={state}
                  onChange={(next) => onChange(workflow.id, next)}
                  text={text}
                  onTextChange={(next) => onTextChange?.(workflow.id, next)}
                  graph={graph}
                  focusPath={focusPath}
                  onFocusPath={setFocusPath}
                  onShowInFlow={showInFlow}
                  nb={nb}
                  workflowRef={workflowRef}
                  onShowArtifacts={(runId, node) => showArtifacts(runId, node)}
                  onDuplicate={
                    onDuplicate ? () => onDuplicate(workflow.id) : undefined
                  }
                  onExport={
                    onExport ? (f) => onExport(workflow.id, f) : undefined
                  }
                  files={
                    files
                      ? {
                          ...files,
                          onOpenArtifacts: () => setView("Artifacts"),
                        }
                      : undefined
                  }
                  secretRequest={secretRequest}
                />
              </Suspense>
            ) : null}
          </div>
          {showCode ? (
            <>
              <div
                role="separator"
                aria-orientation="vertical"
                tabIndex={-1}
                onPointerDown={startSplitDrag}
                className="w-1.5 shrink-0 cursor-col-resize bg-ink/[0.04] transition-colors hover:bg-ink/[0.12]"
              />
              <div className="h-full min-w-0 flex-1">
                <BlockCodePanes
                  ids={codeIds}
                  resolve={resolve}
                  graph={graph}
                  onClose={closeCode}
                />
              </div>
            </>
          ) : null}
        </div>

        {rightHost && rightPanel
          ? createPortal(
              <WorkflowRightPanel
                id={rightPanel}
                onClose={() => onRightPanel?.(null)}
                workflowId={workflow.id}
                run={run}
                mode={mode}
                inspecting={inspecting}
                inspectorHostRef={setInspectorHost}
                onOpenArtifact={(runId, node) => showArtifacts(runId, node)}
                onCompareArtifacts={() => setView("Artifacts")}
                onOpenAllArtifacts={onOpenAllArtifacts}
                onView={setView}
                onFix={(i) => {
                  if (!i.node) return;
                  setView("Build");
                  showInFlow(i.node);
                }}
                onOption={(o) =>
                  onCheckOption(o, run, {
                    onRunOption: openRunOption,
                    onShowNode: (node) => {
                      setView("Build");
                      showInFlow(node);
                    },
                  })
                }
                onInspectState={() => setView("Debug")}
              />,
              rightHost,
            )
          : null}

        <CircuitComposer
          open={!!composerNode}
          title={composerNode?.id ?? ""}
          params={
            ((composerNode?.data as FlowNodeData | undefined)?.params ??
              {}) as BlockParams
          }
          onSave={saveComposer}
          onClose={() => setComposerFor(null)}
        />

        {verifying ? (
          <VerifyDialog
            graph={graph}
            nodeId={verifying.node}
            note={verifying.note}
            status={verified[verifying.node]}
            onClose={() => setVerifying(null)}
            onVerified={() => refreshVerified()}
          />
        ) : null}

        {view === "Run" ? (
          <WorkflowLiveRunView
            graph={graph}
            run={run}
            workflow={workflowRef}
            compile={workflow.compile}
            onCompileChange={
              onCompileChange
                ? (choice) => onCompileChange(workflow.id, choice)
                : undefined
            }
            onCompareCompilers={() => setView("Compilers")}
            onShowNode={(node) => {
              setView("Build");
              showInFlow(node);
            }}
            focus={runFocus}
            onShowResults={() => setView("Results")}
            onShowArtifacts={(runId) => showArtifacts(runId)}
          />
        ) : null}

        {view === "Artifacts" ? (
          <ArtifactsView workflowId={workflow.id} focus={artifactFocus} />
        ) : null}

        {view === "Results" ? (
          resultsRecord?.result ? (
            <div className="flex h-full flex-col">
              {resultsRecord.status === "failed" ? (
                <RunFailed error={resultsRecord.error} />
              ) : null}
              {shownRecord ? (
                <p className="shrink-0 bg-panel px-8 py-1.5 text-caption text-muted-foreground">
                  Showing a run from History ·{" "}
                  <span className="font-mono">
                    {shownRecord.id.slice(0, 8)}
                  </span>
                  {shownRecord.created
                    ? ` · ${new Date(shownRecord.created * 1000).toLocaleString()}`
                    : ""}{" "}
                  <button
                    type="button"
                    onClick={() => setShownRecord(null)}
                    className="ml-2 underline underline-offset-2 hover:text-foreground"
                  >
                    show latest run
                  </button>
                </p>
              ) : null}
              <div className="min-h-0 flex-1">
                <WorkflowLiveResultsView record={resultsRecord} />
              </div>
            </div>
          ) : resultsRecord?.status === "failed" ? (
            <div className="flex h-full flex-col">
              <RunFailed error={resultsRecord.error} />
              <div className="min-h-0 flex-1">
                <NoResults onRun={requestRun} />
              </div>
            </div>
          ) : (
            <NoResults onRun={requestRun} />
          )
        ) : null}

        {view === "History" ? (
          <RunHistoryView
            workflowId={workflow.id}
            run={run}
            onShowRecord={(record) => {
              setShownRecord(record);
              setView("Results");
            }}
            onRerunStarted={() => setView("Run")}
          />
        ) : null}

        {view === "Compare" ? (
          <CompareView graph={graph} run={run} workflow={workflowRef} />
        ) : null}

        {view === "Compilers" ? (
          <CompilersView
            graph={graph}
            run={run}
            choice={workflow.compile}
            onChoose={(choice) => onCompileChange?.(workflow.id, choice)}
            onChooseStage={(paths, choice) => {
              // A stage is compiled once: every top-level node in it gets the choice.
              const ids = new Set(paths.map((p) => p.split("/")[0]));
              onChange(workflow.id, {
                ...state,
                nodes: state.nodes.map((n) =>
                  ids.has(n.id)
                    ? {
                        ...n,
                        data: { ...(n.data as FlowNodeData), compile: choice },
                      }
                    : n,
                ),
              });
            }}
          />
        ) : null}
        {view === "Debug" ? <DebugView graph={graph} /> : null}
      </div>
    </div>
  );
}

/** A failed run's error, above whatever it kept (a diverged solver's partial result). */
function RunFailed({ error }: { error: string | null }) {
  return (
    <p
      role="alert"
      data-testid="run-failed"
      className="shrink-0 border-b border-divider bg-panel px-8 py-2 text-body-sm text-foreground"
    >
      <span className="font-medium text-status-error">This run failed</span>
      {error ? `: ${error}` : "."}
    </p>
  );
}

/** An honest empty state: nothing to show until this workflow has run. */
function NoResults({ onRun }: { onRun: () => void }) {
  return (
    <div className="flex h-full w-full items-center justify-center bg-background p-8">
      <div className="flex max-w-sm flex-col items-center gap-3 text-center">
        <BarChart3
          className="h-6 w-6 text-muted-foreground/50"
          strokeWidth={1.25}
          aria-hidden="true"
        />
        <h2 className="text-title text-foreground">No results yet</h2>
        <p className="text-body-sm leading-relaxed text-muted-foreground">
          Counts, values and per-stage details appear here once this workflow
          has run on a backend.
        </p>
        <button
          type="button"
          onClick={onRun}
          className="mt-1 flex h-8 items-center rounded-lg bg-panel px-3 text-[13px] text-foreground transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          Go to Run
        </button>
      </div>
    </div>
  );
}
