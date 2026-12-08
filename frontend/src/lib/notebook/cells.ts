import type { FlowState } from "@/components/flow/studio-flow-canvas";
import { nodeDefinition } from "@/data/node-catalog";
import { compositeGraph, isComposite, toFlow } from "@/lib/composite";
import { edgeKindOf, portWidth, resolvePorts } from "@/lib/ports";
import type { EdgeKind, FlowNodeData, NotebookText } from "@/types";
import type { Edge, Node } from "@xyflow/react";

/**
 * The Code view's cells, derived from the graph every render; the notebook
 * keeps no copy of it.
 *
 * Each level of the graph (the root, and each composite's inner graph) is
 * one list of cells in topological order of its edges. Nodes with no order
 * between them keep their order in the graph's node list, which is creation
 * order and survives save and reload, so cells never jump around. A
 * composite is a section holding its inner cells. Text cells sit after the
 * node they were added below (or first, when `after` is null).
 *
 * Connections are never code: each node cell lists its edges, which the
 * compiler wires from the graph exactly as it does for the canvas.
 */

export type Connection = {
  edgeId: string;
  direction: "in" | "out";
  kind: EdgeKind;
  /** This node's port (its label) and id. */
  port: string;
  portId: string;
  width?: number;
  /** The node at the other end, as a cell path ("a/b"); for a composite's
   *  boundary, the composite itself. */
  peerPath: string;
  peerLabel: string;
  peerPort: string;
  /** A composite's exported port, crossing into or out of the section. */
  boundary?: boolean;
  invalid?: boolean;
};

type Base = {
  /** Composite ids then the node id: "c1/n2". Unique in the notebook. */
  path: string;
  id: string;
  depth: number;
};

export type NodeCell = Base & {
  kind: "node";
  node: Node;
  type: string;
  label: string;
  inputs: Connection[];
  outputs: Connection[];
};

export type SectionCell = Base & {
  kind: "section";
  node: Node;
  label: string;
  inputs: Connection[];
  outputs: Connection[];
  children: Cell[];
};

export type TextCellItem = Base & { kind: "text"; markdown: string };

export type Cell = NodeCell | SectionCell | TextCellItem;

export function nodeLabel(node: Node): string {
  const data = node.data as FlowNodeData;
  const custom = data.params?.label;
  if (typeof custom === "string" && custom.trim()) return custom;
  return nodeDefinition(data.definition)?.label ?? node.id;
}

export function nodeType(node: Node): string {
  const data = node.data as FlowNodeData;
  return nodeDefinition(data.definition)?.backendType ?? data.definition;
}

/** Node ids of one level in topological order; ties by node-list order. */
export function topoOrder(nodes: Node[], edges: Edge[]): string[] {
  const index = new Map(nodes.map((n, i) => [n.id, i]));
  const indegree = new Map(nodes.map((n) => [n.id, 0]));
  const next = new Map<string, string[]>();
  for (const e of edges) {
    if (!index.has(e.source) || !index.has(e.target) || e.source === e.target)
      continue;
    indegree.set(e.target, (indegree.get(e.target) ?? 0) + 1);
    next.set(e.source, [...(next.get(e.source) ?? []), e.target]);
  }
  const byIndex = (a: string, b: string) =>
    (index.get(a) ?? 0) - (index.get(b) ?? 0);
  const ready = nodes.filter((n) => indegree.get(n.id) === 0).map((n) => n.id);
  const out: string[] = [];
  while (ready.length) {
    ready.sort(byIndex);
    const id = ready.shift() as string;
    out.push(id);
    for (const t of next.get(id) ?? []) {
      const d = (indegree.get(t) ?? 0) - 1;
      indegree.set(t, d);
      if (d === 0) ready.push(t);
    }
  }
  // A cycle is a build error shown elsewhere; its nodes still get cells.
  if (out.length < nodes.length) {
    const placed = new Set(out);
    out.push(...nodes.map((n) => n.id).filter((id) => !placed.has(id)));
  }
  return out;
}

const join = (prefix: string, id: string) => (prefix ? `${prefix}/${id}` : id);

function connections(
  level: FlowState,
  node: Node,
  prefix: string,
  invalid: ReadonlySet<string>,
): { inputs: Connection[]; outputs: Connection[] } {
  const byId = new Map(level.nodes.map((n) => [n.id, n]));
  const portsOf = (n: Node) => {
    const data = n.data as FlowNodeData;
    const def = nodeDefinition(data.definition);
    return def
      ? { ports: resolvePorts(def, data.params ?? {}), params: data.params }
      : undefined;
  };
  const label = (n: Node, side: "inputs" | "outputs", id: string) =>
    portsOf(n)?.ports[side].find((p) => p.id === id)?.label ?? id;
  const width = (n: Node, side: "inputs" | "outputs", id: string) => {
    const info = portsOf(n);
    const port = info?.ports[side].find((p) => p.id === id);
    return port ? portWidth(port, info?.params ?? {}) : undefined;
  };
  const inputs: Connection[] = [];
  const outputs: Connection[] = [];
  for (const e of level.edges) {
    const kind = edgeKindOf(level.nodes, e) ?? "dataflow";
    if (e.target === node.id) {
      const peer = byId.get(e.source);
      inputs.push({
        edgeId: e.id,
        direction: "in",
        kind,
        port: label(node, "inputs", e.targetHandle ?? ""),
        portId: e.targetHandle ?? "",
        width: width(node, "inputs", e.targetHandle ?? ""),
        peerPath: join(prefix, e.source),
        peerLabel: peer ? nodeLabel(peer) : e.source,
        peerPort: peer
          ? label(peer, "outputs", e.sourceHandle ?? "")
          : (e.sourceHandle ?? ""),
        ...(invalid.has(join(prefix, e.id)) ? { invalid: true } : {}),
      });
    }
    if (e.source === node.id) {
      const peer = byId.get(e.target);
      outputs.push({
        edgeId: e.id,
        direction: "out",
        kind,
        port: label(node, "outputs", e.sourceHandle ?? ""),
        portId: e.sourceHandle ?? "",
        width: width(node, "outputs", e.sourceHandle ?? ""),
        peerPath: join(prefix, e.target),
        peerLabel: peer ? nodeLabel(peer) : e.target,
        peerPort: peer
          ? label(peer, "inputs", e.targetHandle ?? "")
          : (e.targetHandle ?? ""),
        ...(invalid.has(join(prefix, e.id)) ? { invalid: true } : {}),
      });
    }
  }
  return { inputs, outputs };
}

/** Composite exports bound to an inner node, as connections to the section. */
function boundary(
  composite: Node | undefined,
  compositePath: string,
  inner: Node,
): { inputs: Connection[]; outputs: Connection[] } {
  if (!composite) return { inputs: [], outputs: [] };
  const g = compositeGraph(composite);
  const name = nodeLabel(composite);
  const conn = (
    spec: (typeof g.inputs)[number],
    direction: "in" | "out",
    port: string,
  ): Connection => ({
    edgeId: `${compositePath}:${direction}:${spec.name}`,
    direction,
    kind:
      spec.kind === "QReg"
        ? "compose"
        : spec.kind === "Oracle" || spec.kind === "Unitary"
          ? "invoke"
          : "dataflow",
    port,
    portId: port,
    ...(spec.arity !== undefined ? { width: spec.arity } : {}),
    peerPath: compositePath,
    peerLabel: name,
    peerPort: spec.name,
    boundary: true,
  });
  return {
    inputs: g.inputs
      .filter((s) => s.to?.[0] === inner.id)
      .map((s) => conn(s, "in", s.to?.[1] ?? "")),
    outputs: g.outputs
      .filter((s) => s.from?.[0] === inner.id)
      .map((s) => conn(s, "out", s.from?.[1] ?? "")),
  };
}

function level(
  state: FlowState,
  prefix: string,
  depth: number,
  invalid: ReadonlySet<string>,
  composite?: Node,
): Cell[] {
  const byId = new Map(state.nodes.map((n) => [n.id, n]));
  return topoOrder(state.nodes, state.edges).map((id): Cell => {
    const node = byId.get(id) as Node;
    const path = join(prefix, id);
    const own = connections(state, node, prefix, invalid);
    const edge = boundary(composite, prefix, node);
    const inputs = [...edge.inputs, ...own.inputs];
    const outputs = [...own.outputs, ...edge.outputs];
    if (isComposite(node)) {
      const inner = toFlow(compositeGraph(node));
      return {
        kind: "section",
        path,
        id,
        depth,
        node,
        label: nodeLabel(node),
        inputs,
        outputs,
        children: level(inner, path, depth + 1, invalid, node),
      };
    }
    return {
      kind: "node",
      path,
      id,
      depth,
      node,
      type: nodeType(node),
      label: nodeLabel(node),
      inputs,
      outputs,
    };
  });
}

/** Text cells placed after their anchor, at the anchor's level. */
function placeText(cells: Cell[], text: NotebookText[]): Cell[] {
  if (!text.length) return cells;
  const known = new Set<string>();
  const walk = (list: Cell[]) => {
    for (const c of list) {
      known.add(c.path);
      if (c.kind === "section") walk(c.children);
    }
  };
  walk(cells);
  const after = new Map<string | null, NotebookText[]>();
  for (const t of text) {
    // An anchor that was deleted: the note moves to the top, never lost.
    const key = t.after && known.has(t.after) ? t.after : null;
    after.set(key, [...(after.get(key) ?? []), t]);
  }
  const textCells = (anchor: string | null, depth: number): Cell[] =>
    (after.get(anchor) ?? []).map((t) => ({
      kind: "text",
      path: `text:${t.id}`,
      id: t.id,
      depth,
      markdown: t.markdown,
    }));
  const insert = (list: Cell[]): Cell[] =>
    list.flatMap((c) => {
      const inner: Cell =
        c.kind === "section" ? { ...c, children: insert(c.children) } : c;
      return [inner, ...textCells(c.path, c.depth)];
    });
  return [...textCells(null, 0), ...insert(cells)];
}

/** `invalid`: edge ids that no longer fit, prefixed by their composite path
 *  ("c1/a.out->b.in"), as `allBrokenEdges` returns them. */
export function notebookCells(
  state: FlowState,
  text: NotebookText[] = [],
  invalid: ReadonlySet<string> = new Set(),
): Cell[] {
  return placeText(level(state, "", 0, invalid), text);
}

/** Every cell, depth-first, in reading order (sections before their cells). */
export function flatCells(cells: Cell[]): Cell[] {
  return cells.flatMap((c) =>
    c.kind === "section" ? [c, ...flatCells(c.children)] : [c],
  );
}
