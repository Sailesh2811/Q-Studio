import { nodeDefinition } from "@/data/node-catalog";
import { qsId } from "@/data/qstudio-catalog";
import { edgeExtras, portKind, portWidth, resolvePorts } from "@/lib/ports";
import type { FlowEdgeData, FlowNodeData, PortKind } from "@/types";
import type { Edge, Node } from "@xyflow/react";

/**
 * Composite nodes on the canvas. A composite stores its subgraph inline in
 * `params.graph` in the backend's graph shape (plus each inner node's canvas
 * `position`, which the Build Factory ignores), with explicit exported ports:
 *
 *   { nodes, edges,
 *     inputs:  [{ name, kind, arity?, to:   [innerNode, port] }],
 *     outputs: [{ name, kind, arity?, from: [innerNode, port] }] }
 *
 * Everything here is pure, so it is unit-tested without a canvas.
 */

export type ExportSpec = {
  name: string;
  kind: PortKind;
  arity?: number;
  to?: [string, string];
  from?: [string, string];
};

export type CompositeGraph = {
  nodes: {
    id: string;
    type: string;
    params: Record<string, unknown>;
    position?: { x: number; y: number };
  }[];
  edges: ({
    source: string;
    sourcePort: string;
    target: string;
    targetPort: string;
  } & FlowEdgeData)[];
  inputs: ExportSpec[];
  outputs: ExportSpec[];
};

type FlowState = { nodes: Node[]; edges: Edge[] };

const COMPOSITE = qsId("composite");

export const isComposite = (node: Node | undefined) =>
  (node?.data as FlowNodeData | undefined)?.definition === COMPOSITE;

export function compositeGraph(node: Node): CompositeGraph {
  const g = ((node.data as FlowNodeData).params?.graph ??
    {}) as Partial<CompositeGraph>;
  return {
    nodes: g.nodes ?? [],
    edges: g.edges ?? [],
    inputs: g.inputs ?? [],
    outputs: g.outputs ?? [],
  };
}

const edgeId = (s: string, sp: string, t: string, tp: string) =>
  `${s}.${sp}->${t}.${tp}`;

function port(nodes: Node[], id: string, name: string, dir: "in" | "out") {
  const node = nodes.find((n) => n.id === id);
  const data = node?.data as FlowNodeData | undefined;
  const def = data ? nodeDefinition(data.definition) : undefined;
  if (!node || !def) return undefined;
  const ports = resolvePorts(def, data?.params ?? {});
  const p = (dir === "in" ? ports.inputs : ports.outputs).find(
    (x) => x.id === name,
  );
  return p ? { port: p, params: data?.params ?? {} } : undefined;
}

function unique(name: string, taken: Set<string>): string {
  let candidate = name;
  for (let i = 2; taken.has(candidate); i++) candidate = `${name}_${i}`;
  taken.add(candidate);
  return candidate;
}

export type GroupResult =
  | { ok: true; state: FlowState; compositeId: string }
  | { ok: false; reason: string };

/**
 * Move `ids` into a new composite. Every edge that crosses the selection
 * boundary becomes an exported port; the outer edges are rewired to it.
 */
export function groupAsComposite(
  state: FlowState,
  ids: string[],
  compositeId: string,
  label = "Composite",
): GroupResult {
  const inside = new Set(ids);
  const members = state.nodes.filter((n) => inside.has(n.id));
  if (members.length < 1)
    return { ok: false, reason: "Select at least one block." };
  const unknown = members.find(
    (n) => !nodeDefinition((n.data as FlowNodeData).definition),
  );
  if (unknown) {
    return {
      ok: false,
      reason: `${unknown.id} is not a node this Studio knows, so it cannot go inside a composite.`,
    };
  }

  const taken = new Set<string>();
  const inputs: ExportSpec[] = [];
  const outputs: ExportSpec[] = [];
  const outerEdges: Edge[] = [];
  const outKey = new Map<string, string>(); // inner "node.port" -> exported name

  for (const e of state.edges) {
    const sIn = inside.has(e.source);
    const tIn = inside.has(e.target);
    if (sIn && tIn) continue;
    if (!sIn && !tIn) {
      outerEdges.push(e);
      continue;
    }
    if (tIn) {
      const p = port(state.nodes, e.target, e.targetHandle ?? "", "in");
      if (!p) continue;
      const name = unique(e.targetHandle ?? "in", taken);
      inputs.push({
        name,
        kind: portKind(p.port),
        ...(portWidth(p.port, p.params) !== undefined
          ? { arity: portWidth(p.port, p.params) }
          : {}),
        to: [e.target, e.targetHandle ?? ""],
      });
      outerEdges.push({
        ...e,
        id: edgeId(e.source, e.sourceHandle ?? "", compositeId, name),
        target: compositeId,
        targetHandle: name,
      });
    } else {
      const key = `${e.source}.${e.sourceHandle}`;
      let name = outKey.get(key);
      if (!name) {
        const p = port(state.nodes, e.source, e.sourceHandle ?? "", "out");
        if (!p) continue;
        name = unique(e.sourceHandle ?? "out", taken);
        outKey.set(key, name);
        outputs.push({
          name,
          kind: portKind(p.port),
          ...(portWidth(p.port, p.params) !== undefined
            ? { arity: portWidth(p.port, p.params) }
            : {}),
          from: [e.source, e.sourceHandle ?? ""],
        });
      }
      outerEdges.push({
        ...e,
        id: edgeId(compositeId, name, e.target, e.targetHandle ?? ""),
        source: compositeId,
        sourceHandle: name,
      });
    }
  }

  const graph: CompositeGraph = {
    nodes: members.map((n) => ({
      id: n.id,
      type:
        nodeDefinition((n.data as FlowNodeData).definition)?.backendType ?? "",
      params: (n.data as FlowNodeData).params ?? {},
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
    })),
    edges: state.edges
      .filter((e) => inside.has(e.source) && inside.has(e.target))
      .map((e) => ({
        source: e.source,
        sourcePort: e.sourceHandle ?? "",
        target: e.target,
        targetPort: e.targetHandle ?? "",
        ...edgeExtras(e),
      })),
    inputs,
    outputs,
  };
  const cx = members.reduce((s, n) => s + n.position.x, 0) / members.length;
  const cy = members.reduce((s, n) => s + n.position.y, 0) / members.length;
  const composite: Node = {
    id: compositeId,
    type: "crystal",
    position: { x: Math.round(cx), y: Math.round(cy) },
    data: { definition: COMPOSITE, params: { label, graph } },
    selected: true,
  };
  return {
    ok: true,
    compositeId,
    state: {
      nodes: [
        ...state.nodes
          .filter((n) => !inside.has(n.id))
          .map((n) => ({ ...n, selected: false })),
        composite,
      ],
      edges: outerEdges,
    },
  };
}

/** Inline a composite back into its parent graph. */
export function ungroupComposite(
  state: FlowState,
  compositeId: string,
): FlowState {
  const comp = state.nodes.find((n) => n.id === compositeId);
  if (!comp || !isComposite(comp)) return state;
  const g = compositeGraph(comp);
  const outerIds = new Set(
    state.nodes.filter((n) => n.id !== compositeId).map((n) => n.id),
  );
  const rename = new Map<string, string>();
  for (const n of g.nodes) {
    let id = n.id;
    for (let i = 2; outerIds.has(id); i++) id = `${n.id}_${i}`;
    outerIds.add(id);
    rename.set(n.id, id);
  }
  const r = (id: string) => rename.get(id) ?? id;
  const inner = toFlow(g, comp.position);
  const nodes = [
    ...state.nodes.filter((n) => n.id !== compositeId),
    ...inner.nodes.map((n) => ({ ...n, id: r(n.id) })),
  ];
  const edges: Edge[] = inner.edges.map((e) => ({
    ...e,
    id: edgeId(
      r(e.source),
      e.sourceHandle ?? "",
      r(e.target),
      e.targetHandle ?? "",
    ),
    source: r(e.source),
    target: r(e.target),
  }));
  for (const e of state.edges) {
    if (e.target === compositeId) {
      const spec = g.inputs.find((i) => i.name === e.targetHandle);
      if (!spec?.to) continue;
      const [t, tp] = spec.to;
      edges.push({
        ...e,
        id: edgeId(e.source, e.sourceHandle ?? "", r(t), tp),
        target: r(t),
        targetHandle: tp,
      });
    } else if (e.source === compositeId) {
      const spec = g.outputs.find((o) => o.name === e.sourceHandle);
      if (!spec?.from) continue;
      const [s, sp] = spec.from;
      edges.push({
        ...e,
        id: edgeId(r(s), sp, e.target, e.targetHandle ?? ""),
        source: r(s),
        sourceHandle: sp,
      });
    } else {
      edges.push(e);
    }
  }
  return { nodes, edges };
}

/** A composite's stored graph → canvas state (for "Open"). */
export function toFlow(g: CompositeGraph, origin = { x: 0, y: 0 }): FlowState {
  return {
    nodes: g.nodes.map((n, i) => ({
      id: n.id,
      type: "crystal",
      position: n.position ?? { x: origin.x + i * 290, y: origin.y },
      data: { definition: qsId(n.type), params: n.params },
    })),
    edges: g.edges.map((e) => {
      const data: FlowEdgeData = {};
      if (e.modifiers) data.modifiers = e.modifiers;
      if (e.qubit_map) data.qubit_map = e.qubit_map;
      return {
        id: edgeId(e.source, e.sourcePort, e.target, e.targetPort),
        source: e.source,
        sourceHandle: e.sourcePort,
        target: e.target,
        targetHandle: e.targetPort,
        ...(Object.keys(data).length ? { data } : {}),
      };
    }),
  };
}

/**
 * Canvas state edited inside a composite → its stored graph. Exported ports
 * whose inner endpoint disappeared are dropped; kinds and widths refresh.
 */
export function fromFlow(
  prev: CompositeGraph,
  flow: FlowState,
): CompositeGraph {
  const refresh = (spec: ExportSpec, dir: "in" | "out"): ExportSpec | null => {
    const end = dir === "in" ? spec.to : spec.from;
    if (!end) return null;
    const p = port(flow.nodes, end[0], end[1], dir);
    if (!p) return null;
    const w = portWidth(p.port, p.params);
    const { arity: _old, ...rest } = spec;
    return {
      ...rest,
      kind: portKind(p.port),
      ...(w !== undefined ? { arity: w } : {}),
    };
  };
  return {
    nodes: flow.nodes.map((n) => ({
      id: n.id,
      type:
        nodeDefinition((n.data as FlowNodeData).definition)?.backendType ?? "",
      params: (n.data as FlowNodeData).params ?? {},
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
    })),
    edges: flow.edges.map((e) => ({
      source: e.source,
      sourcePort: e.sourceHandle ?? "",
      target: e.target,
      targetPort: e.targetHandle ?? "",
      ...edgeExtras(e),
    })),
    inputs: prev.inputs
      .map((s) => refresh(s, "in"))
      .filter((s): s is ExportSpec => !!s),
    outputs: prev.outputs
      .map((s) => refresh(s, "out"))
      .filter((s): s is ExportSpec => !!s),
  };
}

/** Write an edited inner graph back into composite `id` of `parent`. */
export function writeComposite(
  parent: FlowState,
  id: string,
  inner: FlowState,
): FlowState {
  const comp = parent.nodes.find((n) => n.id === id);
  if (!comp) return parent;
  const graph = fromFlow(compositeGraph(comp), inner);
  const ins = new Set(graph.inputs.map((p) => p.name));
  const outs = new Set(graph.outputs.map((p) => p.name));
  const data = comp.data as FlowNodeData;
  return {
    nodes: parent.nodes.map((n) =>
      n.id === id
        ? { ...n, data: { ...data, params: { ...data.params, graph } } }
        : n,
    ),
    // Outer edges to ports that no longer exist are removed.
    edges: parent.edges.filter(
      (e) =>
        !(e.target === id && !ins.has(e.targetHandle ?? "")) &&
        !(e.source === id && !outs.has(e.sourceHandle ?? "")),
    ),
  };
}

/** Find the canvas node at `a/b/c` (composite ids, then the inner node). */
export function nodeAtPath(root: FlowState, path: string): Node | undefined {
  const parts = path.split("/");
  let level: FlowState = root;
  for (const [i, id] of parts.entries()) {
    const node = level.nodes.find((n) => n.id === id);
    if (!node || i === parts.length - 1) return node;
    if (!isComposite(node)) return undefined;
    level = toFlow(compositeGraph(node));
  }
  return undefined;
}
