import type { FlowState } from "@/components/flow/studio-flow-canvas";
import type { RunEvent, RunRecord } from "@/lib/api/client";
import { compositeGraph, isComposite, toFlow } from "@/lib/composite";
import type { FlowNodeData } from "@/types";
import type { Node } from "@xyflow/react";

/**
 * What a notebook run means for each cell. Pure: the notebook feeds it the
 * graph, the run's events and its record.
 *
 * Dependencies are by path over the whole graph: a node depends on what
 * feeds it at its level; a node inside a composite also depends on what feeds
 * the composite (through the exported port it is bound to); a composite's
 * own content includes its inner graph, so an inner edit changes it too.
 */

const join = (prefix: string, id: string) => (prefix ? `${prefix}/${id}` : id);

function content(node: Node): string {
  const data = node.data as FlowNodeData;
  return JSON.stringify([
    data.definition,
    data.params ?? {},
    data.compile ?? null,
  ]);
}

/** Direct dependencies of every node path (sections included). */
export function dependencies(root: FlowState): Map<string, Set<string>> {
  const deps = new Map<string, Set<string>>();
  const visit = (
    level: FlowState,
    prefix: string,
    outer: Set<string>,
    bound: Set<string>,
  ) => {
    for (const n of level.nodes) {
      const own = new Set<string>(bound.has(n.id) ? outer : []);
      for (const e of level.edges)
        if (e.target === n.id) own.add(join(prefix, e.source));
      deps.set(join(prefix, n.id), own);
    }
    for (const n of level.nodes) {
      if (!isComposite(n)) continue;
      const g = compositeGraph(n);
      const path = join(prefix, n.id);
      const into = new Set(
        g.inputs.map((i) => i.to?.[0]).filter((x): x is string => !!x),
      );
      visit(toFlow(g), path, deps.get(path) ?? new Set(), into);
    }
  };
  visit(root, "", new Set(), new Set());
  return deps;
}

/** Every path that `paths` depend on, directly or not (including themselves). */
export function upstream(
  deps: Map<string, Set<string>>,
  paths: Iterable<string>,
): Set<string> {
  const out = new Set<string>();
  const stack = [...paths];
  while (stack.length) {
    const p = stack.pop() as string;
    if (out.has(p)) continue;
    out.add(p);
    for (const d of deps.get(p) ?? []) stack.push(d);
  }
  return out;
}

/** 32-bit FNV-1a, as hex: keys stay short however big the params are. */
function fnv(text: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(16).padStart(8, "0");
}

/**
 * A key per node path that changes when the node, anything upstream of it,
 * or the edges into it change: a cell whose key differs from the one it ran
 * with is stale.
 */
export function contentKeys(root: FlowState): Map<string, string> {
  const deps = dependencies(root);
  const own = new Map<string, string>();
  const collect = (level: FlowState, prefix: string) => {
    for (const n of level.nodes) {
      own.set(join(prefix, n.id), content(n));
      if (isComposite(n))
        collect(toFlow(compositeGraph(n)), join(prefix, n.id));
    }
  };
  collect(root, "");
  const keys = new Map<string, string>();
  const keyOf = (path: string, seen: Set<string>): string => {
    const done = keys.get(path);
    if (done) return done;
    if (seen.has(path)) return "cycle";
    seen.add(path);
    const parts = [
      own.get(path) ?? "",
      ...[...(deps.get(path) ?? [])]
        .sort()
        .map((d) => `${d}=${keyOf(d, seen)}`),
    ];
    const key = fnv(parts.join("|"));
    keys.set(path, key);
    return key;
  };
  for (const path of own.keys()) keyOf(path, new Set());
  return keys;
}

/** Node paths whose stage ran (or was reused) in this run, and what they need. */
export function executedPaths(
  events: readonly RunEvent[],
  deps: Map<string, Set<string>>,
): Set<string> {
  const ran = new Set<string>();
  for (const e of events)
    if (e.type === "stage_start") for (const n of e.nodes ?? []) ran.add(n);
  // A node used as a gate inside another's stage (an oracle) ran with it.
  return upstream(deps, ran);
}

export type CellOutput = {
  port: string;
  value: unknown;
  stage: string;
  cached: boolean;
};

/** Each node's outputs in a finished run: stage outputs are keyed "<path>.<port>". */
export function outputsByNode(
  record: RunRecord | null,
): Map<string, CellOutput[]> {
  const out = new Map<string, CellOutput[]>();
  for (const stage of record?.result?.stages ?? []) {
    for (const [key, value] of Object.entries(stage.outputs ?? {})) {
      const dot = key.lastIndexOf(".");
      const node = key.slice(0, dot);
      const port = key.slice(dot + 1);
      const list = out.get(node) ?? [];
      list.push({
        port,
        value,
        stage: stage.id,
        cached: !!(stage as { cached?: boolean }).cached,
      });
      out.set(node, list);
    }
  }
  return out;
}

/** Log lines and errors of the stages a node ran in. */
export function stageMessages(
  events: readonly RunEvent[],
  stages: Set<string>,
): RunEvent[] {
  return events.filter(
    (e) =>
      e.stage &&
      stages.has(e.stage) &&
      (e.type === "log" ||
        e.type === "error" ||
        e.type === "warning" ||
        e.type === "engine_fallback" ||
        e.type === "cache_hit"),
  );
}

/** The stage a node ran in (its own stage, or the one that used it as a gate). */
export function stageOf(
  events: readonly RunEvent[],
  path: string,
  deps: Map<string, Set<string>>,
): string | undefined {
  const starts = events.filter((e) => e.type === "stage_start" && e.stage);
  const own = starts.find((e) => e.nodes?.includes(path));
  if (own) return own.stage;
  // Used inside a later node's stage: the first stage holding a node that depends on it.
  return starts.find((e) => e.nodes?.some((n) => upstream(deps, [n]).has(path)))
    ?.stage;
}

/**
 * What to show under a cell: its node's own outputs, or, when it has none
 * (Grover feeding a Measure), what the other nodes of its stage produced.
 */
export function cellOutputs(
  byNode: Map<string, CellOutput[]>,
  stage: string | undefined,
  path: string,
): { outputs: CellOutput[]; from?: string } {
  const own = byNode.get(path) ?? [];
  if (own.length || !stage) return { outputs: own };
  const mates = [...byNode.entries()].filter(([, list]) =>
    list.some((o) => o.stage === stage),
  );
  if (!mates.length) return { outputs: [] };
  return {
    outputs: mates.flatMap(([, list]) => list.filter((o) => o.stage === stage)),
    from: mates.map(([n]) => n).join(", "),
  };
}
