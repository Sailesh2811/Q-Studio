import { getSessionToken } from "@/lib/github-session";
import { explainText, responseText } from "@/lib/errors";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import type { WorkflowDoc } from "@/lib/workflow-file";

/**
 * Client for the qstudio FastAPI service, always same-origin under `/api`.
 * In development Vite proxies `/api` to the backend (see vite.config.ts).
 */
export const BASE = "/api";

/** Logical resource estimate of one stage or node (see /graphs/estimate). */
export type ResourceEstimate = {
  stage?: string;
  engine?: string;
  qubits?: number;
  depth?: number;
  two_qubit_gates?: number;
  gate_counts?: Record<string, number>;
  measured?: boolean;
  unitary?: boolean;
  /** Always false: logical counts before an SDK transpiles them. */
  exact?: boolean;
  truncated?: boolean;
  late_bound?: boolean;
  note?: string;
};

export type EstimateResponse = {
  ir_hash: string;
  stages: ResourceEstimate[];
  nodes: Record<string, ResourceEstimate>;
  warnings: Diagnostic[];
};

/** A one-click fix the Build Factory suggests for a diagnostic. */
export type DiagnosticFix = {
  action:
    | "insert_measure"
    | "remove_modifiers"
    | "open_qubit_mapper"
    | "remove_edge"
    | "use_loop"
    | "fit_features"
    | "add_secret";
  /** add_secret: the secret a backend needs, and which backend. */
  name?: string;
  backend?: string;
  source_width?: number;
  target_width?: number;
  /** fit_features: a Table's feature count (null while text columns are unencoded) and what the model takes. */
  have?: number | null;
  want?: number;
  options?: ("pca" | "select_features" | "set_n" | "one_hot")[];
};

export type Diagnostic = {
  code: string;
  message: string;
  severity: "error" | "warning" | "internal";
  node?: string;
  edge?: string;
  path?: string[];
  fix?: DiagnosticFix;
};

export type NodeCodeSection = {
  path: string;
  type: string;
  role: string;
  params: Record<string, unknown>;
  num_qubits?: number;
  depth?: number;
  gate_counts?: Record<string, number>;
  qasm3?: string;
  python?: string;
  note?: string;
  /** Rendered, but some slots are late-bound placeholders. */
  note_inline?: string;
  note_dynamic?: string;
  placeholders?: string[];
  /** A classical block: the implementation Studio runs for it (read-only). */
  implementation?: { module: string; name: string; source: string };
};

export type NodeCodeResponse = {
  node: string;
  /** True when the full graph does not build and the block is shown alone. */
  isolated: boolean;
  sections: NodeCodeSection[];
  errors: Diagnostic[];
};

export type ConditionSet = {
  shots: number;
  noise: string | null;
  optimization_level: number;
  credentials_required: boolean;
  max_qubits: number;
  seed: number | null;
  /** MENOS: wall-clock budget for one simulation attempt (null = none). */
  time_budget_seconds?: number | null;
  /** MENOS: memory budget (null = the engine's default). */
  memory_budget_mb?: number | null;
};

export type BackendInfo = {
  name: string;
  kind: "simulator" | "qpu";
  sdk: string;
  available: boolean;
  unavailable_reason: string | null;
  /** Secrets it lacks: adding them (Secrets) sets it up. */
  missing_secrets?: string[];
  max_qubits: number;
  statevector: boolean;
  conditions: ConditionSet;
};

export type ValidateResponse = {
  ok: boolean;
  errors: Diagnostic[];
  warnings: Diagnostic[];
  routes: Record<string, string>;
  ir_hash?: string;
};

export type StageArtifact = {
  stage: string;
  sdk?: string;
  engine?: string;
  qasm3?: string;
  python?: string;
  num_qubits?: number;
  depth?: number;
  gate_counts?: Record<string, number>;
  note?: string;
};

export type CompileResponse = {
  ir_hash: string;
  backend: string;
  stages: StageArtifact[];
  warnings: Diagnostic[];
};

/** What a stage is doing right now (a `phase` event). */
export type RunPhase =
  | "compiling"
  | "routing"
  | "simulating"
  | "measuring"
  | "verifying";

/** A workflow document kept on the platform, shared with a file by `qstudio sync`. */
export type SyncedWorkflowSummary = {
  id: string;
  name: string;
  version: number;
  source: string | null;
  updated: number;
};
export type SyncedWorkflow = SyncedWorkflowSummary & { doc: unknown };

/** What a block should do, for the Verify button. */
export type VerifySpec =
  | { kind: "truth_table"; marked: string[] }
  | { kind: "circuit"; qasm3: string }
  | { kind: "matrix"; matrix: [number, number][][] };

export type VerifyResult = {
  passed: boolean | null;
  method: string;
  qubits: number;
  max_difference?: number;
  reason?: string;
  marked_by_block?: string[];
  marked_by_spec?: string[];
};

export type VerifyResponse = {
  id: string;
  node: string;
  node_hash: string;
  passed: boolean | null;
  result: VerifyResult;
  spec: VerifySpec;
};

/** A block's badge: the newest verification of this exact version, if any. */
export type VerifyStatus = {
  node_hash: string;
  status: "verified" | "failed" | "unchecked" | "none";
  spec?: VerifySpec;
  result?: VerifyResult;
  created?: number;
};

/** Every event a run's log can carry (the WebSocket and the stored record). */
export const RUN_EVENT_TYPES = [
  "queued",
  "running",
  "phase",
  "run_start",
  "warning",
  "boundary",
  "stage_start",
  "compiled",
  "log",
  "stage_end",
  "run_end",
  "error",
  "cache_hit",
  "cancelled",
  "drain",
  "engine_fallback",
  "iteration",
  "paused",
  "resumed",
  "sweep_point",
  "status",
  "progress",
  "pipeline",
  "assertion",
] as const;

export type RunEvent = {
  t?: number;
  type: (typeof RUN_EVENT_TYPES)[number];
  message?: string;
  /** cache_hit: the run whose result this one reuses. */
  cached_from?: string;
  /** drain: this stage's amount and the run's total so far (millionths of a battery). */
  micro?: number;
  total_micro?: number;
  batteries?: number;
  total?: number;
  drained?: number;
  stage?: string;
  /** status: the run's new status; pipeline: the stage's (running, passed, failed). */
  status?: RunStatus | "passed";
  kind?: string;
  /** queued: runs ahead of this one (null when the queue cannot tell). */
  position?: number | null;
  /** queued: no worker with a fresh heartbeat takes this kind of run (the message says what to check). */
  no_worker?: boolean;
  /** phase: what the stage is doing, the node types in it and the backend. */
  phase?: RunPhase;
  node_types?: string[];
  nodes?: string[];
  backend?: string;
  /** iteration: a variational loop's step (real, one per optimizer iteration). */
  i?: number;
  max_iters?: number;
  /** sweep_point: points finished so far (of `total`), and how many came from the cache. */
  done?: number;
  cached?: number;
  value?: number;
  best?: number;
  param_norm?: number;
  elapsed_ms?: number;
  /** Batteries drained so far, estimated from simulator time (the ledger has the exact amount). */
  drained_estimate?: number | null;
  final?: boolean;
  /** A loop node's per-iteration metrics (e.g. a classifier's batch accuracy). */
  metrics?: Record<string, number>;
  /** pipeline: the check stage (build, validate, checks, compile, cost, execute) and its status. */
  status_detail?: string;
  ms?: number;
  items?: CheckItem[];
  options?: CheckOption[];
  reason?: string;
  warnings?: number;
  /** progress: what is loading, how much is done, of how much (bytes), and for which node. */
  name?: string;
  node?: string;
  unit?: "bytes" | "items";
};

export type RunStatus =
  | "checking"
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "paused"
  | "blocked";

/** Statuses after which a run never changes again. */
export const DONE_STATUSES: readonly RunStatus[] = [
  "blocked",
  "succeeded",
  "failed",
  "cancelled",
];

/** One axis of a sweep: a grid of values, a range, or a list zipped with other lists. */
export type SweepAxisSpec =
  | { grid: number[] }
  | { list: number[] }
  | { range: { start: number; stop: number; num?: number; step?: number } };

/** A parameter sweep of one circuit stage (`node.symbol[i]` → values). */
export type SweepSpec = {
  params: Record<string, SweepAxisSpec>;
  sample?: { n: number; seed?: number };
};

export type SweepEstimate = {
  stage: string;
  axes: string[];
  points: number;
  space: number;
  backend: string;
  new_points: number;
  cached_points: number;
  deterministic: boolean;
  per_point_ms: number | null;
  seconds?: number;
  batteries?: number | null;
  note: string;
};

export type SweepPoint = {
  index: number;
  values: Record<string, number>;
  outputs: Record<string, unknown>;
  probabilities?: Record<string, number>;
  cached?: boolean;
};

export type SweepResult = {
  axes: {
    name: string;
    node: string;
    symbol: string;
    index: number;
    values: number[];
  }[];
  points: SweepPoint[];
  total: number;
  space: number;
  computed: number;
  cached: number;
  resumed: number;
  per_point_ms: number | null;
};

export type StageResult = {
  id: string;
  /** A parameter sweep: one entry per point. */
  sweep?: SweepResult;
  engine: "quantum" | "hybrid" | "classical";
  backend?: string;
  sdk?: string;
  conditions?: ConditionSet;
  artifact?: StageArtifact;
  compile_ms?: number;
  run_ms?: number;
  elapsed_ms: number;
  outputs: Record<string, unknown>;
  probabilities?: Record<string, number> | null;
  circuit_calls?: Record<string, number>;
  /** What the backend reports: for MENOS, the plan it chose and why. */
  metadata?: StageMetadata;
};

/** One engine MENOS considered for a job (from its explain() report). */
export type PlanCandidate = {
  strategy?: string;
  feasible?: boolean;
  winner?: boolean;
  reason?: string;
  peak_bytes?: number;
  work_units?: number;
  est_seconds?: number;
};

export type EnginePlan = {
  engine: string | null;
  strategy: string | null;
  exact: boolean | null;
  candidates: PlanCandidate[];
  estimated: { state_bytes?: number; work_units?: number };
  actual: { state_bytes?: number; execute_s?: number; sample_s?: number };
  replans: Record<string, unknown>[];
  report: string;
};

export type StageMetadata = {
  engine?: string;
  method?: string;
  exact?: boolean;
  plan?: EnginePlan;
  fallback_reason?: string;
  execute_seconds?: number;
  [key: string]: unknown;
};

export type Terminal = {
  stage: string;
  node: string;
  port: string;
  kind: string;
  value: unknown;
};

/** One finding of the run checks (pipeline.py). */
export type CheckItem = {
  check: string;
  status: "passed" | "warning" | "error" | "info";
  message: string;
  node?: string;
  edge?: string;
  stage?: string;
  ms?: number;
  method?: string;
  fix?: DiagnosticFix | { action: string; [k: string]: unknown };
};

/** POST /runs/stop-all: ended now, ending at their next step, and real-hardware runs left alone. */
export type StopAllResult = {
  stopped: string[];
  stopping: string[];
  skipped_hardware: number;
};

/** What can be done when a run is blocked (no compiler meets the target, a cost to confirm…). */
export type CheckOption = {
  action:
    | "allow_approximate"
    | "change_backend"
    | "reduce_size"
    | "lower_target"
    | "confirm_cost"
    | "clear_target"
    | "stop_simulations";
  label?: string;
  tolerance?: number;
  value?: number;
  drain?: number;
  batteries?: number;
  stage?: string;
  node?: string | null;
};

export type CompileCandidate = {
  compiler: string;
  optimization_level: number;
  options?: Record<string, unknown>;
  two_qubit_gates: number;
  depth: number;
  compile_ms: number;
  /** null when it cannot be estimated (a noise model on a circuit too large to simulate). */
  fidelity: number | null;
  ok: boolean;
  reason?: string;
};

/** The checks report saved with a run (runs.checks). */
export type ChecksReport = {
  version: string;
  cached: boolean;
  fidelity_target: number | null;
  total_ms?: number;
  stages: {
    stage: "build" | "validate" | "checks" | "compile" | "cost";
    status: "passed" | "warning" | "failed";
    ms: number;
    cached: boolean;
    items: CheckItem[];
    chosen?: Record<string, unknown> | null;
    cost?: Record<string, unknown>;
  }[];
  compile?: {
    target: number | null;
    backend?: string;
    method?: string | null;
    note?: string;
    candidates?: CompileCandidate[];
    chosen?: Partial<CompileCandidate> | null;
    closest?: CompileCandidate | null;
  } | null;
  blocked?: {
    stage: string;
    message: string;
    reason: string;
    options: CheckOption[];
  } | null;
  error?: string;
};

/** A real quantum computer the org can run on (`/v1/backends/available`). */
export type AvailableBackend = {
  name: string;
  provider: string | null;
  status: {
    device: string;
    fake: boolean;
    operational: boolean;
    pending_jobs: number;
    status_msg: string | null;
    calibrated: string | null;
  } | null;
  status_error: string | null;
  price: {
    basis: string;
    vendor_usd_per_second?: number;
    platform_fee?: number;
    batteries_per_second?: number;
    estimate?: string | null;
    source?: string | null;
  } | null;
  billable: boolean;
};

export type AvailableBackends = {
  backends: AvailableBackend[];
  not_configured: { name: string; needs: string[]; reason: string | null }[];
};

/** One stage of the Studio Middleware as a run passed it (runs.middleware; Phase 2.3). */
export type MiddlewareStage = {
  id: string;
  group: "prepare" | "optimize" | "execute" | "record";
  title: string;
  status: "passed" | "warned" | "failed" | "skipped";
  /** Why, whenever it did not pass. */
  reason: string | null;
  mode: "observe" | "warn" | "enforce";
  ms: number;
  cached: boolean;
  blocking: boolean;
  skip?:
    | "user_setting"
    | "not_available"
    | "not_applicable"
    | "too_large"
    | "missing_input"
    | "stopped";
  summary?: string;
  items: CheckItem[];
};

/** Every stage S0–S9 of a run, under a content-hashed policy. */
export type MiddlewareReport = {
  version: number;
  kind: "checked" | "unchecked" | "rerun";
  hardware: boolean;
  policy: string;
  stages: MiddlewareStage[];
  blocked: { stage: string; reason: string | null } | null;
  route: {
    stage: string;
    node: string;
    field?: string;
    message?: string;
  } | null;
  total_ms?: number;
};

export type RunRecord = {
  id: string;
  /** The automated checks before it ran (Run with checks). */
  checks?: ChecksReport | null;
  /** The run's stages S0–S9 (absent on runs from before Phase 2.3, or with QSTUDIO_PIPELINE=legacy). */
  middleware?: MiddlewareReport | null;
  /** Stage S8 after the run ended: Tier-4 result checks (shot noise, the exact reference). */
  middleware_post?: {
    status?: "passed" | "failed" | "skipped";
    reason?: string | null;
    items?: CheckItem[];
  } | null;
  /** Where a paused run resumes, per stage: a loop's {it, method, …} or a sweep's {sweep: {done}}. */
  checkpoint?: Record<string, Record<string, unknown>> | null;
  ir_hash: string;
  status: RunStatus;
  error: string | null;
  result: {
    ir_hash: string;
    routes: Record<string, string>;
    stages: StageResult[];
    results: Terminal[];
  } | null;
  events: RunEvent[];
  /** Persisted fields (Phase 1.5 M3); absent on very old records. */
  created?: number;
  started?: number | null;
  finished?: number | null;
  workflow_id?: string | null;
  workflow_name?: string | null;
  project_id?: string | null;
  backends?: string[];
  graph?: QStudioGraph | null;
  config?: {
    backends: string[];
    conditions: Record<string, Partial<ConditionSet>>;
    stage_backends: Record<string, string>;
  };
  versions?: Record<string, string>;
  rerun_of?: string | null;
  compare_id?: string | null;
  /** Served from the result cache: the run that computed this result. */
  cached_from?: string | null;
  /** Net battery drain of this run in the ledger (millionths); absent when metering is off. */
  drained_micro?: number | null;
};

/** A history row (GET /runs): the record without graph, IR and results. */
export type RunSummary = Pick<
  RunRecord,
  | "id"
  | "ir_hash"
  | "status"
  | "error"
  | "created"
  | "started"
  | "finished"
  | "workflow_id"
  | "workflow_name"
  | "backends"
  | "rerun_of"
  | "compare_id"
  | "cached_from"
  | "drained_micro"
>;

export type WorkflowRef = { id?: string; name?: string; project_id?: string };

export type PreviewStage = {
  stage: string;
  engine: "quantum" | "hybrid" | "classical";
  backend?: string;
  sdk?: string;
  qubits?: number;
  depth?: number;
  two_qubit_gates?: number;
  gate_counts?: Record<string, number>;
  shots?: number | null;
  optimization_level?: number;
  /** The compiler used (the workflow's compile choice, else qiskit). */
  compiler?: string;
  /** The stage could not be compiled with the chosen compiler. */
  error?: string;
  seed?: number | null;
  late_bound?: boolean;
  note?: string;
  bounds?: { max_iters: number; optimizer: string };
  /** A QML training stage's work: an upper bound on circuit evaluations (or kernel circuits). */
  work?: {
    circuit_evaluations?: number;
    circuits?: number;
    shots_each?: number;
    exact: boolean;
    basis: string;
  };
  /** Median wall time of earlier runs of the same IR on this backend. */
  runtime_ms?: { median: number; runs: number };
  /** Battery drain of this stage: "~" from history, exact for per-shot QPU prices. */
  cost?: {
    batteries: number | null;
    estimate?: boolean;
    basis?: string;
    note?: string;
  };
};

export type PreviewResponse = {
  ir_hash: string;
  ok: boolean;
  error?: string;
  routes?: Record<string, string>;
  stages: PreviewStage[];
  warnings: Diagnostic[];
  cost?: {
    total: number;
    estimate: boolean;
    cached: boolean;
    complete: boolean;
    note?: string;
    billing?: Billing;
  };
};

export type RunDiff = {
  a: string;
  b: string;
  same_ir: boolean;
  graph: {
    nodes_added: string[];
    nodes_removed: string[];
    nodes_changed: {
      id: string;
      type: string;
      params: { name: string; a: unknown; b: unknown }[];
    }[];
    edges_added: string[];
    edges_removed: string[];
    edges_changed: { edge: string; a: unknown; b: unknown }[];
  };
  config: { name: string; a: unknown; b: unknown }[];
  versions: { name: string; a: unknown; b: unknown }[];
  distributions: { key: string; tvd: number | null; in: "both" | "a" | "b" }[];
  values: {
    key: string;
    a: number | null;
    b: number | null;
    delta: number | null;
  }[];
};

export type DataLoaderPreview = {
  kind: string;
  num_qubits: number;
  depth: number;
  two_qubit_gates: number;
  fidelity: number | null;
  note?: string;
  /** mps only: the exact amplitude loading of the same data. */
  exact?: { depth: number; two_qubit_gates: number };
};

export type CompilerInfo = {
  name: string;
  description: string;
  available: boolean;
  reason: string | null;
  levels: number[];
};

export type CompilerCandidate = {
  compiler: string;
  optimization_level: number;
  /** Compile options, e.g. an approximate compile: {approximate: {method, fidelity | degree}}. */
  options?: Record<string, unknown>;
  current: boolean;
  /** An approximate compile: how it was made (method, layers, target). */
  approximate?: Record<string, unknown>;
  /** 2-qubit gates saved against the same compiler and level compiled exactly. */
  saved_two_qubit_gates?: number;
  error?: string;
  depth?: number;
  gates?: number;
  two_qubit_gates?: number;
  measurements?: number;
  /** Π(1 − ε) from the target's reported error rates; null on an ideal simulator. */
  estimated_fidelity?: {
    value: number;
    rated_ops: number;
    unrated_ops: number;
  } | null;
  compile_ms?: number;
  cached?: boolean;
  recipe?: string;
  check?: {
    passed: boolean | null;
    method?: string | null;
    reason?: string;
    as_measured?: boolean;
    /** An approximate compile: fidelity from |0…0⟩, measured on MENOS. */
    fidelity?: number;
    target_fidelity?: number | null;
  };
};

export type CompilerCompare = {
  ir_hash: string;
  backend: string;
  stages: {
    stage: string;
    engine: string;
    note?: string;
    nodes?: string[];
    num_qubits?: number;
    candidates?: CompilerCandidate[];
  }[];
};

export type CompareResponse = {
  compare_id: string;
  done: boolean;
  runs: {
    run_id: string;
    backend: string;
    status: RunStatus;
    error: string | null;
    distributions: Record<string, Record<string, number>>;
    tvd_to_first?: Record<string, number>;
    metadata: Record<string, unknown>[];
  }[];
};

export type DebugStep = {
  node: string | null;
  label: string;
  node_type?: string;
  qubits: number[];
  ops?: number;
  probabilities: { state: string; p: number }[];
  rest: number;
  support: number;
  amplitudes?: { state: string; re: number; im: number }[];
  note?: string;
};

export type DebugResponse = {
  ir_hash: string;
  stage: string;
  stages: string[];
  qubits: number;
  seed: number;
  ran_before: string[];
  steps: DebugStep[];
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly diagnostics: Diagnostic[] = [],
    /** The response's `detail`, for callers that need more than the message. */
    readonly detail?: unknown,
    /** A typed error code (`token_expired`, `account_suspended`, …) when the backend sends one. */
    readonly code?: string,
  ) {
    super(message);
  }
}

/** The URL for a WebSocket to an API path: same origin, through /api. */
export function socketUrl(path: string): URL {
  const url = new URL(`${BASE}${path}`, window.location.href);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url;
}

/** Open a WebSocket to an API path. Returns a closer. */
export function openSocket(
  path: string,
  onOpen: (ws: WebSocket) => void,
  onError?: () => void,
): () => void {
  let ws: WebSocket | null = null;
  let closed = false;
  const open = (ticket?: string) => {
    if (closed) return;
    const url = socketUrl(path);
    // Browsers cannot set headers on a WebSocket: a signed-in person uses a single-use, 30-second ticket
    // for this path (never the session token itself, which would end up in logs).
    if (ticket) url.searchParams.set("ticket", ticket);
    ws = new WebSocket(url);
    onOpen(ws);
  };
  if (getSessionToken()) {
    request<{ ticket: string }>("/auth/ws-ticket", {
      method: "POST",
      body: JSON.stringify({ path: path.split("?")[0] }),
    })
      .then((r) => open(r.ticket))
      .catch(() => onError?.());
  } else {
    open();
  }
  return () => {
    closed = true;
    ws?.close();
  };
}

/**
 * `fetch` for the Studio API: adds the "Sign in with GitHub" session token when there is one (with none, the
 * request is the local single user's, as before).
 */
export function apiFetch(input: string, init?: RequestInit): Promise<Response> {
  const token = getSessionToken();
  if (!token) return fetch(input, init);
  const headers = new Headers(init?.headers);
  if (!headers.has("authorization"))
    headers.set("authorization", `Bearer ${token}`);
  return fetch(input, { ...init, headers });
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await apiFetch(`${BASE}${path}`, {
      ...init,
      headers: {
        "content-type": "application/json",
        ...init?.headers,
      },
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(
      "The Qaulium Studio server is not reachable. Start it with `uv run qstudio serve` (or `docker compose up -d`).",
      0,
    );
  }
  const body = await res.json().catch((e: Error) => {
    // Cancelled while the body was still arriving: a cancellation, not an empty answer.
    if (e?.name === "AbortError" || init?.signal?.aborted) throw e;
    return {};
  });
  if (!res.ok) {
    const detail = (body as { detail?: unknown }).detail;
    const diags =
      detail && typeof detail === "object" && "errors" in detail
        ? ((detail as { errors: Diagnostic[] }).errors ?? [])
        : [];
    const hint =
      detail && typeof detail === "object" && "hint" in detail
        ? (detail as { hint?: unknown }).hint
        : null;
    const said =
      detail && typeof detail === "object" && "message" in detail
        ? String((detail as { message: unknown }).message)
        : typeof detail === "string"
          ? detail
          : null;
    const code =
      detail && typeof detail === "object" && "code" in detail
        ? String((detail as { code: unknown }).code)
        : undefined;
    // What happened, why and what to do, in the same words everywhere (lib/errors.ts).
    const message =
      diags.map((d) => d.message).join("; ") ||
      explainText({
        status: res.status,
        code,
        message: said,
        hint: hint == null ? null : String(hint),
        retryAfter: Number(res.headers.get("retry-after")) || null,
      });
    throw new ApiError(message, res.status, diags, detail, code);
  }
  return body as T;
}

/** Read a text/event-stream body to its end: one `onEvent` per `data:` line. */
export async function readSse(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: string, data: unknown) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let event = "message";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buf += decoder.decode(value, { stream: true });
    let nl = buf.indexOf("\n");
    while (nl >= 0) {
      const line = buf.slice(0, nl).replace(/\r$/, "");
      buf = buf.slice(nl + 1);
      if (line.startsWith("event: ")) event = line.slice(7);
      else if (line.startsWith("data: ")) {
        onEvent(event, JSON.parse(line.slice(6)));
        event = "message";
      }
      nl = buf.indexOf("\n");
    }
  }
}

const send = <T>(method: "PUT" | "DELETE", path: string, body: unknown) =>
  request<T>(path, { method, body: JSON.stringify(body) });

const post = <T>(path: string, body: unknown) =>
  request<T>(path, { method: "POST", body: JSON.stringify(body) });

/** POST /hardware/approvals: a person's approval of a real-hardware run's estimate (the confirm button only). */
export type HardwareApproval = {
  approval_id: string | null;
  required: boolean;
  expires?: number;
};

export const createHardwareApproval = (body: Record<string, unknown>) =>
  request<HardwareApproval>("/hardware/approvals", {
    method: "POST",
    body: JSON.stringify(body),
    headers: { "X-QStudio-User-Action": "approve-hardware" },
  });

/** The backend's authentication mode; Studio always runs as one local user ("off"). */
export type AuthMode = "off" | "dev" | "oidc";

/** GET /auth/config. */
export type AuthConfig = {
  mode: AuthMode;
  /** True when this server offers "Sign in with GitHub". */
  github?: boolean;
};

export type Me = {
  user: { id: string; email: string | null; name: string | null };
  org_id: string;
  orgs: { id: string; name: string; personal: boolean; role: string }[];
  auth: AuthMode;
  /** "github" for a person signed in with GitHub, "local" for the built-in single user. */
  provider?: "local" | "github";
  /** Whether metering is on for this server. */
  batteries?: boolean;
  plan?: { key: string; name: string; color: string };
  profile?: Profile;
  platform_admin?: boolean;
};

/** Cosmetic perks as applied (settings outside the user's plans are off). */
export type Profile = {
  badge: boolean;
  ring: boolean;
  canvas_theme: CanvasTheme;
  node_color: string | null;
  share_accent: string | null;
  allowed: Cosmetic[];
};
export type Cosmetic =
  | "badge"
  | "ring"
  | "canvas_themes"
  | "node_colors"
  | "share_accent";
export type CanvasTheme = "default" | "aurora" | "graphite" | "paper";

export type Perks = {
  sim_qubits: number;
  concurrent_runs: number;
  private_library: boolean;
  qpu: boolean;
  history_days: number;
  seats: number;
  priority_queue: boolean;
  cosmetics: Cosmetic[];
  /** Simulations (Phase 2.0, PLAN.md §18): min(perk, server cap) is the limit in force. */
  sim_grid_cells: number;
  sim_max_steps: number;
  sim_frames_stored: number;
};

export type BoostState = {
  level: number;
  total: number;
  perks: Partial<Perks>;
  next: { level: number; batteries: number; missing: number } | null;
  window_days: number;
  contributors: {
    user_id: string;
    email: string | null;
    name: string | null;
    batteries: number;
  }[];
};

export type Gift = {
  id: string;
  batteries: number;
  note: string | null;
  from: string | null;
  to_org: string;
  ts: number;
};

/**
 * Beta billing (Phase 1.12 decision 1): prices are beta placeholders; with
 * `charging: false` usage is metered into the ledger but nothing is charged.
 */
export type Billing = { beta: boolean; charging: boolean; note: string | null };

/** GET /batteries: everything here is derived from the ledger. */
export type BatteryStatus =
  | { enabled: false }
  | {
      enabled: true;
      org_id: string;
      plan: {
        key: string;
        name: string;
        color: string;
        recharge: number;
        rollover_cap: number;
        storage_quota_gb: number;
      };
      perks: Perks;
      level_micro: number;
      level: number;
      low: boolean;
      period: { start: number; end: number };
      used_this_period: number;
      /** Metered but not charged this period (beta). */
      would_charge_this_period?: number;
      billing?: Billing;
      budgets: Record<string, number>;
      alerts: { scope: "org" | "you"; threshold: number; ts: number }[];
      gifts: Gift[];
      boost: BoostState;
      stored_gb: number;
      role: string | null;
    };

export type PlanConfig = {
  name: string;
  color: string;
  recharge: number;
  rollover_cap: number;
  storage_quota_gb: number;
  perks: Perks;
};

export type BatteryConfig = {
  enabled: boolean;
  billing?: Billing;
  batteries: {
    rates: {
      simulator_second: number;
      gpu_second: number;
      storage_gb_month: number;
    };
    qpu: {
      usd_per_battery: number | null;
      platform_fee: number;
      vendors: Record<
        string,
        {
          price_per_second_usd: number | null;
          price_per_shot_usd: number | null;
          price_per_task_usd: number | null;
          source: string;
        }
      >;
    };
    spend: {
      confirm_qpu_above: number;
      low_fraction: number;
      alerts: number[];
    };
  };
  plans: {
    default_plan: string;
    plans: Record<string, PlanConfig>;
    boosts: {
      window_days: number;
      levels: { level: number; batteries: number; perks: Partial<Perks> }[];
    };
  };
};

export type LedgerRow = {
  id: string;
  org_id: string;
  user_id: string | null;
  delta: number;
  batteries: number;
  reason: string;
  run_id: string | null;
  backend: string | null;
  stage: string | null;
  ts: number;
  meta: { basis?: string; note?: string; engine?: string };
};

export type BatteryUsage = {
  days: number;
  daily: { date: string; drained: number; recharged: number; given: number }[];
  by_backend: Record<string, number>;
  by_engine: Record<string, number>;
  by_project: Record<string, number>;
  top_workflows: {
    workflow_id: string | null;
    name: string;
    drained: number;
    runs: number;
    cache_hits: number;
    cache_hit_rate: number | null;
    hints: string[];
  }[];
};

/** A refusal from the battery or plan checks (HTTP 402/409/429). */
export type BatteryRefusal = {
  code:
    | "plan_limit"
    | "battery_empty"
    | "budget_reached"
    | "insufficient"
    | "confirm_drain"
    | "qpu_unpriced"
    | "concurrency";
  message: string;
  perk?: string;
  unlocked_by?: string | null;
  drain?: {
    micro: number;
    batteries: number;
    exact: boolean;
    backend: string;
    basis: string;
  };
};

export function batteryRefusal(e: unknown): BatteryRefusal | null {
  if (!(e instanceof ApiError)) return null;
  const d = e.detail as Partial<BatteryRefusal> | undefined;
  return d && typeof d === "object" && typeof d.code === "string"
    ? (d as BatteryRefusal)
    : null;
}

export type LibraryItem = {
  id: string;
  org_id: string;
  owner_id: string;
  name: string;
  version: string;
  description: string;
  tags: string[];
  visibility: "private" | "org" | "public";
  node: {
    type: "circuit_block" | "composite";
    params: Record<string, unknown>;
  };
  node_type: string;
  is_unitary: boolean;
  created: number;
};

export type SharedWorkflow = {
  token: string;
  name: string;
  doc: WorkflowDoc;
  shared_by: string | null;
  created: number;
  run: (Partial<RunRecord> & { id: string }) | null;
  forks: number;
  /** The sharer's accent colour (a plan perk), or null. */
  accent?: string | null;
};

export type ExportFile = {
  filename: string;
  media_type: string;
  content: string;
};

/** Per-column statistics, computed over every row of a dataset version. */
export type ColumnStats = {
  name: string;
  type: string;
  kind: "number" | "text" | "boolean" | "time" | "array" | "other";
  missing: number;
  distinct?: number;
  min?: number | string | null;
  max?: number | string | null;
  mean?: number | null;
  std?: number | null;
  q25?: number | null;
  median?: number | null;
  q75?: number | null;
  non_finite?: number;
  histogram?: { edges: number[]; counts: number[] };
  top?: { value: unknown; count: number }[];
  length?: { min: number; max: number };
  elements?: {
    min?: number | null;
    max?: number | null;
    mean?: number | null;
    std?: number | null;
  };
  shape?: number[];
};

export type DatasetMetadata = {
  rows: number;
  columns: ColumnStats[];
  missing: number;
  label_candidates: string[];
};

export type DatasetSummary = {
  id: string;
  name: string;
  description: string;
  tags: string[];
  created: number;
  updated: number;
  created_by: string | null;
  versions: number;
  latest?: {
    version: number;
    bytes: number;
    format: string;
    rows: number;
    columns: number;
    created: number;
  };
};

export type DatasetVersion = {
  dataset_id: string;
  version: number;
  /** `dataset_id@version`, how a workflow pins it. */
  ref: string;
  sha256: string;
  bytes: number;
  filename: string;
  format: string;
  table_sha256: string;
  table_bytes: number;
  /** "clamav" when a malware scan ran, "builtin-only" when only the built-in checks did. */
  scan: "clamav" | "builtin-only";
  created: number;
  created_by: string | null;
  metadata: DatasetMetadata;
};

export type DatasetVersionSummary = Omit<DatasetVersion, "metadata"> & {
  rows: number;
  columns: number;
};

export type DatasetRows = {
  offset: number;
  limit: number;
  /** Rows after the filters (all rows without any). */
  total: number;
  /** Rows before the filters. */
  unfiltered?: number;
  columns: string[];
  rows: Record<string, unknown>[];
};

export type RowFilterOp =
  | "eq"
  | "ne"
  | "lt"
  | "le"
  | "gt"
  | "ge"
  | "contains"
  | "missing"
  | "present";
export type RowFilter = { column: string; op: RowFilterOp; value?: unknown };

export type StorageUse = {
  stored: number;
  datasets: number;
  artifacts: number;
  results: number;
  storage_limit: number | null;
  max_upload: number | null;
  free_quota: number | null;
  metered: boolean;
};

/** A ready-made graph fragment: inserting it adds real nodes and edges. */
export type Snippet = {
  id: string;
  title: string;
  description: string;
  tags: string[];
  version: string;
  shipped: boolean;
  nodes: { id: string; type: string; params: Record<string, unknown> }[];
  edges: {
    source: string;
    sourcePort: string;
    target: string;
    targetPort: string;
  }[];
  attach: {
    input?: { node: string; port: string };
    output?: { node: string; port: string };
  };
};

export type ClassBalance = {
  label: string;
  missing: number;
  classes: { value: unknown; count: number; share: number }[];
};

export type UploadSession = {
  upload_id: string;
  filename: string;
  size: number;
  sha256: string;
  chunk_bytes: number;
  parts_total: number;
  parts_received: number[];
  expires: number;
};

export type UploadResult = {
  dataset: DatasetSummary;
  version: DatasetVersion;
  deduplicated: boolean;
  note?: string;
};

export type SignedUrl = { url: string; expires: number };

/** A signed download URL as a browser can fetch it (local ones are relative to the API). */
export const downloadHref = (signed: SignedUrl) =>
  signed.url.startsWith("/") ? `${BASE}${signed.url}` : signed.url;

/** Something a run produced, saved with lineage (immutable; content-addressed). */
export type StoredArtifact = {
  id: string;
  kind:
    | "counts"
    | "probabilities"
    | "expectation"
    | "params"
    | "model"
    | "values"
    | "table"
    | "sweep_table"
    | "plot"
    | "plot_data"
    | "code"
    | "ir"
    | "report"
    | "checkpoint"
    | "saved"
    | "fields"
    | "frames";
  name: string;
  format: string;
  media_type: string;
  sha256: string;
  bytes: number;
  tags: string[];
  preview: Record<string, unknown>;
  /** False for what a failed or cancelled run had finished. */
  complete: boolean;
  /** Set on a cache-served run's copy: the original artifact. */
  cached_from: string | null;
  run_id: string | null;
  workflow_id: string | null;
  workflow_name: string | null;
  node: string | null;
  port: string | null;
  stage: string | null;
  ir_hash: string | null;
  created: number;
  /** What the user set; the recorded name and tags never change. */
  display_name?: string | null;
  user_tags?: string[];
  pinned?: boolean;
  starred?: boolean;
};

export type ArtifactLineage = {
  run: string;
  status: string;
  workflow: { id: string | null; name: string | null };
  graph_hash: string | null;
  ir_hash: string | null;
  ir_schema?: string;
  datasets: {
    node: string;
    dataset_id: string;
    version: number;
    sha256: string;
    latest: boolean;
  }[];
  versions: Record<string, string>;
  backends: string[];
  conditions: Record<string, Record<string, unknown>>;
  seeds: Record<string, number | null>;
  rerun_of: string | null;
  node: string | null;
  port: string | null;
  stage: string | null;
  backend?: string | null;
  served_from_cache?: string;
};

export type ArtifactDependent = {
  ref_type: string;
  ref_id: string;
  relation: string;
  created: number;
};

export type ArtifactDiff = {
  a: StoredArtifact;
  b: StoredArtifact;
  identical: boolean;
  diff:
    | {
        type: "distribution";
        rows: {
          outcome: string;
          a: number;
          b: number;
          share_a: number;
          share_b: number;
        }[];
        total_variation: number;
      }
    | {
        type: "vector";
        rows: { index: number; a: number | null; b: number | null }[];
        max_abs: number;
      }
    | { type: "fields"; rows: { key: string; a: unknown; b: unknown }[] }
    | { type: "text"; lines: string[]; truncated: boolean };
};

export type RetentionPolicy = {
  mode: "keep_all" | "keep_last" | "expire_days";
  n?: number;
  days?: number;
  scope: "workflow" | "workspace" | "default";
};

export const api = {
  me: () => request<Me>("/me"),
  authConfig: () => request<AuthConfig>("/auth/config"),
  setProfile: (body: Partial<Omit<Profile, "allowed">>) =>
    send<Profile>("PUT", "/me/profile", body),
  batteries: () => request<BatteryStatus>("/batteries"),
  batteryConfig: () => request<BatteryConfig>("/batteries/config"),
  batteryLedger: (limit = 100) =>
    request<LedgerRow[]>(`/batteries/ledger?limit=${limit}`),
  batteryUsage: (days = 30) =>
    request<BatteryUsage>(`/batteries/usage?days=${days}`),
  setBudget: (userId: string | null, monthlyCap: number | null) =>
    send<Record<string, number>>("PUT", "/batteries/budgets", {
      user_id: userId,
      monthly_cap: monthlyCap,
    }),
  gift: (body: {
    amount: number;
    to_email?: string;
    to_org?: string;
    note?: string;
  }) => post<{ id: string; batteries: number }>("/batteries/gifts", body),
  giftSeen: (id: string) => post(`/batteries/gifts/${id}/seen`, {}),
  boost: (toOrg: string, amount: number) =>
    post<BoostState>("/batteries/boosts", { to_org: toOrg, amount }),
  templates: () =>
    request<{ id: string; name: string; description: string }[]>(
      "/v1/templates",
    ),
  /** Server-sent events from an API endpoint (fetch, so the token is sent). */
  async sse(
    path: string,
    onEvent: (event: string, data: unknown) => void,
    signal: AbortSignal,
  ): Promise<void> {
    const res = await apiFetch(`${BASE}${path}`, {
      signal,
    });
    if (!res.ok || !res.body)
      throw new ApiError(await responseText(res), res.status);
    await readSse(res.body, onEvent);
  },
  createOrg: (name: string) =>
    post<{ id: string; name: string }>("/orgs", { name }),
  library: (q?: string) =>
    request<LibraryItem[]>(`/library${q ? `?q=${encodeURIComponent(q)}` : ""}`),
  saveToLibrary: (body: {
    name: string;
    version: string;
    description: string;
    tags: string[];
    visibility: string;
    node: { type: string; params: Record<string, unknown> };
  }) => post<LibraryItem>("/library", body),
  share: (doc: WorkflowDoc, run_id?: string) =>
    post<{ token: string; run_id: string | null; note?: string }>("/shares", {
      doc,
      run_id,
    }),
  shared: (token: string) => request<SharedWorkflow>(`/shares/${token}`),
  fork: (token: string) =>
    post<{ fork_id: string; doc: WorkflowDoc }>(`/shares/${token}/fork`, {}),
  exportGraph: (
    graph: QStudioGraph,
    format: "qgraph" | "qiskit" | "pennylane" | "qasm3" | "notebook",
    name: string,
    run_id?: string,
    layout?: Record<string, { x: number; y: number }>,
  ) =>
    post<{ files: ExportFile[]; run_id: string | null }>("/graphs/export", {
      graph,
      format,
      name,
      run_id,
      layout,
    }),
  /** Save one output of a run as an artifact ("Save as artifact"). */
  saveOutputArtifact: (body: {
    run_id: string;
    node: string;
    port: string;
    name?: string;
    tags?: string[];
  }) => post<{ id: string; name: string; kind: string }>("/v1/artifacts", body),
  backends: () => request<BackendInfo[]>("/backends"),
  /** Real quantum computers this org has credentials for, with the provider's live status and the price (Phase 2.1). */
  availableBackends: () => request<AvailableBackends>("/v1/backends/available"),
  compilers: () => request<CompilerInfo[]>("/compilers"),
  /** A Data Loader's depth, 2-qubit gates and loading fidelity (measured on MENOS). */
  dataLoaderPreview: (params: Record<string, unknown>, signal?: AbortSignal) =>
    request<DataLoaderPreview>("/nodes/data-loader/preview", {
      method: "POST",
      body: JSON.stringify({ params }),
      signal,
    }),
  compareCompilers: (
    graph: QStudioGraph,
    backend: string,
    candidates?: {
      compiler: string;
      optimization_level: number;
      options?: Record<string, unknown>;
    }[],
  ) =>
    post<CompilerCompare>("/graphs/compile/compare", {
      graph,
      backend,
      candidates,
    }),
  validate: (graph: QStudioGraph, backends: string[], projectId?: string) =>
    post<ValidateResponse>("/graphs/validate", {
      graph,
      backends,
      ...(projectId ? { project_id: projectId } : {}),
    }),
  build: (graph: QStudioGraph) =>
    post<{ ir: Record<string, unknown>; warnings: Diagnostic[] }>(
      "/graphs/build",
      { graph },
    ),
  preview: (
    graph: QStudioGraph,
    backends: string[],
    conditions: Record<string, Partial<ConditionSet>>,
    signal?: AbortSignal,
  ) =>
    request<PreviewResponse>("/graphs/preview", {
      method: "POST",
      body: JSON.stringify({ graph, backends, conditions }),
      signal,
    }),
  debug: (graph: QStudioGraph, stage?: string) =>
    post<DebugResponse>("/graphs/debug", { graph, stage }),
  runs: (filter: {
    workflow_id?: string;
    project_id?: string;
    limit?: number;
  }) => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(filter))
      if (v !== undefined) q.set(k, String(v));
    return request<RunSummary[]>(`/runs?${q}`);
  },
  rerun: (id: string) =>
    post<{ run_id: string; ir_hash: string; versions_changed: string[] }>(
      `/runs/${id}/rerun`,
      {},
    ),
  diff: (a: string, b: string) => request<RunDiff>(`/runs/${a}/diff/${b}`),
  compare: (graph: QStudioGraph, backends: string[], workflow?: WorkflowRef) =>
    post<{ compare_id: string; runs: { backend: string; run_id: string }[] }>(
      "/compare",
      { graph, backends, workflow },
    ),
  comparison: (id: string) => request<CompareResponse>(`/compare/${id}`),
  estimate: (graph: QStudioGraph, signal?: AbortSignal) =>
    request<EstimateResponse>("/graphs/estimate", {
      method: "POST",
      body: JSON.stringify({ graph }),
      signal,
    }),
  compile: (graph: QStudioGraph, backends: string[]) =>
    post<CompileResponse>("/graphs/compile", { graph, backends }),
  nodeCode: (graph: QStudioGraph, node: string, signal?: AbortSignal) =>
    request<NodeCodeResponse>("/graphs/node-code", {
      method: "POST",
      body: JSON.stringify({ graph, node }),
      signal,
    }),
  /** Liveness of the API (the notebook's connection status). */
  health: (signal?: AbortSignal) =>
    request<Record<string, unknown>>("/health", { signal }),
  /** Each node as its SDK call (the Code view's cells). */
  nodeSources: (
    nodes: { type: string; params: Record<string, unknown> }[],
    signal?: AbortSignal,
  ) =>
    request<{ sources: ({ source: string } | { error: string })[] }>(
      "/nodes/code",
      { method: "POST", body: JSON.stringify({ nodes }), signal },
    ),
  /** Params from an edited SDK call; the server parses it, never runs it. */
  parseNodeSource: (type: string, source: string, signal?: AbortSignal) =>
    request<
      | { params: Record<string, unknown> }
      | { errors: { line: number; col: number; message: string }[] }
    >("/nodes/parse", {
      method: "POST",
      body: JSON.stringify({ type, source }),
      signal,
    }),
  startRun: async (
    graph: QStudioGraph,
    backends: string[],
    conditions: Record<string, Partial<ConditionSet>>,
    workflow?: WorkflowRef,
    noCache = false,
    confirmDrain?: number,
    sweep?: SweepSpec | null,
    /** Run only up to the stage holding this node path (a notebook cell). */
    stopAfter?: string | null,
    /** Build → Validate → Debug checks → Compile → Cost gate → Execute (the UI always asks for it). */
    checks?: {
      fidelity_target?: number | null;
      allow_approximate?: number | null;
    },
  ) => {
    // A confirmed drain is the person's click on "Confirm and run": for real hardware the server records
    // that approval of the exact estimate first (POST /hardware/approvals), and the run then carries it.
    const approval =
      confirmDrain != null
        ? await createHardwareApproval({
            graph,
            backends,
            conditions,
            confirm_drain: confirmDrain,
            ...(sweep ? { sweep } : {}),
            ...(stopAfter ? { stop_after: stopAfter } : {}),
          })
        : null;
    return post<{
      run_id: string;
      ir_hash?: string;
      cached_from?: string | null;
      checking?: boolean;
    }>("/runs", {
      graph,
      backends,
      conditions,
      workflow,
      no_cache: noCache,
      confirm_drain: confirmDrain,
      ...(approval?.approval_id ? { approval_id: approval.approval_id } : {}),
      ...(sweep ? { sweep } : {}),
      ...(stopAfter ? { stop_after: stopAfter } : {}),
      ...(checks
        ? {
            checks: true,
            ...(checks.fidelity_target
              ? { fidelity_target: checks.fidelity_target }
              : {}),
            ...(checks.allow_approximate
              ? { allow_approximate: checks.allow_approximate }
              : {}),
          }
        : {}),
    });
  },
  /** Before a sweep: points, how many are new, ~time and ~batteries (one point measured now). */
  sweepEstimate: (
    graph: QStudioGraph,
    backend: string,
    conditions: Partial<ConditionSet>,
    sweep: SweepSpec,
    signal?: AbortSignal,
  ) =>
    request<SweepEstimate>("/graphs/sweep/estimate", {
      method: "POST",
      body: JSON.stringify({
        graph,
        sweep,
        backends: [backend],
        conditions: { [backend]: conditions },
      }),
      signal,
    }),
  /** A sweep's points as CSV or Parquet (fetched with the token, then saved). */
  downloadSweep: async (runId: string, format: "csv" | "parquet") => {
    const res = await apiFetch(`${BASE}/runs/${runId}/sweep.${format}`);
    if (!res.ok) throw new ApiError(await responseText(res), res.status);
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = `sweep-${runId.slice(-8)}.${format}`;
    a.click();
    URL.revokeObjectURL(url);
  },
  workflows: () => request<SyncedWorkflowSummary[]>("/workflows"),
  workflow: (id: string) => request<SyncedWorkflow>(`/workflows/${id}`),
  /** Save a synced workflow; a stale base version answers 409 with the current document. */
  saveWorkflow: async (
    id: string,
    doc: unknown,
    baseVersion: number,
  ): Promise<SyncedWorkflow | { conflict: true; current: SyncedWorkflow }> => {
    try {
      return await send<SyncedWorkflow>("PUT", `/workflows/${id}`, {
        doc,
        base_version: baseVersion,
      });
    } catch (e) {
      const detail = (e as ApiError).detail as
        | { conflict?: boolean; current?: SyncedWorkflow }
        | undefined;
      if (detail?.conflict && detail.current)
        return { conflict: true, current: detail.current };
      throw e;
    }
  },
  /** Follow a synced workflow: called with each new version (a file saved by `qstudio sync`). */
  watchWorkflow(
    id: string,
    onVersion: (w: SyncedWorkflow) => void,
  ): () => void {
    return openSocket(`/workflows/${id}/watch`, (ws) => {
      ws.onmessage = (msg) => {
        const data = JSON.parse(String(msg.data)) as {
          type: string;
        } & SyncedWorkflow;
        if (data.type === "version") onVersion(data);
      };
    });
  },
  verifyBlock: (graph: QStudioGraph, node: string, spec: VerifySpec) =>
    post<VerifyResponse>("/verify", { graph, node, spec }),
  verifyStatus: (graph: QStudioGraph) =>
    post<Record<string, VerifyStatus>>("/verify/status", { graph }),
  pauseRun: (id: string) =>
    post<{ run_id: string; status: string }>(`/runs/${id}/pause`, {}),
  /** Resume a paused run; a real-hardware loop resumes with the person's confirmation and a recorded approval. */
  resumeRun: async (id: string, confirmDrain?: number) => {
    const approval =
      confirmDrain != null
        ? await createHardwareApproval({
            run_id: id,
            confirm_drain: confirmDrain,
          })
        : null;
    return post<{ run_id: string; status: string }>(`/runs/${id}/resume`, {
      ...(confirmDrain != null ? { confirm_drain: confirmDrain } : {}),
      ...(approval?.approval_id ? { approval_id: approval.approval_id } : {}),
    });
  },
  cancelRun: (id: string) =>
    post<{ run_id: string; status: RunStatus }>(`/runs/${id}/cancel`, {}),
  /** Stop every queued or running simulator run of mine (hardware runs are left alone). */
  stopAllSimulations: () => post<StopAllResult>("/runs/stop-all", {}),
  run: (id: string) => request<RunRecord>(`/runs/${id}`),
  /** With `sandbox`, Qiskit code runs in an isolated container (no network, CPU/memory/time limits). */
  importCircuit: (
    language: "qasm3" | "qiskit" | "pennylane",
    source: string,
    sandbox = false,
  ) =>
    post<{
      num_qubits: number;
      ops: Record<string, unknown>[];
      symbols: Record<string, number>;
      cregs: Record<string, number>;
      imported_via?: "sandbox";
    }>("/circuits/import", { language, source, sandbox }),
  parseQasm: (source: string) =>
    post<{
      num_qubits: number;
      ops: Record<string, unknown>[];
      symbols: Record<string, number>;
      cregs: Record<string, number>;
    }>("/qasm/parse", { source }),

  // -- datasets ----------------------------------------------------------------
  datasets: (q?: string) =>
    request<DatasetSummary[]>(
      `/v1/datasets${q ? `?q=${encodeURIComponent(q)}` : ""}`,
    ),
  dataset: (id: string) => request<DatasetSummary>(`/v1/datasets/${id}`),
  /** Real datasets bundled with scikit-learn, importable into the workspace. */
  datasetSamples: () =>
    request<
      { key: string; name: string; label: string; description: string }[]
    >("/v1/datasets/samples"),
  /** The workspace's copy of a sample (imported on first use). */
  importSample: (key: string) =>
    post<DatasetSummary>(`/v1/datasets/samples/${key}`, {}),
  createDataset: (name: string, description = "", tags: string[] = []) =>
    post<DatasetSummary>("/v1/datasets", { name, description, tags }),
  updateDataset: (
    id: string,
    patch: { name?: string; description?: string; tags?: string[] },
  ) =>
    request<DatasetSummary>(`/v1/datasets/${id}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  /** 409 with `detail.workflows` when saved workflows use it and `confirm` is false. */
  deleteDataset: (id: string, confirm = false) =>
    send<{ deleted: string; freed_bytes: number }>(
      "DELETE",
      `/v1/datasets/${id}${confirm ? "?confirm=true" : ""}`,
      {},
    ),
  datasetUsage: (id: string) =>
    request<{ id: string; name: string; updated: number }[]>(
      `/v1/datasets/${id}/usage`,
    ),
  datasetVersions: (id: string) =>
    request<DatasetVersionSummary[]>(`/v1/datasets/${id}/versions`),
  datasetVersion: (id: string, version: number | "latest") =>
    request<DatasetVersion>(`/v1/datasets/${id}/versions/${version}`),
  datasetRows: (
    id: string,
    version: number | "latest",
    offset: number,
    limit: number,
    query: {
      sort?: string | null;
      order?: "asc" | "desc";
      filters?: RowFilter[];
      signal?: AbortSignal;
    } = {},
  ) => {
    const p = new URLSearchParams({
      offset: String(offset),
      limit: String(limit),
    });
    if (query.sort) {
      p.set("sort", query.sort);
      p.set("order", query.order ?? "asc");
    }
    if (query.filters?.length) p.set("filter", JSON.stringify(query.filters));
    return request<DatasetRows>(
      `/v1/datasets/${id}/versions/${version}/rows?${p}`,
      { signal: query.signal },
    );
  },
  /** What this workspace stores, its limits, and the free quota (Files panel meter). */
  storage: () => request<StorageUse>("/v1/storage"),
  snippets: () => request<Snippet[]>("/v1/snippets"),
  saveSnippet: (body: Omit<Snippet, "id" | "shipped" | "version">) =>
    post<Snippet>("/v1/snippets", body),
  deleteSnippet: (id: string) =>
    send<{ deleted: string }>("DELETE", `/v1/snippets/${id}`, {}),
  datasetBalance: (id: string, version: number | "latest", label: string) =>
    request<ClassBalance>(
      `/v1/datasets/${id}/versions/${version}/balance?label=${encodeURIComponent(label)}`,
    ),
  datasetDownload: (
    id: string,
    version: number | "latest",
    form: "original" | "parquet" = "original",
  ) =>
    request<SignedUrl>(
      `/v1/datasets/${id}/versions/${version}/download?form=${form}`,
    ),
  startUpload: (filename: string, size: number, sha256: string) =>
    post<UploadSession>("/v1/uploads", { filename, size, sha256 }),
  upload: (uploadId: string) =>
    request<UploadSession>(`/v1/uploads/${uploadId}`),
  putUploadPart: (
    uploadId: string,
    n: number,
    body: Blob,
    signal?: AbortSignal,
  ) =>
    request<UploadSession>(`/v1/uploads/${uploadId}/parts/${n}`, {
      method: "PUT",
      body,
      signal,
      headers: { "content-type": "application/octet-stream" },
    }),
  completeUpload: (
    uploadId: string,
    target: { dataset_id?: string; name?: string },
  ) => post<UploadResult>(`/v1/uploads/${uploadId}/complete`, target),
  abortUpload: (uploadId: string) =>
    send<{ aborted: string }>("DELETE", `/v1/uploads/${uploadId}`, {}),

  // -- data sweeps (the whole graph per dataset version × split seed) ------------
  startDataSweep: (body: {
    graph: QStudioGraph;
    node: string;
    versions: (number | "latest")[];
    seeds: number[];
    backends: string[];
    conditions: Record<string, Partial<ConditionSet>>;
    workflow?: WorkflowRef;
  }) =>
    post<{
      sweep_id: string;
      node: string;
      points: { version: number | "latest"; seed: number; run_id: string }[];
    }>("/runs/data-sweep", body),
  dataSweep: (id: string, node: string) =>
    request<{
      sweep_id: string;
      node: string;
      done: boolean;
      points: {
        run_id: string;
        status: string;
        error: string | null;
        version: number | null;
        seed: number | null;
        results: Record<string, number>;
      }[];
    }>(`/runs/data-sweep/${id}?node=${encodeURIComponent(node)}`),

  // -- artifacts ---------------------------------------------------------------
  artifacts: (
    filter: {
      run_id?: string;
      workflow_id?: string;
      kind?: string;
      tag?: string;
      q?: string;
      node?: string;
      since?: number;
      limit?: number;
      offset?: number;
      starred?: boolean;
      pinned?: boolean;
      /** Several kinds, comma-separated. */
      kinds?: string;
    },
    signal?: AbortSignal,
  ) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(filter))
      if (v !== undefined && v !== "") qs.set(k, String(v));
    return request<{ total: number; items: StoredArtifact[] }>(
      `/v1/artifacts?${qs}`,
      { signal },
    );
  },
  /** Rename, tag, pin or star (the recorded name, tags and content never change). */
  patchArtifact: (
    id: string,
    patch: {
      name?: string | null;
      tags?: string[];
      pinned?: boolean;
      starred?: boolean;
    },
  ) =>
    request<StoredArtifact>(`/v1/artifacts/${id}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  /** Several artifacts as one zip (with a manifest of checksums and lineage). */
  artifactsZip: async (
    ids: string[],
  ): Promise<{ blob: Blob; name: string }> => {
    const res = await apiFetch(`${BASE}/v1/artifacts/zip`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ ids }),
    });
    if (!res.ok) throw new ApiError(await responseText(res), res.status);
    const name =
      /filename="([^"]+)"/.exec(
        res.headers.get("content-disposition") ?? "",
      )?.[1] ?? "artifacts.zip";
    return { blob: await res.blob(), name };
  },
  artifact: (id: string) =>
    request<
      StoredArtifact & {
        lineage: ArtifactLineage;
        dependents: ArtifactDependent[];
      }
    >(`/v1/artifacts/${id}`),
  /** The artifact's bytes (previews; up to 2 MB). */
  artifactContent: async (id: string): Promise<Blob> => {
    const res = await apiFetch(`${BASE}/v1/artifacts/${id}/content`);
    if (!res.ok) throw new ApiError(await responseText(res), res.status);
    return res.blob();
  },
  artifactDownload: (id: string, ttl?: number) =>
    request<SignedUrl>(
      `/v1/artifacts/${id}/download${ttl ? `?ttl=${ttl}` : ""}`,
    ),
  artifactLineage: (id: string) =>
    request<{
      artifact: StoredArtifact;
      lineage: ArtifactLineage;
      cached_from: (StoredArtifact | { id: string; missing: true })[];
      same_run: {
        id: string;
        kind: string;
        name: string;
        node: string | null;
        port: string | null;
      }[];
      dependents: ArtifactDependent[];
    }>(`/v1/artifacts/${id}/lineage`),
  artifactRerun: (id: string) =>
    post<{ run_id: string; ir_hash: string; versions_changed: string[] }>(
      `/v1/artifacts/${id}/rerun`,
      {},
    ),
  artifactReproduced: (id: string, runId: string) =>
    request<{
      match: boolean | null;
      artifact: StoredArtifact | null;
      note?: string;
    }>(`/v1/artifacts/${id}/reproduced?run_id=${encodeURIComponent(runId)}`),
  artifactResume: (id: string) =>
    post<{ run_id: string; resumed_from: string[] }>(
      `/v1/artifacts/${id}/resume`,
      {},
    ),
  /** A model artifact as a standalone Qiskit or PennyLane script, or OpenQASM 3: downloaded. */
  exportModel: async (id: string, format: "qiskit" | "pennylane" | "qasm3") => {
    const res = await fetch(
      `${BASE}/v1/artifacts/${id}/export?format=${format}`,
    );
    if (!res.ok) throw new ApiError(await responseText(res), res.status);
    const name =
      /filename="([^"]+)"/.exec(
        res.headers.get("content-disposition") ?? "",
      )?.[1] ?? `model.${format === "qasm3" ? "qasm" : "py"}`;
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    URL.revokeObjectURL(url);
  },
  artifactCompare: (a: string, b: string) =>
    request<ArtifactDiff>(`/v1/artifacts/${a}/compare/${b}`),
  /** 409 with `detail.dependents` unless `confirm`. */
  deleteArtifact: (id: string, confirm = false) =>
    send<{ deleted: string[]; freed_bytes: number }>(
      "DELETE",
      `/v1/artifacts/${id}${confirm ? "?confirm=true" : ""}`,
      {},
    ),
  retention: (workflowId?: string) =>
    request<RetentionPolicy>(
      `/v1/retention${workflowId ? `?workflow_id=${encodeURIComponent(workflowId)}` : ""}`,
    ),
  setRetention: (
    policy: { mode: string; n?: number; days?: number },
    workflowId?: string,
  ) =>
    send<{
      policy: RetentionPolicy;
      enforced: { deleted: string[]; kept: { id: string; reason: string }[] };
    }>("PUT", "/v1/retention", { ...policy, workflow_id: workflowId }),

  /** Stream run events; resolves when the server reports a final status. */
  streamRun(id: string, onEvent: (e: RunEvent) => void): () => void {
    const lost = () =>
      onEvent({ type: "error", message: "Lost connection to the run log." });
    return openSocket(
      `/runs/${id}/log`,
      (ws) => {
        ws.onmessage = (msg) =>
          onEvent(JSON.parse(String(msg.data)) as RunEvent);
        ws.onerror = lost;
      },
      lost,
    );
  },
};
