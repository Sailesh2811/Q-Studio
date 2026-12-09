import { ARTIFACT_DRAG_MIME } from "@/components/artifacts/artifact-browser";
import { DATASET_DRAG_MIME } from "@/components/datasets/datasets-panel";
import {
  EdgeInspector,
  defaultQubitMap,
} from "@/components/flow/edge-inspector";
import { FlowNode } from "@/components/flow/flow-node";
import {
  KIND_STROKE,
  KIND_TEXT,
  KindEdge,
  type KindEdgeType,
} from "@/components/flow/kind-edge";
import { NodeInspector } from "@/components/flow/node-inspector";
import {
  NodeStyleProvider,
  NodeStyleSwitch,
} from "@/components/flow/node-style";
import { OverlayGrip } from "@/components/ui/overlay-grip";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useDraggableOverlay } from "@/hooks/use-draggable-overlay";
import {
  LIBRARY_CHANGED,
  NODE_DRAG_MIME,
  PARAMS_DRAG_MIME,
} from "@/data/node-catalog";
import { nodeDefinition } from "@/data/node-catalog";
import { defaultParams, qsId } from "@/data/qstudio-catalog";
import { type Diagnostic, type ResourceEstimate, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import {
  groupAsComposite,
  isComposite,
  ungroupComposite,
} from "@/lib/composite";
import { SHOW_DATASETS, enqueueUpload } from "@/lib/datasets/upload-queue";
import {
  brokenEdges,
  checkConnection,
  edgeExtras,
  edgeKindOf,
  edgeWidths,
  hasPort,
  isUnitary,
  modifierLabel,
  pruneEdges,
  withExtras,
} from "@/lib/ports";
import type { EdgeKind, FlowNodeData } from "@/types";
import {
  Background,
  BackgroundVariant,
  type Connection,
  ConnectionLineType,
  type Edge,
  type EdgeChange,
  type IsValidConnection,
  type Node,
  type NodeChange,
  Panel,
  ReactFlow,
  ReactFlowProvider,
  addEdge,
  applyEdgeChanges,
  applyNodeChanges,
  useReactFlow,
} from "@xyflow/react";
import {
  AlertTriangle,
  Ban,
  Boxes,
  Check,
  ChevronDown,
  ChevronUp,
  Code2,
  FolderOpen,
  Grid3x3,
  Group,
  Library,
  Maximize2,
  Minus,
  PenLine,
  Plus,
  Settings2,
  ShieldCheck,
  Trash2,
  Ungroup,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { ScenarioRecord } from "@/lib/scenario/model";
import { moduleOfNode, openScenarioBuilder } from "@/lib/scenario/window";
import { SIMULATION_NODE_TYPES } from "@/lib/simulation-auto-open";

const nodeTypes = { crystal: FlowNode };

const edgeTypes = { kind: KindEdge };

/** A build diagnostic placed on this canvas level (see scopeDiagnostics). */
export type CanvasProblem = { diag: Diagnostic; node?: string; edge?: string };

export type FlowState = { nodes: Node[]; edges: Edge[] };

/**
 * The `.crystal` node builder. Opened as an ordinary editor tab — a flow is
 * just another open file.
 */
type CanvasProps = {
  path: string;
  state: FlowState;
  onChange: (path: string, next: FlowState) => void;
  /** Opens the micro composer for a circuit block node. */
  onOpenComposer?: (nodeId: string) => void;
  /** Opens the per-block code pane beside the canvas. */
  onOpenCode?: (nodeId: string) => void;
  /** Verify a block against what it should do; with a note when something needs it first. */
  onVerify?: (nodeId: string, note?: string) => void;
  /** Whether a block's current version has passed Verify (promotion needs it). */
  isVerified?: (nodeId: string) => boolean;
  /** Enters a composite to edit its inner graph. */
  onOpenComposite?: (nodeId: string) => void;
  /** Build errors from the live check, placed on this level's nodes/edges. */
  problems?: CanvasProblem[];
  /** Live-check state, shown next to the problems. */
  checkStatus?: "idle" | "checking" | "ok" | "problems" | "offline";
  /** Resource estimate of a node on this level (for the inspector). */
  estimateNode?: (nodeId: string) => Promise<ResourceEstimate | null>;
  /** View only (a shared link): no editing, menus or drops. */
  readOnly?: boolean;
  /** Bring a node (or an edge, with its inspector) into view; `n` repeats it. */
  reveal?: { node?: string; edge?: string; n: number } | null;
  /** A simulation node's stored frames: the opener, or null when its last run stored none (Phase 2.0 M5). */
  simulationFor?: (nodeId: string) => (() => void) | null;
  /**
   * Where the node and connection inspectors render: an element in the right
   * panel; null while that panel shows something else (they are not drawn);
   * undefined to float over the canvas (a shared, read-only view).
   */
  inspectorHost?: HTMLElement | null;
  /** What is inspected now (a node, a connection, nothing), for the panel hosting the inspector. */
  onInspect?: (what: "node" | "edge" | null) => void;
};

/** Solver nodes with a scenario to edit (qstudio_nodes/library/physics.py). */
const SIMULATION_NODES = new Set([
  "lbm_flow",
  "lbm_thermal_flow",
  "lbm_species",
]);

export function StudioFlowCanvas(props: CanvasProps) {
  return (
    <NodeStyleProvider>
      <ReactFlowProvider>
        <Canvas {...props} />
      </ReactFlowProvider>
    </NodeStyleProvider>
  );
}

function Canvas({
  path,
  state,
  onChange,
  onOpenComposer,
  onOpenCode,
  onOpenComposite,
  onVerify,
  isVerified,
  problems = [],
  checkStatus = "idle",
  estimateNode,
  readOnly = false,
  reveal,
  simulationFor,
  inspectorHost,
  onInspect,
}: CanvasProps) {
  const wrapper = useRef<HTMLDivElement>(null);
  const { screenToFlowPosition, zoomIn, zoomOut, fitView } = useReactFlow();
  const controlsDrag = useDraggableOverlay({
    storageKey: "qstudio.overlay.canvasControls",
    boundsRef: wrapper,
  });

  // Refit when the canvas is resized: opening/closing code panes, dragging
  // the splitter, or resizing the window. Debounced so a drag refits once.
  useEffect(() => {
    const el = wrapper.current;
    if (!el) return;
    let timer: number | undefined;
    let last = "";
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      const key = `${Math.round(width)}x${Math.round(height)}`;
      if (!width || !height || key === last) return;
      // The first callback is the initial size, not a resize: ReactFlow's own
      // fitView already placed the graph, and a second animated fit would move
      // the viewport (closing a menu opened meanwhile).
      const first = last === "";
      last = key;
      if (first) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        fitView({ padding: 0.12, minZoom: 0.4, maxZoom: 1, duration: 180 });
      }, 160);
    });
    observer.observe(el);
    return () => {
      window.clearTimeout(timer);
      observer.disconnect();
    };
  }, [fitView]);

  const onNodesChange = useCallback(
    (changes: NodeChange[]) =>
      onChange(path, {
        nodes: applyNodeChanges(changes, state.nodes),
        edges: state.edges,
      }),
    [onChange, path, state],
  );

  const onEdgesChange = useCallback(
    (changes: EdgeChange[]) =>
      onChange(path, {
        nodes: state.nodes,
        edges: applyEdgeChanges(changes, state.edges),
      }),
    [onChange, path, state],
  );

  // Why the connection being dragged is refused; shown until the drag ends
  // and briefly after, so the reason is readable.
  const [rejection, setRejection] = useState<string | null>(null);
  const rejectionTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(rejectionTimer.current), []);

  const isValidConnection = useCallback<IsValidConnection>(
    (connection) => {
      const verdict = checkConnection(state.nodes, state.edges, connection);
      const reason = verdict.ok ? null : verdict.reason;
      setRejection((current) => (current === reason ? current : reason));
      return verdict.ok;
    },
    [state],
  );

  const onConnectStart = useCallback(() => {
    window.clearTimeout(rejectionTimer.current);
    setRejection(null);
  }, []);

  const onConnectEnd = useCallback(() => {
    window.clearTimeout(rejectionTimer.current);
    rejectionTimer.current = window.setTimeout(() => setRejection(null), 4000);
  }, []);

  // The edge whose settings (modifiers, qubit map) are open.
  const [edgeFor, setEdgeFor] = useState<string | null>(null);
  const inspectedEdge = edgeFor
    ? (state.edges.find((e) => e.id === edgeFor) ?? null)
    : null;

  const onConnect = useCallback(
    (connection: Connection) => {
      const verdict = checkConnection(state.nodes, state.edges, connection);
      if (!verdict.ok) return;
      const id = `${connection.source}.${connection.sourceHandle}->${connection.target}.${connection.targetHandle}`;
      let edge: Edge = { ...connection, id };
      if (verdict.needsMap) {
        // Different widths: start from "in order, ancillas for the rest"
        // and open the mapper so the choice is visible and editable.
        const w = edgeWidths(state.nodes, connection);
        if (w.source !== undefined && w.target !== undefined)
          edge = withExtras(edge, {
            qubit_map: defaultQubitMap(w.source, w.target),
          });
        setEdgeFor(id);
        setSettingsFor(null);
      }
      onChange(path, { nodes: state.nodes, edges: addEdge(edge, state.edges) });
    },
    [onChange, path, state],
  );

  const replaceEdge = useCallback(
    (next: Edge) =>
      onChange(path, {
        nodes: state.nodes,
        edges: state.edges.map((e) => (e.id === next.id ? next : e)),
      }),
    [onChange, path, state],
  );

  const removeEdge = useCallback(
    (id: string) => {
      onChange(path, {
        nodes: state.nodes,
        edges: state.edges.filter((e) => e.id !== id),
      });
      setEdgeFor((current) => (current === id ? null : current));
    },
    [onChange, path, state],
  );

  // Errors by node and edge id on this level.
  const errorAt = useMemo(() => {
    const nodes = new Map<string, string>();
    const edges = new Map<string, string>();
    for (const p of problems) {
      if (p.edge) edges.set(p.edge, p.diag.message);
      else if (p.node) nodes.set(p.node, p.diag.message);
    }
    return { nodes, edges };
  }, [problems]);

  const styledNodes = useMemo(
    () =>
      errorAt.nodes.size
        ? state.nodes.map((n) =>
            errorAt.nodes.has(n.id) ? { ...n, className: "qs-node-error" } : n,
          )
        : state.nodes,
    [state.nodes, errorAt],
  );

  // Edges that no longer fit their ports (e.g. after a Code-view edit) are
  // kept and drawn as errors until fixed; nothing is deleted.
  const broken = useMemo(() => brokenEdges(state), [state]);

  const styledEdges = useMemo(
    () =>
      state.edges.map((edge): Edge | KindEdgeType => {
        const kind =
          edgeKindOf(state.nodes, edge) ??
          (broken.has(edge.id) ? "dataflow" : undefined);
        if (!kind) return edge;
        // A port that is gone has no handle to draw to: draw the kept edge
        // to the node itself, as an error, rather than not at all.
        const ends = broken.has(edge.id)
          ? {
              sourceHandle: hasPort(
                state.nodes,
                edge.source,
                edge.sourceHandle,
                "outputs",
              )
                ? edge.sourceHandle
                : null,
              targetHandle: hasPort(
                state.nodes,
                edge.target,
                edge.targetHandle,
                "inputs",
              )
                ? edge.targetHandle
                : null,
            }
          : {};
        const extras = edgeExtras(edge);
        let label: string | undefined;
        if (kind === "compose") {
          const w = edgeWidths(state.nodes, edge);
          label = extras.qubit_map
            ? `${w.source ?? "?"} → ${extras.qubit_map.length} q · mapped`
            : w.source !== undefined
              ? `${w.source}q`
              : undefined;
        } else if (kind === "invoke") {
          // Always a chip, so the edge (and its modifiers) is easy to open.
          label = modifierLabel(extras.modifiers) || "U";
        }
        return {
          ...edge,
          ...ends,
          type: "kind",
          data: {
            kind,
            label,
            error: errorAt.edges.get(edge.id) ?? broken.get(edge.id),
            onOpen: () => {
              setEdgeFor(edge.id);
              setSettingsFor(null);
            },
          },
        };
      }),
    [state, errorAt, broken],
  );

  // Settings opens from the node's context menu, not on plain selection.
  const [settingsFor, setSettingsFor] = useState<string | null>(null);

  // "Show in Flow" from the Code view: frame the node or the edge's two ends
  // (after the refit that follows the canvas becoming visible again).
  const revealN = reveal?.n;
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs once per request
  useEffect(() => {
    if (!reveal) return;
    const edge = reveal.edge
      ? state.edges.find((e) => e.id === reveal.edge)
      : undefined;
    const ids = edge
      ? [edge.source, edge.target]
      : reveal.node
        ? [reveal.node]
        : [];
    if (edge) {
      setEdgeFor(edge.id);
      setSettingsFor(null);
    }
    if (!ids.length) return;
    const timer = window.setTimeout(
      () =>
        fitView({
          nodes: ids.map((id) => ({ id })),
          padding: 0.5,
          maxZoom: 1,
          duration: 220,
        }),
      260,
    );
    return () => window.clearTimeout(timer);
  }, [revealN]);
  const inspected = settingsFor
    ? (state.nodes.find((n) => n.id === settingsFor) ?? null)
    : null;
  const inspectedId = inspected?.id ?? null;
  const inspectedEdgeId = inspectedEdge?.id ?? null;
  useEffect(() => {
    onInspect?.(inspectedId ? "node" : inspectedEdgeId ? "edge" : null);
  }, [inspectedId, inspectedEdgeId, onInspect]);

  const [menu, setMenu] = useState<{ id: string; x: number; y: number } | null>(
    null,
  );
  const closeMenu = useCallback(() => setMenu(null), []);

  const deleteNode = useCallback(
    (id: string) => {
      onChange(path, {
        nodes: state.nodes.filter((n) => n.id !== id),
        edges: state.edges.filter((e) => e.source !== id && e.target !== id),
      });
      setSettingsFor((current) => (current === id ? null : current));
    },
    [onChange, path, state],
  );

  const setParams = useCallback(
    (id: string, params: Record<string, unknown>) =>
      onChange(path, {
        nodes: state.nodes.map((n) =>
          n.id === id ? { ...n, data: { ...n.data, params } } : n,
        ),
        edges: pruneEdges(
          state.nodes.map((n) =>
            n.id === id ? { ...n, data: { ...n.data, params } } : n,
          ),
          state.edges,
        ),
      }),
    [onChange, path, state],
  );

  /** Apply a fix the Build Factory suggested for a diagnostic (``option`` picks one of several). */
  const applyFix = useCallback(
    (problem: CanvasProblem, option?: string) => {
      const action = problem.diag.fix?.action;
      if (action === "add_secret") {
        // The Secrets panel lives in the Code view: the editor opens it, prefilled.
        window.dispatchEvent(
          new CustomEvent(ADD_SECRET, {
            detail: { name: String(problem.diag.fix?.name ?? "") },
          }),
        );
        return;
      }
      if (action === "fit_features") {
        const fix = problem.diag.fix;
        const edge = problem.edge
          ? state.edges.find((e) => e.id === problem.edge)
          : undefined;
        if (
          option === "set_n" &&
          problem.node &&
          typeof fix?.have === "number"
        ) {
          const node = state.nodes.find((n) => n.id === problem.node);
          if (node)
            setParams(node.id, {
              ...((node.data as FlowNodeData).params ?? {}),
              n: fix.have,
            });
        } else if (edge && option) {
          const type =
            option === "pca"
              ? "pca"
              : option === "one_hot"
                ? "one_hot"
                : "select_features";
          const params = type === "pca" ? { n_components: fix?.want } : {};
          const res = insertBetween(state, edge, type, params);
          if (res) {
            onChange(path, res.state);
            // Select features needs its columns: open its settings.
            if (type === "select_features") setSettingsFor(res.id);
          }
        }
        return;
      }
      const edge = problem.edge
        ? state.edges.find((e) => e.id === problem.edge)
        : undefined;
      if (action === "remove_edge" && edge) removeEdge(edge.id);
      else if (action === "remove_modifiers" && edge)
        replaceEdge(withExtras(edge, { modifiers: undefined }));
      else if (action === "open_qubit_mapper" && edge) {
        const w = edgeWidths(state.nodes, edge);
        if (!edgeExtras(edge).qubit_map && w.source && w.target)
          replaceEdge(
            withExtras(edge, {
              qubit_map: defaultQubitMap(w.source, w.target),
            }),
          );
        setEdgeFor(edge.id);
        setSettingsFor(null);
      } else if (action === "insert_measure" && edge) {
        onChange(path, insertMeasure(state, edge));
      }
    },
    [onChange, path, removeEdge, replaceEdge, setParams, state],
  );

  // Composite actions. Grouping applies to the selection when the
  // right-clicked node is part of it.
  const [notice, setNotice] = useState<string | null>(null);
  const [promoting, setPromoting] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const group = useCallback(
    (ids: string[]) => {
      const count = state.nodes.filter(isComposite).length + 1;
      const res = groupAsComposite(
        state,
        ids,
        `composite-${Date.now().toString(36)}`,
        `Composite ${count}`,
      );
      if (res.ok) onChange(path, res.state);
      else setNotice(res.reason);
    },
    [onChange, path, state],
  );

  const menuItems = (id: string): MenuItem[] => {
    const node = state.nodes.find((n) => n.id === id);
    // Nodes from a newer manifest than this build are unknown to the catalogue.
    const known = !!nodeDefinition(String(node?.data?.definition ?? ""));
    const selection = state.nodes.filter((n) => n.selected).map((n) => n.id);
    const groupIds =
      selection.includes(id) && selection.length > 1 ? selection : [id];
    const items: MenuItem[] = [
      {
        label: "Code",
        icon: Code2,
        run: () => onOpenCode?.(id),
        disabled: !known,
      },
      {
        label: "Settings",
        icon: Settings2,
        run: () => {
          setSettingsFor(id);
          setEdgeFor(null);
        },
        disabled: !known,
      },
    ];
    const def = nodeDefinition(String(node?.data?.definition ?? ""));
    if (def?.backendType === "circuit_block" && node) {
      const params = (node.data as FlowNodeData).params ?? {};
      items.unshift({
        label: "Edit circuit",
        icon: PenLine,
        run: () => onOpenComposer?.(id),
        disabled: !onOpenComposer,
      });
      items.push(
        params.promoted
          ? {
              label: "Demote to circuit block",
              icon: Boxes,
              run: () => {
                const { promoted: _p, ...rest } = params;
                setParams(id, rest);
              },
            }
          : {
              label: "Promote to subroutine…",
              icon: Boxes,
              run: () =>
                isVerified && onVerify && !isVerified(id)
                  ? onVerify(
                      id,
                      "A Subroutine is reused as a known unitary, so promoting needs a passing verification of this version first.",
                    )
                  : setPromoting(id),
              disabled: !isUnitary(def, params),
              hint: isUnitary(def, params) ? undefined : "not unitary",
            },
      );
    }
    if (
      onVerify &&
      node &&
      def &&
      def.backendType !== "measure" &&
      (def.backendType === "circuit_block" ||
        isComposite(node) ||
        def.nodeType === "subroutine")
    ) {
      items.push({
        label: "Verify…",
        icon: ShieldCheck,
        run: () => onVerify(id),
      });
    }
    if (def?.backendType === "circuit_block" || isComposite(node)) {
      items.push({
        label: "Save to library…",
        icon: Library,
        run: () => setSaving(id),
      });
    }
    if (def && SIMULATION_NODES.has(def.backendType)) {
      const module = moduleOfNode(def.backendType);
      if (module && node) {
        items.push({
          label: "Edit scenario…",
          icon: Grid3x3,
          run: () =>
            openScenarioBuilder({
              title: `Scenario · ${id}`,
              module,
              value:
                ((node.data as FlowNodeData).params?.scenario as
                  | ScenarioRecord
                  | undefined) ?? null,
              // the canvas as it is when Apply is pressed (runs and saves may have changed it meanwhile)
              onApply: (scenario) => {
                const cur = latest.current;
                const target = cur.nodes.find((n) => n.id === id);
                if (!target) return;
                const params = {
                  ...((target.data as FlowNodeData).params ?? {}),
                  scenario,
                };
                onChange(path, {
                  nodes: cur.nodes.map((n) =>
                    n.id === id ? { ...n, data: { ...n.data, params } } : n,
                  ),
                  edges: cur.edges,
                });
              },
            }),
          disabled: readOnly,
        });
      }
    }
    // Solvers, and field_metrics (a benchmark case or a heater placement runs the solver itself).
    if (def && SIMULATION_NODE_TYPES.has(def.backendType)) {
      const open = simulationFor?.(id) ?? null;
      items.push({
        label: "Open simulation",
        icon: Boxes,
        run: () => open?.(),
        disabled: !open,
        hint: open ? undefined : "run first",
      });
    }
    if (isComposite(node)) {
      items.push(
        {
          label: "Open",
          icon: FolderOpen,
          run: () => onOpenComposite?.(id),
          disabled: !onOpenComposite,
        },
        {
          label: "Ungroup",
          icon: Ungroup,
          run: () => onChange(path, ungroupComposite(state, id)),
        },
      );
    }
    items.push({
      label:
        groupIds.length > 1
          ? `Group ${groupIds.length} as composite`
          : "Group as composite",
      icon: Group,
      run: () => group(groupIds),
      disabled: !known,
    });
    items.push({
      label: "Delete",
      icon: Trash2,
      run: () => deleteNode(id),
      danger: true,
    });
    return items;
  };

  const onDragOver = useCallback((event: React.DragEvent) => {
    const types = event.dataTransfer.types;
    if (
      types.includes("Files") ||
      types.includes(DATASET_DRAG_MIME) ||
      types.includes(ARTIFACT_DRAG_MIME)
    ) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
      return;
    }
    if (!types.includes(NODE_DRAG_MIME)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
  }, []);

  // A Dataset node lands after its upload finishes; by then the graph may have changed.
  const latest = useRef(state);
  latest.current = state;
  const placeDataset = useCallback(
    (
      position: { x: number; y: number },
      datasetId: string,
      version: number | null,
    ) => {
      const def = nodeDefinition(qsId("dataset"));
      if (!def) return;
      const node: Node = {
        id: `dataset-${Date.now().toString(36)}`,
        type: "crystal",
        position,
        data: {
          definition: def.id,
          params: { ...defaultParams(def), dataset_id: datasetId, version },
        },
      };
      onChange(path, {
        nodes: [...latest.current.nodes, node],
        edges: latest.current.edges,
      });
    },
    [onChange, path],
  );

  /**
   * An artifact dropped on the canvas becomes a node that references it, pinned
   * by its checksum when the graph is built: a model → Load model, trained
   * parameters → Load parameters, a table → a Dataset node on its version.
   * Anything else is refused, with the reason.
   */
  const placeArtifact = useCallback(
    (
      position: { x: number; y: number },
      a: { id: string; kind: string; name: string },
    ) => {
      const place = (type: string, params: Record<string, unknown>) => {
        const def = nodeDefinition(qsId(type));
        if (!def) return;
        const node: Node = {
          id: `${type}-${Date.now().toString(36)}`,
          type: "crystal",
          position,
          data: {
            definition: def.id,
            params: { ...defaultParams(def), ...params },
          },
        };
        onChange(path, {
          nodes: [...latest.current.nodes, node],
          edges: latest.current.edges,
        });
      };
      const refuse = (reason: string) => {
        window.clearTimeout(rejectionTimer.current);
        setRejection(reason);
        rejectionTimer.current = window.setTimeout(
          () => setRejection(null),
          5000,
        );
      };
      if (a.kind === "model") return place("load_model", { artifact_id: a.id });
      if (a.kind === "params")
        return place("load_params", { artifact_id: a.id });
      if (a.kind === "table") {
        api
          .artifactContent(a.id)
          .then((b) => b.text())
          .then((t) => {
            const src = (
              JSON.parse(t) as {
                source?: { dataset_id?: string; version?: number };
              }
            ).source;
            if (!src?.dataset_id)
              return refuse(`${a.name} does not name its dataset.`);
            placeDataset(position, src.dataset_id, src.version ?? null);
          })
          .catch((e: Error) =>
            refuse(`Could not read ${a.name}: ${e.message}`),
          );
        return;
      }
      refuse(
        `${a.name} is ${a.kind === "counts" || a.kind === "plot" ? "a result" : `a ${a.kind}`}: only models, trained parameters and tables can be used as nodes.`,
      );
    },
    [onChange, path, placeDataset],
  );

  const onDrop = useCallback(
    (event: React.DragEvent) => {
      const position = screenToFlowPosition({
        x: event.clientX,
        y: event.clientY,
      });
      const art = event.dataTransfer.getData(ARTIFACT_DRAG_MIME);
      if (art) {
        event.preventDefault();
        placeArtifact(position, JSON.parse(art));
        return;
      }
      const dropped = event.dataTransfer.getData(DATASET_DRAG_MIME);
      if (dropped) {
        event.preventDefault();
        api
          .dataset(dropped)
          .then((d) => placeDataset(position, d.id, d.latest?.version ?? null))
          .catch(() => placeDataset(position, dropped, null));
        return;
      }
      if (event.dataTransfer.files.length) {
        event.preventDefault();
        // Uploads show their progress in the Datasets panel.
        window.dispatchEvent(new CustomEvent(SHOW_DATASETS));
        Array.from(event.dataTransfer.files).forEach((file, i) => {
          enqueueUpload(file)
            .then((r) =>
              placeDataset(
                { x: position.x + i * 40, y: position.y + i * 40 },
                r.dataset.id,
                r.version.version,
              ),
            )
            .catch(() => undefined);
        });
        return;
      }
      const definition = event.dataTransfer.getData(NODE_DRAG_MIME);
      const def = definition ? nodeDefinition(definition) : undefined;
      if (!def) return;
      event.preventDefault();

      // Library items carry their own params (a saved block or composite).
      let params = defaultParams(def);
      const carried = event.dataTransfer.getData(PARAMS_DRAG_MIME);
      if (carried) {
        try {
          params = JSON.parse(carried);
        } catch {
          // Malformed payload: fall back to the defaults.
        }
      }
      const node: Node = {
        id: `${def.backendType}-${Date.now().toString(36)}`,
        type: "crystal",
        position,
        data: { definition, params },
      };
      onChange(path, { nodes: [...state.nodes, node], edges: state.edges });
    },
    [onChange, path, screenToFlowPosition, state, placeDataset, placeArtifact],
  );

  const defaultEdgeOptions = useMemo(
    () => ({
      type: "smoothstep" as const,
      style: { stroke: "hsl(var(--edge-dataflow))", strokeWidth: 1.5 },
    }),
    [],
  );

  // The inspectors: over the canvas, or in the right panel (the editor's host element).
  const docked = inspectorHost != null;
  const edgeInspectorEl =
    inspectedEdge && !inspected ? (
      <EdgeInspector
        docked={docked}
        edge={inspectedEdge}
        nodes={state.nodes}
        onChange={replaceEdge}
        onDelete={() => removeEdge(inspectedEdge.id)}
        onClose={() => setEdgeFor(null)}
      />
    ) : null;
  const nodeInspectorEl = inspected ? (
    <NodeInspector
      docked={docked}
      node={inspected}
      onChange={(params) => setParams(inspected.id, params)}
      onClose={() => setSettingsFor(null)}
      onOpenComposer={
        onOpenComposer ? () => onOpenComposer(inspected.id) : undefined
      }
      estimate={estimateNode ? () => estimateNode(inspected.id) : undefined}
      downstreamQubits={downstreamQubits(state, inspected.id)}
      downstreamTask={downstreamTask(state, inspected.id)}
    />
  ) : null;

  return (
    <div ref={wrapper} className="relative h-full w-full bg-background">
      <ReactFlow
        nodes={styledNodes}
        edges={styledEdges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onEdgeClick={(_, edge) => {
          if (readOnly) return;
          setEdgeFor(edge.id);
          setSettingsFor(null);
        }}
        nodesDraggable={!readOnly}
        nodesConnectable={!readOnly}
        elementsSelectable={!readOnly}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={onConnect}
        isValidConnection={isValidConnection}
        onConnectStart={onConnectStart}
        onConnectEnd={onConnectEnd}
        onNodeContextMenu={(event, node) => {
          event.preventDefault();
          if (readOnly) return;
          const box = wrapper.current?.getBoundingClientRect();
          setMenu({
            id: node.id,
            x: event.clientX - (box?.left ?? 0),
            y: event.clientY - (box?.top ?? 0),
          });
        }}
        onPaneClick={closeMenu}
        onPaneContextMenu={(event) => {
          event.preventDefault();
          closeMenu();
        }}
        onMoveStart={closeMenu}
        onNodeClick={(event, node) => {
          // A plain click opens the node's parameters (modifier clicks only select).
          if (readOnly || event.shiftKey || event.metaKey || event.ctrlKey)
            return;
          if (!nodeDefinition(String(node.data?.definition ?? ""))) return;
          setSettingsFor(node.id);
          setEdgeFor(null);
        }}
        onNodeDoubleClick={(_, node) => {
          if (readOnly) return;
          const def = nodeDefinition(String(node.data?.definition ?? ""));
          if (def?.backendType === "circuit_block") onOpenComposer?.(node.id);
        }}
        onDragOver={readOnly ? undefined : onDragOver}
        onDrop={readOnly ? undefined : onDrop}
        defaultEdgeOptions={defaultEdgeOptions}
        connectionLineType={ConnectionLineType.SmoothStep}
        connectionLineStyle={{
          stroke: "rgb(var(--ink) / 0.45)",
          strokeWidth: 1.5,
        }}
        connectionRadius={30}
        snapToGrid
        snapGrid={[10, 10]}
        minZoom={0.4}
        maxZoom={2}
        fitView
        fitViewOptions={{ padding: 0.16, minZoom: 0.4, maxZoom: 1 }}
        panOnScroll
        selectionOnDrag
        selectNodesOnDrag={false}
        deleteKeyCode={readOnly ? null : ["Backspace", "Delete"]}
        proOptions={{ hideAttribution: true }}
        className="qaulium-flow"
      >
        {/* Fine dots for orientation, plus a sparse rule every 6 cells so the
            canvas reads as measured space rather than noise. */}
        <Background
          id="dots"
          variant={BackgroundVariant.Dots}
          gap={20}
          size={1}
          color="rgb(var(--ink) / 0.08)"
        />
        <Background
          id="rule"
          variant={BackgroundVariant.Lines}
          gap={120}
          lineWidth={1}
          color="rgb(var(--ink) / 0.035)"
        />

        {rejection ? (
          <Panel position="top-center" className="!mt-3">
            <output className="flex max-w-[460px] items-start gap-2 rounded-lg bg-panel px-3 py-2 text-caption text-foreground shadow-overlay ring-1 ring-port-params/40">
              <Ban
                className="mt-0.5 h-3.5 w-3.5 shrink-0 text-port-params"
                aria-hidden="true"
              />
              <span>{rejection}</span>
            </output>
          </Panel>
        ) : null}

        {info ? (
          <Panel position="top-center" className="!mt-3">
            <output className="flex max-w-[460px] items-start gap-2 rounded-lg bg-panel px-3 py-2 text-caption text-foreground shadow-overlay ring-1 ring-port-qubits/40">
              <Check
                className="mt-0.5 h-3.5 w-3.5 shrink-0 text-port-qubits"
                aria-hidden="true"
              />
              <span>{info}</span>
              <button
                type="button"
                aria-label="Dismiss"
                onClick={() => setInfo(null)}
                className="ml-1 text-faint hover:text-foreground"
              >
                ×
              </button>
            </output>
          </Panel>
        ) : null}

        {notice ? (
          <Panel position="top-center" className="!mt-3">
            <output className="flex max-w-[460px] items-start gap-2 rounded-lg bg-panel px-3 py-2 text-caption text-foreground shadow-overlay ring-1 ring-port-params/40">
              <Ban
                className="mt-0.5 h-3.5 w-3.5 shrink-0 text-port-params"
                aria-hidden="true"
              />
              <span>{notice}</span>
              <button
                type="button"
                aria-label="Dismiss"
                onClick={() => setNotice(null)}
                className="ml-1 text-faint hover:text-foreground"
              >
                ×
              </button>
            </output>
          </Panel>
        ) : null}

        {inspectorHost === undefined && edgeInspectorEl ? (
          <Panel position="top-right" className="!mr-3 !mt-3">
            {edgeInspectorEl}
          </Panel>
        ) : null}

        {saving
          ? (() => {
              const n = state.nodes.find((x) => x.id === saving);
              const data = n?.data as FlowNodeData | undefined;
              const d = data ? nodeDefinition(data.definition) : undefined;
              if (!n || !data || !d) return null;
              const params = data.params ?? {};
              const suggested =
                (params.promoted as { name?: string } | undefined)?.name ??
                (typeof params.label === "string" ? params.label : d.label);
              return (
                <Panel position="top-center" className="!mt-3">
                  <SaveToLibraryForm
                    suggestedName={suggested}
                    node={{ type: d.backendType, params }}
                    onDone={(message) => {
                      setSaving(null);
                      if (message) setInfo(message);
                    }}
                  />
                </Panel>
              );
            })()
          : null}

        {promoting ? (
          <Panel position="top-center" className="!mt-3">
            <PromoteForm
              onCancel={() => setPromoting(null)}
              onPromote={(promoted) => {
                const n = state.nodes.find((x) => x.id === promoting);
                const params = (n?.data as FlowNodeData | undefined)?.params;
                if (n) setParams(n.id, { ...params, promoted });
                setPromoting(null);
              }}
            />
          </Panel>
        ) : null}

        <Panel position="bottom-right" className="!mb-3 !mr-3">
          <EdgeLegend boundsRef={wrapper} />
        </Panel>

        {problems.length || checkStatus === "offline" ? (
          <Panel position="bottom-center" className="!mb-3">
            <ProblemsPanel
              problems={problems}
              offline={checkStatus === "offline"}
              onFix={applyFix}
            />
          </Panel>
        ) : null}

        {inspectorHost === undefined && nodeInspectorEl ? (
          <Panel position="top-right" className="!mr-3 !mt-3">
            {nodeInspectorEl}
          </Panel>
        ) : null}

        <Panel position="bottom-left" className="!mb-7 !ml-3">
          <div
            ref={(el) => {
              controlsDrag.elRef.current = el;
            }}
            onPointerDown={controlsDrag.bind.onPointerDown}
            onMouseDown={controlsDrag.bind.onMouseDown}
            style={controlsDrag.bind.style}
            className={cn(
              "nodrag nopan flex select-none items-center gap-0.5 rounded-lg bg-panel p-1 shadow-overlay ring-1 ring-ink/[0.08]",
              controlsDrag.dragging && "cursor-grabbing",
            )}
          >
            <OverlayGrip
              label="canvas controls"
              dragging={controlsDrag.dragging}
              onReset={controlsDrag.reset}
              onNudge={controlsDrag.nudge}
            />
            <ControlButton label="Zoom out" onClick={() => zoomOut()}>
              <Minus className="h-3.5 w-3.5" />
            </ControlButton>
            <ControlButton label="Zoom in" onClick={() => zoomIn()}>
              <Plus className="h-3.5 w-3.5" />
            </ControlButton>
            <ControlButton
              label="Fit to view"
              onClick={() => fitView({ padding: 0.16, duration: 220 })}
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </ControlButton>
            <span className="mx-1 h-4 w-px bg-ink/[0.08]" />
            <NodeStyleSwitch />
          </div>
        </Panel>
      </ReactFlow>

      {inspectorHost
        ? createPortal(
            <>
              {edgeInspectorEl}
              {nodeInspectorEl}
            </>,
            inspectorHost,
          )
        : null}

      {menu ? (
        <NodeMenu
          x={menu.x}
          y={menu.y}
          bounds={wrapper.current?.getBoundingClientRect()}
          items={menuItems(menu.id)}
          onClose={closeMenu}
        />
      ) : null}
    </div>
  );
}

function ControlButton({
  label,
  onClick,
  children,
}: {
  label: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Tooltip delayDuration={400}>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          onClick={onClick}
          className="flex h-6 w-6 items-center justify-center rounded text-muted-foreground transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent side="top">{label}</TooltipContent>
    </Tooltip>
  );
}

type MenuItem = {
  label: string;
  icon: typeof Code2;
  run: () => void;
  disabled?: boolean;
  hint?: string;
  danger?: boolean;
};

/** Right-click menu for a node: Code, Settings, composite actions, Delete. */
function NodeMenu({
  x,
  y,
  bounds,
  items,
  onClose,
}: {
  x: number;
  y: number;
  bounds?: DOMRect;
  items: MenuItem[];
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current
      ?.querySelector<HTMLButtonElement>("button:not(:disabled)")
      ?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    const onDown = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as globalThis.Node)) onClose();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown, true);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown, true);
    };
  }, [onClose]);

  // Keep the menu inside the canvas.
  const W = 196;
  const H = items.length * 28 + 8;
  const left = bounds ? Math.max(4, Math.min(x, bounds.width - W - 8)) : x;
  const top = bounds ? Math.max(4, Math.min(y, bounds.height - H - 8)) : y;

  return (
    <div
      ref={ref}
      role="menu"
      style={{ left, top, width: W }}
      className="absolute z-50 flex flex-col rounded-lg bg-panel p-1 shadow-overlay ring-1 ring-ink/[0.1]"
    >
      {items.map((item) => (
        <button
          key={item.label}
          type="button"
          role="menuitem"
          disabled={item.disabled}
          onClick={() => {
            item.run();
            onClose();
          }}
          className={cn(
            "flex h-7 items-center gap-2 rounded-md px-2 text-left text-[12.5px] transition-colors",
            "focus-visible:bg-panel-raised focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-40",
            item.danger
              ? "text-port-params hover:bg-port-params/10"
              : "text-foreground hover:bg-panel-raised",
          )}
        >
          <item.icon className="h-3.5 w-3.5" aria-hidden="true" />
          {item.label}
          {item.hint ? (
            <span className="ml-auto text-xxs text-faint">{item.hint}</span>
          ) : null}
        </button>
      ))}
    </div>
  );
}

/**
 * Fix for "qubits into a classical input" and "qubits across a boundary":
 * put a Measure between them. The measured counts go on to the original
 * input when it takes them.
 */
function insertMeasure(state: FlowState, edge: Edge): FlowState {
  const src = state.nodes.find((n) => n.id === edge.source);
  const dst = state.nodes.find((n) => n.id === edge.target);
  if (!src || !dst) return state;
  const id = `measure-${Date.now().toString(36)}`;
  const measure: Node = {
    id,
    type: "crystal",
    position: {
      x: Math.round((src.position.x + dst.position.x) / 2),
      y: Math.round((src.position.y + dst.position.y) / 2) + 90,
    },
    data: { definition: "qs.measure", params: {} },
  };
  const nodes = [...state.nodes, measure];
  const kept = state.edges.filter((e) => e.id !== edge.id);
  const into: Edge = {
    id: `${edge.source}.${edge.sourceHandle}->${id}.in`,
    source: edge.source,
    sourceHandle: edge.sourceHandle,
    target: id,
    targetHandle: "in",
  };
  const onward: Edge = {
    id: `${id}.counts->${edge.target}.${edge.targetHandle}`,
    source: id,
    sourceHandle: "counts",
    target: edge.target,
    targetHandle: edge.targetHandle,
  };
  const edges = [...kept, into];
  return checkConnection(nodes, edges, onward).ok
    ? { nodes, edges: [...edges, onward] }
    : { nodes, edges };
}

/** Put a new node of ``type`` on a Table edge: source → node.data → target. */
function insertBetween(
  state: { nodes: Node[]; edges: Edge[] },
  edge: Edge,
  type: string,
  params: Record<string, unknown>,
): { state: { nodes: Node[]; edges: Edge[] }; id: string } | null {
  const def = nodeDefinition(qsId(type));
  const a = state.nodes.find((n) => n.id === edge.source);
  const b = state.nodes.find((n) => n.id === edge.target);
  if (!def || !a || !b) return null;
  const id = `${type}-${Date.now().toString(36)}`;
  const node: Node = {
    id,
    type: "crystal",
    position: {
      x: (a.position.x + b.position.x) / 2,
      y: (a.position.y + b.position.y) / 2 + 80,
    },
    data: { definition: def.id, params: { ...defaultParams(def), ...params } },
  };
  const into: Edge = {
    id: `${edge.source}.${edge.sourceHandle}->${id}.data`,
    source: edge.source,
    sourceHandle: edge.sourceHandle,
    target: id,
    targetHandle: "data",
  };
  const out: Edge = {
    id: `${id}.data->${edge.target}.${edge.targetHandle}`,
    source: id,
    sourceHandle: "data",
    target: edge.target,
    targetHandle: edge.targetHandle,
  };
  return {
    id,
    state: {
      nodes: [...state.nodes, node],
      edges: [...state.edges.filter((e) => e.id !== edge.id), into, out],
    },
  };
}

const FIT_LABEL: Record<
  string,
  (want?: number, have?: number | null) => string
> = {
  pca: (want) => `Insert PCA → ${want}`,
  select_features: () => "Insert Select features",
  one_hot: () => "Insert One-hot",
  set_n: (_, have) => `Set n to ${have}`,
};

/** Ask the editor to open the Code view's Secrets panel: detail {name}. */
export const ADD_SECRET = "qstudio:add-secret";

const FIX_LABEL: Record<string, string> = {
  insert_measure: "Insert Measure",
  remove_modifiers: "Remove modifiers",
  open_qubit_mapper: "Map qubits",
  remove_edge: "Remove connection",
};

/** Build errors of the current graph, each with its one-click fix if any. */
function ProblemsPanel({
  problems,
  offline,
  onFix,
}: {
  problems: CanvasProblem[];
  offline: boolean;
  onFix: (p: CanvasProblem, option?: string) => void;
}) {
  const [open, setOpen] = useState(true);
  if (offline && !problems.length) {
    return (
      <output className="rounded-lg bg-panel px-3 py-1.5 text-caption text-faint shadow-overlay ring-1 ring-ink/[0.08]">
        Live checks are off: the backend is not reachable.
      </output>
    );
  }
  return (
    <section
      aria-label="Problems"
      className="flex max-h-[220px] w-[min(640px,80vw)] flex-col overflow-hidden rounded-lg bg-panel shadow-overlay ring-1 ring-port-params/40"
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex h-8 shrink-0 items-center gap-2 px-3 text-left text-[12.5px] text-foreground"
      >
        <AlertTriangle className="h-3.5 w-3.5 text-port-params" />
        {problems.length} problem{problems.length === 1 ? "" : "s"} in this
        graph
        {open ? (
          <ChevronDown className="ml-auto h-3.5 w-3.5 text-faint" />
        ) : (
          <ChevronUp className="ml-auto h-3.5 w-3.5 text-faint" />
        )}
      </button>
      {open ? (
        <ul className="custom-scroll flex flex-col gap-1 overflow-y-auto px-3 pb-2">
          {problems.map((p, i) => (
            <li
              // biome-ignore lint/suspicious/noArrayIndexKey: diagnostics have no ids
              key={i}
              className="flex items-start gap-2 text-[12px] leading-relaxed"
            >
              <span className="min-w-0 flex-1 text-muted-foreground">
                <span className="font-mono text-faint">{p.diag.code}</span>{" "}
                {p.diag.message}
              </span>
              {p.diag.fix?.action === "fit_features" ? (
                <span className="flex shrink-0 flex-wrap justify-end gap-1">
                  {(p.diag.fix.options ?? []).map((o) => (
                    <button
                      key={o}
                      type="button"
                      onClick={() => onFix(p, o)}
                      className="rounded-md bg-panel-raised px-2 py-0.5 text-[11.5px] text-foreground hover:bg-ink/10"
                    >
                      {FIT_LABEL[o]?.(p.diag.fix?.want, p.diag.fix?.have) ?? o}
                    </button>
                  ))}
                </span>
              ) : p.diag.fix?.action === "add_secret" ? (
                <button
                  type="button"
                  data-control="canvas.fix.add-secret"
                  onClick={() => onFix(p)}
                  className="shrink-0 rounded-md bg-panel-raised px-2 py-0.5 text-[11.5px] text-foreground hover:bg-ink/10"
                >
                  Add secret
                </button>
              ) : p.diag.fix &&
                FIX_LABEL[p.diag.fix.action] &&
                (p.edge || p.node) ? (
                <button
                  type="button"
                  onClick={() => onFix(p)}
                  className="shrink-0 rounded-md bg-panel-raised px-2 py-0.5 text-[11.5px] text-foreground hover:bg-ink/10"
                >
                  {FIX_LABEL[p.diag.fix.action]}
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

const LEGEND: EdgeKind[] = ["compose", "invoke", "measure", "dataflow"];

/** Which line is which. Collapsed to a single row until opened. */
function EdgeLegend({
  boundsRef,
}: {
  boundsRef: React.RefObject<HTMLElement | null>;
}) {
  const [open, setOpen] = useState(false);
  const drag = useDraggableOverlay({
    storageKey: "qstudio.overlay.edgeLegend",
    boundsRef,
  });
  return (
    <div
      ref={(el) => {
        drag.elRef.current = el;
      }}
      onPointerDown={drag.bind.onPointerDown}
      onMouseDown={drag.bind.onMouseDown}
      style={drag.bind.style}
      className={cn(
        "nodrag nopan select-none rounded-lg bg-panel px-2.5 py-1.5 text-[11.5px] shadow-overlay ring-1 ring-ink/[0.08]",
        drag.dragging && "cursor-grabbing",
      )}
    >
      <div className="flex items-center gap-1">
        <OverlayGrip
          label="edge legend"
          dragging={drag.dragging}
          onReset={drag.reset}
          onNudge={drag.nudge}
          className="-ml-1"
        />
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="flex items-center gap-2 text-muted-foreground hover:text-foreground"
        >
          Edges
          {LEGEND.map((k) => (
            <Swatch key={k} kind={k} />
          ))}
        </button>
      </div>
      {open ? (
        <ul className="mt-1.5 flex flex-col gap-1">
          {LEGEND.map((k) => (
            <li
              key={k}
              className="flex items-center gap-2 text-muted-foreground"
            >
              <Swatch kind={k} />
              {KIND_TEXT[k]}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function Swatch({ kind }: { kind: EdgeKind }) {
  const s = KIND_STROKE[kind];
  return (
    <svg width="22" height="8" aria-hidden="true">
      <line
        x1="1"
        y1="4"
        x2="21"
        y2="4"
        stroke={s.stroke as string}
        strokeWidth={Number(s.strokeWidth)}
        strokeDasharray={s.strokeDasharray as string | undefined}
      />
    </svg>
  );
}

/** Name (and optional notes) for a block promoted to a Subroutine. */
function PromoteForm({
  onPromote,
  onCancel,
}: {
  onPromote: (p: { name: string; docs?: string }) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState("");
  const [docs, setDocs] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (name.trim())
          onPromote({
            name: name.trim(),
            ...(docs.trim() ? { docs: docs.trim() } : {}),
          });
      }}
      className="flex w-[320px] flex-col gap-2 rounded-lg bg-panel p-3 text-[12.5px] shadow-overlay ring-1 ring-ink/[0.1]"
    >
      <h3 className="font-medium text-foreground">Promote to subroutine</h3>
      <p className="text-faint">
        A unitary block becomes a reusable Subroutine: it can be invoked with
        modifiers and, later, saved to your library.
      </p>
      <input
        // biome-ignore lint/a11y/noAutofocus: the form's first field
        autoFocus
        aria-label="Subroutine name"
        placeholder="Name"
        value={name}
        onChange={(e) => setName(e.target.value)}
        className="h-7 rounded-md border border-ink/10 bg-background px-2 text-foreground"
      />
      <textarea
        aria-label="Description"
        placeholder="What it does (optional)"
        value={docs}
        onChange={(e) => setDocs(e.target.value)}
        rows={2}
        className="rounded-md border border-ink/10 bg-background px-2 py-1 text-foreground"
      />
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={onCancel}
          className="h-7 rounded-md bg-panel-raised px-3 text-foreground hover:bg-ink/10"
        >
          Cancel
        </button>
        <button
          type="submit"
          disabled={!name.trim()}
          className="h-7 rounded-md bg-foreground px-3 text-background disabled:opacity-40"
        >
          Promote
        </button>
      </div>
    </form>
  );
}

/** Save a circuit block or composite to the library, as a new version. */
function SaveToLibraryForm({
  suggestedName,
  node,
  onDone,
}: {
  suggestedName: string;
  node: { type: string; params: Record<string, unknown> };
  onDone: (message?: string) => void;
}) {
  const [name, setName] = useState(suggestedName);
  const [version, setVersion] = useState("1.0.0");
  const [description, setDescription] = useState("");
  const [tags, setTags] = useState("");
  const [visibility, setVisibility] = useState("private");
  // Private items are a plan perk: default to the most private one allowed.
  const [privateOk, setPrivateOk] = useState(true);
  useEffect(() => {
    api
      .batteries()
      .then((s) => {
        if (s.enabled && !s.perks.private_library) {
          setPrivateOk(false);
          setVisibility((v) => (v === "private" ? "org" : v));
        }
      })
      .catch(() => undefined);
  }, []);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const field =
    "h-7 rounded-md border border-ink/10 bg-background px-2 text-foreground";
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          const item = await api.saveToLibrary({
            name: name.trim(),
            version: version.trim(),
            description,
            tags: tags
              .split(",")
              .map((t) => t.trim())
              .filter(Boolean),
            visibility,
            node,
          });
          window.dispatchEvent(new Event(LIBRARY_CHANGED));
          onDone(
            `Saved ${item.name} ${item.version} to your library (${item.node_type}${item.is_unitary ? ", unitary" : ""}, ${item.visibility}).`,
          );
        } catch (err) {
          setError((err as Error).message);
          setBusy(false);
        }
      }}
      className="flex w-[340px] flex-col gap-2 rounded-lg bg-panel p-3 text-[12.5px] shadow-overlay ring-1 ring-ink/[0.1]"
    >
      <h3 className="font-medium text-foreground">Save to library</h3>
      <p className="text-faint">
        Versions are kept: saving again needs a new version number. Private:
        only you · Org: your organisation · Public: every signed-in user.
      </p>
      <input
        aria-label="Library name"
        value={name}
        onChange={(e) => setName(e.target.value)}
        className={field}
      />
      <div className="flex gap-2">
        <input
          aria-label="Version"
          value={version}
          onChange={(e) => setVersion(e.target.value)}
          className={cn(field, "w-24 font-mono")}
        />
        <select
          aria-label="Visibility"
          value={visibility}
          onChange={(e) => setVisibility(e.target.value)}
          className={cn(field, "flex-1")}
        >
          <option value="private" disabled={!privateOk}>
            {privateOk ? "Private" : "Private (paid plans)"}
          </option>
          <option value="org">Org</option>
          <option value="public">Public</option>
        </select>
      </div>
      <input
        aria-label="Tags"
        placeholder="tags, comma separated"
        value={tags}
        onChange={(e) => setTags(e.target.value)}
        className={field}
      />
      <textarea
        aria-label="Library description"
        placeholder="What it does (optional)"
        rows={2}
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        className="rounded-md border border-ink/10 bg-background px-2 py-1 text-foreground"
      />
      {error ? <p className="text-port-params">{error}</p> : null}
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={() => onDone()}
          className="h-7 rounded-md bg-panel-raised px-3 text-foreground hover:bg-ink/10"
        >
          Cancel
        </button>
        <button
          type="submit"
          disabled={busy || !name.trim()}
          className="h-7 rounded-md bg-foreground px-3 text-background disabled:opacity-40"
        >
          Save
        </button>
      </div>
    </form>
  );
}

/** The learning task a node's data feeds: from the first model reached downstream. */
const MODEL_TASK: Record<string, string> = {
  qnn_regressor: "regression",
  vqc: "classification",
  qsvm: "classification",
  quantum_kernel: "classification",
  hybrid_head: "classification",
};

function downstreamTask(
  state: { nodes: Node[]; edges: Edge[] },
  from: string,
): string | null {
  const seen = new Set([from]);
  let frontier = [from];
  while (frontier.length) {
    const next: string[] = [];
    for (const id of frontier) {
      for (const e of state.edges) {
        if (e.source !== id || seen.has(e.target)) continue;
        seen.add(e.target);
        const def = (
          state.nodes.find((x) => x.id === e.target)?.data as
            | FlowNodeData
            | undefined
        )?.definition;
        if (def && MODEL_TASK[def]) return MODEL_TASK[def];
        next.push(e.target);
      }
    }
    frontier = next;
  }
  return null;
}

/** The qubit count (a node's `n`) first reached downstream of a node, breadth first. */
function downstreamQubits(
  state: { nodes: Node[]; edges: Edge[] },
  from: string,
): number | null {
  const seen = new Set([from]);
  let frontier = [from];
  while (frontier.length) {
    const next: string[] = [];
    for (const id of frontier) {
      for (const e of state.edges) {
        if (e.source !== id || seen.has(e.target)) continue;
        seen.add(e.target);
        const n = (
          state.nodes.find((x) => x.id === e.target)?.data as
            | FlowNodeData
            | undefined
        )?.params?.n;
        if (typeof n === "number" && n > 0) return n;
        next.push(e.target);
      }
    }
    frontier = next;
  }
  return null;
}
