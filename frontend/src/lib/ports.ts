import compatTable from "@/data/generated/port-compat.json";
import { nodeDefinition } from "@/data/node-catalog";
import { KIND_FAMILY } from "@/data/qstudio-catalog";
import type {
  EdgeKind,
  EdgeModifiers,
  FlowEdgeData,
  FlowNodeData,
  NodeDefinition,
  NodePort,
  NodeType,
  PortKind,
  PortType,
} from "@/types";
import type { Connection, Edge, Node } from "@xyflow/react";

/**
 * Connection rules. The compatibility matrix and its rejection messages are
 * generated from the backend (qstudio_nodes.ports), so the canvas rejects
 * exactly what the Build Factory rejects, with the same words.
 */

type Cell = { ok: true; edge: string } | { ok: false; reason: string };
const MATRIX = compatTable.matrix as Record<string, Record<string, Cell>>;
const SIZED = new Set(compatTable.sized);

/** Fallback kind for a port that carries only a colour family. */
const FAMILY_KIND: Record<PortType, PortKind> = {
  qubits: "QReg",
  operator: "Unitary",
  params: "Params",
  classical: "Counts",
  result: "Expectation",
  any: "Any",
};

export function portKind(port: NodePort): PortKind {
  return port.kind ?? FAMILY_KIND[port.type];
}

export type EdgeClass = "coherent" | "subroutine" | "classical";

export function compat(
  src: PortKind,
  dst: PortKind,
): { ok: true; edge: EdgeClass } | { ok: false; reason: string } {
  const cell = MATRIX[src]?.[dst];
  if (!cell) return { ok: false, reason: `${src} cannot connect to ${dst}.` };
  return cell.ok ? { ok: true, edge: cell.edge as EdgeClass } : cell;
}

/** Ops that make a circuit non-unitary (mirrors fragment.NON_UNITARY). */
const NON_UNITARY = new Set(["measure", "reset", "prep", "if"]);

/** Non-unitary op names in a circuit block's ops (empty = a pure gate). */
export function nonUnitaryOps(ops: unknown): string[] {
  const found: string[] = [];
  for (const op of Array.isArray(ops) ? ops : []) {
    const name = (op as { op?: unknown })?.op;
    if (
      typeof name === "string" &&
      NON_UNITARY.has(name) &&
      !found.includes(name)
    )
      found.push(name);
  }
  return found;
}

/**
 * Whether an instance is a pure gate (may be invoked and modified). Mirrors
 * NodeImpl.is_unitary: circuit blocks decide from their ops, composites from
 * the nodes behind their exported gate outputs.
 */
export function isUnitary(
  def: NodeDefinition,
  params: Record<string, unknown> = {},
): boolean {
  if (def.backendType === "circuit_block")
    return nonUnitaryOps(params.ops).length === 0;
  if (def.backendType === "composite") {
    const graph = (params.graph ?? {}) as {
      nodes?: { id: string; type: string; params?: Record<string, unknown> }[];
      outputs?: { kind: string; from?: [string, string] }[];
    };
    const gates = (graph.outputs ?? []).filter(
      (o) => o.kind === "Unitary" || o.kind === "Oracle",
    );
    return (
      gates.length > 0 &&
      gates.every((o) => {
        const inner = graph.nodes?.find((n) => n.id === o.from?.[0]);
        const d = inner ? nodeDefinition(`qs.${inner.type}`) : undefined;
        return !!d && isUnitary(d, inner?.params ?? {});
      })
    );
  }
  return def.unitary === true;
}

/** Strictness for composites: a composite is as restricted as its strictest part. */
const STRICTNESS: NodeType[] = [
  "classical",
  "measurement",
  "subroutine",
  "circuit_block",
  "algorithm",
];

/**
 * The instance's formal type: a promoted unitary block is a Subroutine, and a
 * composite inherits the strictest type of its contents.
 */
export function nodeTypeOf(
  def: NodeDefinition,
  params: Record<string, unknown> = {},
): NodeType {
  if (def.backendType === "composite") {
    const inner =
      (
        (params.graph ?? {}) as {
          nodes?: { type: string; params?: Record<string, unknown> }[];
        }
      ).nodes ?? [];
    let strictest: NodeType = "subroutine";
    for (const n of inner) {
      const d = nodeDefinition(`qs.${n.type}`);
      if (!d) continue;
      const t = nodeTypeOf(d, n.params ?? {});
      if (STRICTNESS.indexOf(t) > STRICTNESS.indexOf(strictest)) strictest = t;
    }
    return strictest;
  }
  if (
    def.backendType === "circuit_block" &&
    params.promoted &&
    isUnitary(def, params)
  )
    return "subroutine";
  return def.nodeType;
}

type PortSpecJson = {
  name: string;
  kind: PortKind;
  arity?: number | string;
  label?: string;
  optional?: boolean;
};

/**
 * Ports of one node instance. Mirrors NodeImpl.ports(): circuit blocks gain a
 * Params input per θ symbol, composites declare their ports in their graph.
 */
export function resolvePorts(
  def: NodeDefinition,
  params: Record<string, unknown> = {},
): { inputs: NodePort[]; outputs: NodePort[] } {
  if (def.backendType === "composite") {
    const graph = (params.graph ?? {}) as {
      inputs?: PortSpecJson[];
      outputs?: PortSpecJson[];
    };
    const map = (p: PortSpecJson): NodePort => ({
      id: p.name,
      label: p.label ?? p.name,
      kind: p.kind,
      type: KIND_FAMILY[p.kind],
      arity: p.arity,
      optional: p.optional,
    });
    return {
      inputs: (graph.inputs ?? []).map(map),
      outputs: (graph.outputs ?? []).map(map),
    };
  }
  if (def.backendType === "circuit_block") {
    const symbols = (params.symbols ?? {}) as Record<string, number>;
    const extra: NodePort[] = Object.entries(symbols)
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([name, size]) => ({
        id: name,
        label: `${name} (θ)`,
        kind: "Params",
        type: "params",
        arity: size,
        optional: true,
      }));
    // Mirrors CircuitBlock.ports(): internal measurements add a Counts output.
    const ops = (params.ops ?? []) as { op?: string }[];
    const measures = ops.some((o) => o.op === "measure");
    const counts: NodePort[] = measures
      ? [{ id: "counts", label: "counts", kind: "Counts", type: "classical" }]
      : [];
    // A block that is not a pure gate has no Unitary output.
    const outputs = isUnitary(def, params)
      ? def.outputs
      : def.outputs.filter((p) => p.kind !== "Unitary");
    return {
      inputs: [...def.inputs, ...extra],
      outputs: [...outputs, ...counts],
    };
  }
  return { inputs: def.inputs, outputs: def.outputs };
}

/** Width of a port on an instance, if known (explicit param or literal). */
export function portWidth(
  port: NodePort,
  params: Record<string, unknown> = {},
): number | undefined {
  if (typeof port.arity === "number") return port.arity;
  if (typeof port.arity === "string") {
    const v = params[port.arity];
    return typeof v === "number" ? v : undefined;
  }
  return undefined;
}

export function portLabel(
  port: NodePort,
  params: Record<string, unknown> = {},
): string {
  const kind = portKind(port);
  if (!port.kind) return port.label;
  if (!SIZED.has(kind)) return `${port.label} · ${kind}`;
  const w = portWidth(port, params) ?? port.arity ?? "?";
  return `${port.label} · ${kind}[${w}]`;
}

function nodeInfo(nodes: Node[], id: string | null) {
  const node = nodes.find((n) => n.id === id);
  if (!node) return undefined;
  const data = node.data as FlowNodeData;
  const def = nodeDefinition(data.definition);
  if (!def) return undefined;
  const params = data.params ?? {};
  return { node, def, params, ports: resolvePorts(def, params) };
}

/** An edge's modifiers and qubit map, cleaned (identity values dropped). */
export function edgeExtras(edge: Edge): FlowEdgeData {
  const data = (edge.data ?? {}) as FlowEdgeData;
  const out: FlowEdgeData = {};
  const m = cleanModifiers(data.modifiers);
  if (m) out.modifiers = m;
  if (Array.isArray(data.qubit_map)) out.qubit_map = [...data.qubit_map];
  return out;
}

export function cleanModifiers(
  m: EdgeModifiers | undefined,
): EdgeModifiers | undefined {
  if (!m) return undefined;
  const out: EdgeModifiers = {};
  if (m.ctrl && m.ctrl > 0) out.ctrl = m.ctrl;
  if (m.inv) out.inv = true;
  if (m.power && m.power > 1) out.power = m.power;
  if (m.repeat && m.repeat > 1) out.repeat = m.repeat;
  return Object.keys(out).length ? out : undefined;
}

/** Replace an edge's modifiers / qubit map (undefined removes them). */
export function withExtras(edge: Edge, patch: FlowEdgeData): Edge {
  const next: FlowEdgeData = { ...edgeExtras(edge), ...patch };
  const data: FlowEdgeData = {};
  const m = cleanModifiers(next.modifiers);
  if (m) data.modifiers = m;
  if (next.qubit_map) data.qubit_map = next.qubit_map;
  const { data: _old, ...rest } = edge;
  return Object.keys(data).length ? { ...rest, data } : rest;
}

/** "inv · ctrl 1 · ^2 · ×3" */
export function modifierLabel(m: EdgeModifiers | undefined): string {
  if (!m) return "";
  return [
    m.inv ? "inv" : "",
    m.ctrl ? `ctrl ${m.ctrl}` : "",
    m.power ? `^${m.power}` : "",
    m.repeat ? `×${m.repeat}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/** The formal kind of an edge (mirrors ports.edge_kind_for). */
export function edgeKindOf(nodes: Node[], edge: Edge): EdgeKind | undefined {
  const src = nodeInfo(nodes, edge.source);
  const port = src?.ports.outputs.find((p) => p.id === edge.sourceHandle);
  if (!port) return undefined;
  const kind = portKind(port);
  if (kind === "QReg") {
    const dst = nodeInfo(nodes, edge.target);
    return dst?.def.nodeType === "measurement" ? "measure" : "compose";
  }
  if (kind === "Oracle" || kind === "Unitary") return "invoke";
  return "dataflow";
}

/** Widths at both ends of an edge, when known. */
export function edgeWidths(
  nodes: Node[],
  edge: Edge | Connection,
): { source?: number; target?: number } {
  const src = nodeInfo(nodes, edge.source);
  const dst = nodeInfo(nodes, edge.target);
  const sp = src?.ports.outputs.find((p) => p.id === edge.sourceHandle);
  const dp = dst?.ports.inputs.find((p) => p.id === edge.targetHandle);
  return {
    source: sp && src ? portWidth(sp, src.params) : undefined,
    target: dp && dst ? portWidth(dp, dst.params) : undefined,
  };
}

/** Why a compose qubit map is invalid (mirrors dag.qubit_map_problem). */
export function qubitMapProblem(
  map: (number | null)[],
  source: number,
  target: number,
): string | null {
  if (map.length !== target)
    return `The map has ${map.length} entries but the target takes ${target} qubits.`;
  const used = map.filter((q): q is number => q !== null);
  const bad = used.find((q) => q < 0 || q >= source);
  if (bad !== undefined)
    return `Source qubit ${bad} does not exist (the source has ${source}).`;
  if (new Set(used).size !== used.length)
    return "A source qubit is mapped twice; qubits cannot be copied.";
  return null;
}

export function edgeClassOf(nodes: Node[], edge: Edge): EdgeClass | undefined {
  const src = nodeInfo(nodes, edge.source);
  const port = src?.ports.outputs.find((p) => p.id === edge.sourceHandle);
  if (!port) return undefined;
  const kind = portKind(port);
  return kind === "QReg"
    ? "coherent"
    : kind === "Oracle" || kind === "Unitary"
      ? "subroutine"
      : "classical";
}

/**
 * Same checks as the Build Factory's edge pass: kind compatibility, widths,
 * one connection per input, and no-cloning on live qubits. Qubits into qubits
 * of another width are allowed with `needsMap`: the qubit mapper opens.
 */
export function checkConnection(
  nodes: Node[],
  edges: Edge[],
  c: Connection | Edge,
): { ok: true; needsMap?: boolean } | { ok: false; reason: string } {
  const src = nodeInfo(nodes, c.source);
  const dst = nodeInfo(nodes, c.target);
  if (!src || !dst) return { ok: false, reason: "Unknown node." };
  if (c.source === c.target) {
    return { ok: false, reason: "A node cannot connect to itself." };
  }
  const sp = src.ports.outputs.find((p) => p.id === c.sourceHandle);
  const dp = dst.ports.inputs.find((p) => p.id === c.targetHandle);
  if (!sp || !dp) return { ok: false, reason: "Unknown port." };

  const sk = portKind(sp);
  const dk = portKind(dp);
  const verdict = compat(sk, dk);
  if (!verdict.ok) return verdict;

  let needsMap = false;
  if (SIZED.has(sk) && SIZED.has(dk)) {
    const ws = portWidth(sp, src.params);
    const wd = portWidth(dp, dst.params);
    const extras = "data" in c ? edgeExtras(c as Edge) : {};
    const ctrl = extras.modifiers?.ctrl ?? 0;
    if (sk === "QReg" && dk === "QReg" && dst.def.nodeType !== "measurement") {
      needsMap =
        ws !== undefined && wd !== undefined && ws !== wd && !extras.qubit_map;
    } else if (ws !== undefined && wd !== undefined && ws + ctrl !== wd) {
      return {
        ok: false,
        reason: `Width mismatch: ${sk}[${ws}]${ctrl ? ` with ctrl ${ctrl}` : ""} cannot connect to ${dk}[${wd}].`,
      };
    }
  }
  const others = edges.filter((e) => !("id" in c) || e.id !== c.id);
  if (
    others.some(
      (e) => e.target === c.target && e.targetHandle === c.targetHandle,
    )
  ) {
    return {
      ok: false,
      reason: `${dp.label} already has a connection; an input takes one.`,
    };
  }
  if (
    verdict.edge === "coherent" &&
    others.some(
      (e) =>
        e.source === c.source &&
        e.sourceHandle === c.sourceHandle &&
        edgeClassOf(nodes, e) === "coherent",
    )
  ) {
    return {
      ok: false,
      reason:
        "These qubits are already wired elsewhere; live qubits cannot be copied (no-cloning).",
    };
  }
  if (createsCycle(edges, c.source, c.target)) {
    return {
      ok: false,
      reason:
        "This connection would create a cycle. Use a Loop node for variational feedback.",
    };
  }
  return needsMap ? { ok: true, needsMap } : { ok: true };
}

function createsCycle(edges: Edge[], source: string, target: string): boolean {
  const stack = [target];
  const seen = new Set<string>();
  while (stack.length) {
    const v = stack.pop() as string;
    if (v === source) return true;
    if (seen.has(v)) continue;
    seen.add(v);
    for (const e of edges) if (e.source === v) stack.push(e.target);
  }
  return false;
}

/**
 * Drop edges whose handles no longer exist — e.g. after a circuit block loses
 * a θ symbol or a composite loses an exported port.
 */
export function pruneEdges(nodes: Node[], edges: Edge[]): Edge[] {
  const ports = new Map<string, { ins: Set<string>; outs: Set<string> }>();
  for (const n of nodes) {
    const data = n.data as FlowNodeData;
    const def = nodeDefinition(data.definition);
    if (!def) continue;
    const r = resolvePorts(def, data.params ?? {});
    ports.set(n.id, {
      ins: new Set(r.inputs.map((p) => p.id)),
      outs: new Set(r.outputs.map((p) => p.id)),
    });
  }
  const kept = edges.filter(
    (e) =>
      ports.get(e.source)?.outs.has(e.sourceHandle ?? "") &&
      ports.get(e.target)?.ins.has(e.targetHandle ?? ""),
  );
  return kept.length === edges.length ? edges : kept;
}

/**
 * Edges that no longer fit their ports (a port gone, another kind, another
 * width), with the reason. Derived from the graph, never stored, so fixing
 * the node or the edge clears it; nothing is deleted. (The Code view's port
 * check, drawn as errors on the canvas.)
 */
export function brokenEdges(level: {
  nodes: Node[];
  edges: Edge[];
}): Map<string, string> {
  const out = new Map<string, string>();
  for (const e of level.edges) {
    const verdict = checkConnection(level.nodes, level.edges, e);
    if (!verdict.ok) out.set(e.id, verdict.reason);
  }
  return out;
}

/** Whether a node still has this port (a handle the canvas can draw to). */
export function hasPort(
  nodes: Node[],
  nodeId: string,
  port: string | null | undefined,
  side: "inputs" | "outputs",
): boolean {
  const info = nodeInfo(nodes, nodeId);
  return !!info?.ports[side].some((p) => p.id === port);
}
