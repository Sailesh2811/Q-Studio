import type { LucideIcon } from "lucide-react";

/** welcome → name a new project → workspace. */
export type StudioState = "welcome" | "name" | "workspace";

/**
 * What the left panel is showing: the workflow-first project navigator (the
 * front door), the node library, the project's files, or the workspace's datasets.
 */
export type PanelId =
  | "explorer"
  | "components"
  | "files"
  | "datasets"
  | "extensions";

/** The right panel's views: about the open workflow, whatever step it is on. */
export type RightPanelId = "inspector" | "artifacts" | "runs" | "checks";

/** A project on the platform (`/v1/projects`). */
export type ProjectEntry = {
  id: string;
  name: string;
  /** ISO time of the last change to the project or any of its workflows. */
  updatedAt: string;
  /** How many workflows it has (not counting the Trash), when known. */
  workflows?: number;
};

/** A node in the project explorer. Folders may be empty. */
export type TreeNode = {
  /** Full path; also the tab id when opened. */
  id: string;
  name: string;
  kind: "file" | "folder";
  children?: TreeNode[];
};

/**
 * What a tab is showing. The shell routes on this rather than sniffing the id
 * for a file extension — a workflow is a product object, not a path.
 */
export type TabKind = "file" | "workflow" | "component" | "page";

export type StudioTab = {
  /** File path, workflow id, or component id depending on `kind`. */
  id: string;
  label: string;
  kind: TabKind;
  /** One strip: every tab is group 0 (a second group was tried and dropped). */
  group: 0 | 1;
  /** Preview tabs render italic and are replaced by the next preview open. */
  preview?: boolean;
};

/** Syntax token kinds, matching the `code-*` colours in the Tailwind config. */
export type TokenKind =
  | "keyword"
  | "string"
  | "number"
  | "fn"
  | "type"
  | "comment"
  | "ident"
  | "punct";

export type Token = { t: string; k: TokenKind };
/** One rendered source line: a list of coloured spans. */
export type CodeLine = Token[];

/* ---- Node builder ------------------------------------------------------ */

/** Port data types. Each maps to a `port-*` colour in the Tailwind config. */
export type PortType =
  | "qubits"
  | "params"
  | "operator"
  | "classical"
  | "result"
  | "any";

export type NodeCategory =
  | "input"
  | "circuit"
  | "operator"
  | "compute"
  | "classical"
  | "output"
  | "verify";

/**
 * Executable port kinds (qstudio node model). Each belongs to one `PortType`
 * colour family: QReg → qubits, Oracle/Unitary → operator, Params → params,
 * Bitstrings/Counts/Table → classical, Model → params, Expectation/Values →
 * result, Any → any. A Table is a dataset's splits, passed by reference.
 */
export type PortKind =
  | "QReg"
  | "Oracle"
  | "Unitary"
  | "Params"
  | "Bitstrings"
  | "Counts"
  | "Expectation"
  | "Values"
  | "Table"
  | "Model"
  | "Any";

export type NodePort = {
  id: string;
  label: string;
  type: PortType;
  /** Executable port kind; `type` is its colour family. */
  kind?: PortKind;
  /** Width: a number, or the name of the node param that sets it. */
  arity?: number | string;
  optional?: boolean;
  /** Operator inputs that act as algorithm slots (oracle, diffuser, ...). */
  slot?: boolean;
};

/** JSON Schema subset used by executable node params. */
export type ParamSchema = {
  type?: string;
  enum?: unknown[];
  const?: unknown;
  anyOf?: ParamSchema[];
  default?: unknown;
  description?: string;
  minimum?: number;
  maximum?: number;
  items?: ParamSchema;
  pattern?: string;
  properties?: Record<string, ParamSchema>;
  required?: string[];
  additionalProperties?: ParamSchema | boolean;
};

export type NodeDefinition = {
  id: string;
  label: string;
  category: NodeCategory;
  icon: LucideIcon;
  description: string;
  inputs: NodePort[];
  outputs: NodePort[];
  /** Where this node's implementation lives in the backend. */
  implementation: string;
  /** One line describing what the component checks before it runs. */
  validation?: string;
  /** The qstudio node type id the backend builds and runs. */
  backendType: string;
  /** Formal type from the manifest (instances may differ, see nodeTypeOf). */
  nodeType: NodeType;
  /** Pure gate? null = decided per instance (circuit blocks, composites). */
  unitary: boolean | null;
  /** JSON Schema of per-instance params (executable nodes only). */
  params?: ParamSchema;
};

/**
 * The formal node type (backend NodeType): the three quantum types plus the
 * measurement and classical endpoints of the edge model.
 */
export type NodeType =
  | "algorithm"
  | "subroutine"
  | "circuit_block"
  | "measurement"
  | "classical";

/** The four edge kinds, recorded in the IR. */
export type EdgeKind = "dataflow" | "compose" | "invoke" | "measure";

/** Invocation modifiers on an invoke edge (identity values omitted). */
export type EdgeModifiers = {
  ctrl?: number;
  inv?: boolean;
  power?: number;
  repeat?: number;
};

/** What a canvas edge carries beyond its endpoints (saved with the graph). */
export type FlowEdgeData = {
  modifiers?: EdgeModifiers;
  /** Compose edges: target qubit i takes source qubit map[i]; null = ancilla. */
  qubit_map?: (number | null)[];
};

/** Per-instance data carried by a canvas node. */
/** How a stage is compiled (the graph's `compile` section, or a node's). */
export type CompileChoice = {
  compiler: string;
  optimization_level?: number;
  options?: Record<string, unknown>;
};

export type FlowNodeData = {
  definition: string;
  params?: Record<string, unknown>;
  /** This node's compile choice; overrides the workflow's for its stage. */
  compile?: CompileChoice;
};

/** A workflow — the product-level object. Files are how it is persisted. */
export type Workflow = {
  id: string;
  name: string;
  description: string;
  /** ISO time of the last edit. */
  updatedAt?: string;
  /** Kept in step with a platform workflow (and its file, through `qstudio sync`). */
  sync?: { id: string; version: number; source?: string | null };
  /** How every stage is compiled, unless a node says otherwise (Compilers view). */
  compile?: CompileChoice;
  /** The notebook (Code view): which view this graph last showed, and its
   *  Text cells. Never part of the graph, so the compiler never sees it. */
  notebook?: { view?: WorkflowView; text?: NotebookText[] };
  /** The platform's revision of the saved document; 0 until first saved there. */
  revision?: number;
  /** Folder id in the project, if filed in one. */
  folder?: string | null;
  favorite?: boolean;
  /** "Created from template X vN" (a copy of a shipped template). */
  template?: { id: string; version: string; title: string } | null;
  /** The last run of this workflow, from the platform's run history. */
  lastRun?: { status: string; at: number } | null;
  /** ISO time it was created. */
  createdAt?: string;
};

/** A Markdown cell in the Code view, placed after a node's cell (by path). */
export type NotebookText = {
  id: string;
  after: string | null;
  markdown: string;
};

/** The canvas (Flow) or the notebook (Code): two views of one graph. */
export type WorkflowView = "flow" | "code";
