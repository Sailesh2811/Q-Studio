import type { FlowState } from "@/components/flow/studio-flow-canvas";
import { nodeDefinition } from "@/data/node-catalog";
import { defaultParams } from "@/data/qstudio-catalog";
import {
  compositeGraph,
  isComposite,
  toFlow,
  writeComposite,
} from "@/lib/composite";
import { nodeLabel, topoOrder } from "@/lib/notebook/cells";
import { brokenEdges, checkConnection, resolvePorts } from "@/lib/ports";
import type { FlowNodeData } from "@/types";
import type { Edge, Node } from "@xyflow/react";

export { brokenEdges };

/**
 * Edits the Code view makes, on the whole graph (any composite depth). Each
 * returns a new root state for the workspace's single `setFlow`, so Flow and
 * Code share one graph and one undo history.
 */

const split = (path: string) => {
  const parts = path.split("/");
  return { parents: parts.slice(0, -1), id: parts[parts.length - 1] };
};

/** Apply `edit` to the level (root or composite) at `parents`. */
function atLevel(
  root: FlowState,
  parents: string[],
  edit: (level: FlowState) => FlowState,
): FlowState {
  if (!parents.length) return edit(root);
  const [first, ...rest] = parents;
  const comp = root.nodes.find((n) => n.id === first);
  if (!comp || !isComposite(comp)) return root;
  const inner = toFlow(compositeGraph(comp));
  const next = atLevel(inner, rest, edit);
  return next === inner ? root : writeComposite(root, first, next);
}

/** The level holding the node at `path`, and that node. */
export function levelOf(
  root: FlowState,
  path: string,
): { level: FlowState; node: Node } | null {
  const { parents, id } = split(path);
  let level = root;
  for (const p of parents) {
    const comp = level.nodes.find((n) => n.id === p);
    if (!comp || !isComposite(comp)) return null;
    level = toFlow(compositeGraph(comp));
  }
  const node = level.nodes.find((n) => n.id === id);
  return node ? { level, node } : null;
}

/** New params for one node. Edges are kept even if they no longer fit. */
export function setNodeParams(
  root: FlowState,
  path: string,
  params: Record<string, unknown>,
): FlowState {
  const { parents, id } = split(path);
  return atLevel(root, parents, (level) => ({
    ...level,
    nodes: level.nodes.map((n) =>
      n.id === id ? { ...n, data: { ...(n.data as FlowNodeData), params } } : n,
    ),
  }));
}

/** Edges that go when the node at `path` is deleted. */
export function edgesOf(root: FlowState, path: string): Edge[] {
  const found = levelOf(root, path);
  if (!found) return [];
  const id = found.node.id;
  return found.level.edges.filter((e) => e.source === id || e.target === id);
}

export function deleteNode(root: FlowState, path: string): FlowState {
  const { parents, id } = split(path);
  return atLevel(root, parents, (level) => ({
    nodes: level.nodes.filter((n) => n.id !== id),
    edges: level.edges.filter((e) => e.source !== id && e.target !== id),
  }));
}

/**
 * A new, unconnected node at the level of `anchor` (or the root), placed in
 * free space to the right of the others at the anchor's height. It goes
 * right after the anchor in the node list, so its cell appears just below
 * the anchor's (or first, with no anchor).
 */
export function addNode(
  root: FlowState,
  definition: string,
  anchor: string | null,
  now = Date.now(),
  /** Params to start from (a saved library block), over the defaults. */
  params?: Record<string, unknown>,
): { state: FlowState; path: string } | null {
  const def = nodeDefinition(definition);
  if (!def) return null;
  const parents = anchor ? split(anchor).parents : [];
  const id = `${def.backendType}-${now.toString(36)}`;
  const state = atLevel(root, parents, (level) => {
    const at = anchor
      ? level.nodes.find((n) => n.id === split(anchor).id)
      : undefined;
    const right = level.nodes.reduce((x, n) => Math.max(x, n.position.x), -300);
    const node: Node = {
      id,
      type: "crystal",
      position: { x: right + 300, y: at?.position.y ?? 80 },
      data: {
        definition: def.id,
        params: { ...defaultParams(def), ...(params ?? {}) },
      },
    };
    const after = at ? level.nodes.indexOf(at) + 1 : 0;
    return {
      ...level,
      nodes: [
        ...level.nodes.slice(0, after),
        node,
        ...level.nodes.slice(after),
      ],
    };
  });
  return { state, path: [...parents, id].join("/") };
}

/** Broken edges at every level, keyed by edge id (ids are unique per level). */
export function allBrokenEdges(root: FlowState): Map<string, string> {
  const out = brokenEdges(root);
  for (const n of root.nodes) {
    if (!isComposite(n)) continue;
    for (const [k, v] of allBrokenEdges(toFlow(compositeGraph(n))))
      out.set(`${n.id}/${k}`, v);
  }
  return out;
}

/** Edges at `path`'s node that an edit broke (fit before, not after). */
export function newlyBroken(
  before: FlowState,
  after: FlowState,
  path: string,
): { edge: Edge; reason: string }[] {
  const was = levelOf(before, path);
  const now = levelOf(after, path);
  if (!was || !now) return [];
  const id = now.node.id;
  const old = brokenEdges(was.level);
  const fresh = brokenEdges(now.level);
  return now.level.edges
    .filter((e) => (e.source === id || e.target === id) && fresh.has(e.id))
    .filter((e) => !old.has(e.id))
    .map((edge) => ({ edge, reason: fresh.get(edge.id) as string }));
}

/**
 * Move a node's cell one place up or down among its level's cells. Only the
 * tie-break (node-list order) changes, so a move that dependency order
 * forbids is refused, with why.
 */
export function moveNode(
  root: FlowState,
  path: string,
  direction: -1 | 1,
): FlowState | { blocked: string } {
  const found = levelOf(root, path);
  if (!found) return { blocked: "No such cell." };
  const { level, node } = found;
  const order = topoOrder(level.nodes, level.edges);
  const i = order.indexOf(node.id);
  const j = i + direction;
  if (j < 0 || j >= order.length)
    return {
      blocked:
        direction < 0 ? "Already the first cell." : "Already the last cell.",
    };
  const other = level.nodes.find((n) => n.id === order[j]) as Node;
  const linked = level.edges.find(
    (e) =>
      (e.source === other.id && e.target === node.id) ||
      (e.source === node.id && e.target === other.id),
  );
  if (linked) {
    const name = nodeLabel(other);
    return {
      blocked:
        linked.source === other.id
          ? `Runs after ${name}, which feeds it.`
          : `Runs before ${name}, which it feeds.`,
    };
  }
  const without = level.nodes.filter((n) => n.id !== node.id);
  const at = without.indexOf(other) + (direction < 0 ? 0 : 1);
  const nodes = [...without.slice(0, at), node, ...without.slice(at)];
  if (topoOrder(nodes, level.edges).indexOf(node.id) !== j)
    return { blocked: "Its place follows from its connections." };
  const { parents } = split(path);
  return atLevel(root, parents, (l) => ({ ...l, nodes }));
}

/** A graph fragment to insert (a snippet): node types, params and the edges between them. */
export type Fragment = {
  nodes: { id: string; type: string; params: Record<string, unknown> }[];
  edges: {
    source: string;
    sourcePort: string;
    target: string;
    targetPort: string;
  }[];
  attach?: {
    input?: { node: string; port: string };
    output?: { node: string; port: string };
  };
};

/**
 * Insert a fragment as real nodes and edges at the level of `anchor`, after
 * it, wiring the anchor's first fitting output into the fragment's input when
 * the ports fit. Every edge goes through the canvas's connection check; one
 * that doesn't fit is skipped and reported, never forced.
 */
export function insertFragment(
  root: FlowState,
  fragment: Fragment,
  anchor: string | null,
  now = Date.now(),
): { state: FlowState; paths: string[]; skipped: string[] } {
  const parents = anchor ? split(anchor).parents : [];
  const ids = new Map<string, string>();
  const skipped: string[] = [];
  const paths: string[] = [];
  const state = atLevel(root, parents, (level) => {
    const at = anchor
      ? level.nodes.find((n) => n.id === split(anchor).id)
      : undefined;
    let x = level.nodes.reduce((m, n) => Math.max(m, n.position.x), -300);
    const added: Node[] = [];
    fragment.nodes.forEach((f, i) => {
      const def = nodeDefinition(`qs.${f.type}`);
      if (!def) {
        skipped.push(`${f.id}: this Studio has no ${f.type} node`);
        return;
      }
      x += 300;
      const id = `${def.backendType}-${(now + i).toString(36)}`;
      ids.set(f.id, id);
      added.push({
        id,
        type: "crystal",
        position: { x, y: at?.position.y ?? 80 },
        data: {
          definition: def.id,
          params: { ...defaultParams(def), ...structuredClone(f.params) },
        },
      });
      paths.push([...parents, id].join("/"));
    });
    const after = at ? level.nodes.indexOf(at) + 1 : level.nodes.length;
    const nodes = [
      ...level.nodes.slice(0, after),
      ...added,
      ...level.nodes.slice(after),
    ];
    let edges = [...level.edges];
    const connect = (
      source: string,
      sourceHandle: string,
      target: string,
      targetHandle: string,
    ): boolean => {
      const edge: Edge = {
        id: `${source}.${sourceHandle}->${target}.${targetHandle}`,
        source,
        sourceHandle,
        target,
        targetHandle,
      };
      const verdict = checkConnection(nodes, edges, edge);
      if (!verdict.ok) return false;
      edges = [...edges, edge];
      return true;
    };
    for (const e of fragment.edges) {
      const s = ids.get(e.source);
      const t = ids.get(e.target);
      if (!s || !t || !connect(s, e.sourcePort, t, e.targetPort))
        skipped.push(
          `${e.source}.${e.sourcePort} → ${e.target}.${e.targetPort}`,
        );
    }
    // Wire the selected cell into the fragment, when one of its outputs fits.
    const input = fragment.attach?.input;
    const target = input ? ids.get(input.node) : undefined;
    if (at && input && target) {
      const def = nodeDefinition((at.data as FlowNodeData).definition);
      const outs = def
        ? resolvePorts(def, (at.data as FlowNodeData).params ?? {}).outputs
        : [];
      outs.some((o) => connect(at.id, o.id, target, input.port));
    }
    return { nodes, edges };
  });
  return { state, paths, skipped };
}
