import type { FlowState } from "@/components/flow/studio-flow-canvas";
import { nodeDefinition } from "@/data/node-catalog";
import { qsId } from "@/data/qstudio-catalog";
import { pruneEdges } from "@/lib/ports";
import { type QStudioGraph, toQStudioGraph } from "@/lib/qstudio-graph";
import type {
  CompileChoice,
  EdgeModifiers,
  FlowEdgeData,
  FlowNodeData,
  NotebookText,
  ProjectEntry,
  Workflow,
} from "@/types";
import type { Edge, Node } from "@xyflow/react";

/**
 * Saving and opening workflows.
 *
 * A saved workflow is the backend's `qstudio-graph/v0.3` plus the canvas
 * layout, so the same file can be POSTed to the API as-is:
 *
 *   { format: "qstudio-workflow/v1", name, description, savedAt,
 *     graph: <qstudio-graph/v0.3>, layout: { nodeId: {x, y} } }
 *
 * Composite inner positions already live inside `params.graph`. A bare
 * `qstudio-graph` document (v0.2, or v0.1 from older builds) opens too, laid
 * out on a grid. Edge modifiers and qubit maps are kept.
 *
 * Everything here is pure (storage is passed in), so it is unit-tested.
 */

export const WORKFLOW_FORMAT = "qstudio-workflow/v1";
const STORE_FORMAT = "qstudio-store/v1";

type Point = { x: number; y: number };

export type WorkflowDoc = {
  format: typeof WORKFLOW_FORMAT;
  name: string;
  description: string;
  savedAt: string;
  graph: QStudioGraph;
  layout: Record<string, Point>;
  /** The Code view's Text cells: beside the graph, so never compiled. */
  notebook?: { text: NotebookText[] };
};

export class WorkflowFileError extends Error {}

export function toWorkflowDoc(
  state: FlowState,
  name: string,
  description = "",
  now = new Date(),
  compile?: CompileChoice,
  text?: NotebookText[],
): WorkflowDoc {
  const layout: Record<string, Point> = {};
  for (const node of state.nodes) {
    layout[node.id] = {
      x: Math.round(node.position.x),
      y: Math.round(node.position.y),
    };
  }
  return {
    format: WORKFLOW_FORMAT,
    name,
    description,
    savedAt: now.toISOString(),
    graph: toQStudioGraph(state.nodes, state.edges, name, undefined, compile),
    layout,
    ...(text?.length ? { notebook: { text } } : {}),
  };
}

/** Text cells from a document, keeping only well-formed ones. */
function notebookText(raw: unknown): NotebookText[] {
  if (!isObject(raw) || !Array.isArray(raw.text)) return [];
  return raw.text.filter(
    (t: unknown): t is NotebookText =>
      isObject(t) &&
      typeof t.id === "string" &&
      typeof t.markdown === "string" &&
      (t.after === null || typeof t.after === "string"),
  );
}

const isObject = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

const isGraphSchema = (v: unknown) =>
  v === "qstudio-graph/v0.3" ||
  v === "qstudio-graph/v0.2" ||
  v === "qstudio-graph/v0.1";

const isCompileChoice = (v: unknown): v is CompileChoice =>
  isObject(v) && typeof v.compiler === "string";

/** Catalogue id for a graph node type, if this Studio has that node. */
function definitionFor(type: string): string | undefined {
  return nodeDefinition(qsId(type)) ? qsId(type) : undefined;
}

export type ParsedWorkflow = {
  name: string;
  description: string;
  state: FlowState;
  /** Edges dropped because their ports no longer exist on the node. */
  droppedEdges: number;
  /** The graph's compile choice, if it has one. */
  compile?: CompileChoice;
  /** The Code view's Text cells saved with it. */
  text: NotebookText[];
};

/** Validate a document (envelope or bare graph) and rebuild canvas state. */
/**
 * `prune: false` keeps edges whose ports are gone (the browser's own autosave:
 * the Code view marks them invalid and nothing is silently deleted). Opening
 * a file prunes them and reports how many.
 */
export function fromWorkflowDoc(
  raw: unknown,
  { prune = true }: { prune?: boolean } = {},
): ParsedWorkflow {
  if (!isObject(raw)) throw new WorkflowFileError("Not a JSON object.");
  let graph: unknown;
  let layout: Record<string, unknown> = {};
  let name: string;
  let description = "";
  if (raw.format === WORKFLOW_FORMAT) {
    graph = raw.graph;
    if (isObject(raw.layout)) layout = raw.layout;
    name = typeof raw.name === "string" ? raw.name : "";
    if (typeof raw.description === "string") description = raw.description;
  } else if (isGraphSchema(raw.schema)) {
    graph = raw;
    name = typeof raw.name === "string" ? raw.name : "";
  } else {
    throw new WorkflowFileError(
      `Unknown format: expected "${WORKFLOW_FORMAT}" or a qstudio-graph document.`,
    );
  }
  if (!isObject(graph) || !isGraphSchema(graph.schema))
    throw new WorkflowFileError(
      "The graph is not qstudio-graph/v0.3 (or v0.2, v0.1).",
    );
  if (!Array.isArray(graph.nodes) || !Array.isArray(graph.edges))
    throw new WorkflowFileError("The graph needs `nodes` and `edges` arrays.");

  const ids = new Set<string>();
  const nodes: Node[] = graph.nodes.map((n: unknown, i: number) => {
    if (!isObject(n) || typeof n.id !== "string" || typeof n.type !== "string")
      throw new WorkflowFileError(`Node ${i} needs a string id and type.`);
    if (ids.has(n.id))
      throw new WorkflowFileError(`Duplicate node id "${n.id}".`);
    ids.add(n.id);
    const definition = definitionFor(n.type);
    if (!definition)
      throw new WorkflowFileError(
        `Node "${n.id}" has unknown type "${n.type}". This Studio does not have that node.`,
      );
    if (n.params !== undefined && !isObject(n.params))
      throw new WorkflowFileError(`Node "${n.id}" params must be an object.`);
    const pos = layout[n.id];
    const position =
      isObject(pos) && typeof pos.x === "number" && typeof pos.y === "number"
        ? { x: pos.x, y: pos.y }
        : { x: 80 + (i % 4) * 280, y: 80 + Math.floor(i / 4) * 200 };
    const data: FlowNodeData = { definition };
    if (n.params !== undefined) data.params = structuredClone(n.params);
    if (isCompileChoice(n.compile)) data.compile = structuredClone(n.compile);
    return { id: n.id, type: "crystal", position, data };
  });

  const edges: Edge[] = graph.edges.map((e: unknown, i: number) => {
    if (
      !isObject(e) ||
      typeof e.source !== "string" ||
      typeof e.target !== "string" ||
      typeof e.sourcePort !== "string" ||
      typeof e.targetPort !== "string"
    )
      throw new WorkflowFileError(
        `Edge ${i} needs source, sourcePort, target and targetPort.`,
      );
    for (const end of [e.source, e.target])
      if (!ids.has(end))
        throw new WorkflowFileError(
          `Edge ${i} refers to missing node "${end}".`,
        );
    const edge: Edge = {
      id:
        typeof e.id === "string"
          ? e.id
          : `${e.source}.${e.sourcePort}->${e.target}.${e.targetPort}`,
      source: e.source,
      sourceHandle: e.sourcePort,
      target: e.target,
      targetHandle: e.targetPort,
    };
    // Modifiers and qubit maps are passed through; the Build Factory checks them.
    const data: FlowEdgeData = {};
    if (isObject(e.modifiers)) data.modifiers = e.modifiers as EdgeModifiers;
    if (Array.isArray(e.qubit_map))
      data.qubit_map = e.qubit_map as (number | null)[];
    return Object.keys(data).length ? { ...edge, data } : edge;
  });

  const kept = prune ? pruneEdges(nodes, edges) : edges;
  return {
    name,
    description,
    state: { nodes, edges: kept },
    droppedEdges: edges.length - kept.length,
    text: raw.format === WORKFLOW_FORMAT ? notebookText(raw.notebook) : [],
    ...(isCompileChoice(graph.compile)
      ? { compile: structuredClone(graph.compile) }
      : {}),
  };
}

export function parseWorkflowFile(text: string): ParsedWorkflow {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    throw new WorkflowFileError("The file is not valid JSON.");
  }
  return fromWorkflowDoc(raw);
}

/** A file name for a workflow: lower-case, dash-separated. */
export function fileNameFor(name: string): string {
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return `${slug || "workflow"}.qstudio.json`;
}

/* ---- Autosave -------------------------------------------------------- */

/**
 * What the browser keeps, per project: the workflow list, and the graph of
 * every workflow that was edited or created. (Before projects moved to the
 * platform; read once by the legacy import.)
 * Projects are listed under PROJECTS_KEY; each one's session lives under
 * sessionKey(id). Everything is local to this browser.
 */
export type StoredSession = {
  workflows: Workflow[];
  docs: Record<string, WorkflowDoc>;
  /** Shipped example ids this project has already been offered. */
  examples?: string[];
};

export const PROJECTS_KEY = "qstudio.projects.v1";
/** Each signed-in account keeps its own project list in this browser. */
export const projectsKey = (owner?: string | null) =>
  owner && owner !== "local" ? `${PROJECTS_KEY}:${owner}` : PROJECTS_KEY;
export const sessionKey = (projectId: string) =>
  `qstudio.project.${projectId}.v1`;
/** The single-project key the first Save/Load build wrote. */
export const LEGACY_SESSION_KEY = "qstudio.workflows.v1";

type StorageLike = Pick<Storage, "getItem" | "setItem">;

function readJson(storage: StorageLike | undefined, key: string): unknown {
  try {
    const text = storage?.getItem(key);
    return text ? JSON.parse(text) : null;
  } catch {
    // Corrupt or blocked storage reads as empty.
    return null;
  }
}

/** Returns false when the browser refused the write (quota, private mode). */
function writeJson(
  storage: StorageLike | undefined,
  key: string,
  value: unknown,
): boolean {
  try {
    if (!storage) return false;
    storage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

export function loadSession(
  storage: StorageLike | undefined,
  projectId: string,
): StoredSession | null {
  const raw = readJson(storage, sessionKey(projectId));
  if (
    !isObject(raw) ||
    raw.format !== STORE_FORMAT ||
    !Array.isArray(raw.workflows) ||
    !isObject(raw.docs)
  )
    return null;
  const workflows = raw.workflows.filter(
    (w: unknown): w is Workflow =>
      isObject(w) && typeof w.id === "string" && typeof w.name === "string",
  );
  const examples = Array.isArray(raw.examples)
    ? raw.examples.filter((id: unknown): id is string => typeof id === "string")
    : undefined;
  return {
    workflows,
    docs: raw.docs as Record<string, WorkflowDoc>,
    ...(examples ? { examples } : {}),
  };
}

export function saveSession(
  storage: StorageLike | undefined,
  projectId: string,
  session: StoredSession,
): boolean {
  return writeJson(storage, sessionKey(projectId), {
    format: STORE_FORMAT,
    ...session,
  });
}

/**
 * Projects in this browser, most recent first. A session saved by the
 * single-project build is adopted once as "My project".
 */
export function loadProjects(
  storage: StorageLike | undefined,
  now = new Date(),
  owner?: string | null,
): ProjectEntry[] {
  const key = projectsKey(owner);
  const raw = readJson(storage, key);
  if (Array.isArray(raw)) {
    return raw
      .filter(
        (p: unknown): p is ProjectEntry =>
          isObject(p) &&
          typeof p.id === "string" &&
          typeof p.name === "string" &&
          typeof p.updatedAt === "string",
      )
      .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  }
  const legacy =
    key === PROJECTS_KEY ? readJson(storage, LEGACY_SESSION_KEY) : null;
  if (isObject(legacy) && legacy.format === STORE_FORMAT) {
    const project = {
      id: "default",
      name: "My project",
      updatedAt: now.toISOString(),
    };
    if (
      writeJson(storage, sessionKey(project.id), legacy) &&
      writeJson(storage, PROJECTS_KEY, [project])
    )
      return [project];
  }
  return [];
}

/** Insert or update one project entry. */
export function saveProject(
  storage: StorageLike | undefined,
  project: ProjectEntry,
  owner?: string | null,
): boolean {
  const others = loadProjects(storage, new Date(), owner).filter(
    (p) => p.id !== project.id,
  );
  return writeJson(storage, projectsKey(owner), [project, ...others]);
}

export function browserStorage(): Storage | undefined {
  try {
    return window.localStorage;
  } catch {
    return undefined;
  }
}
