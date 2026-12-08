import type {
  RunEvent,
  RunPhase,
  RunStatus,
} from "@/lib/api/client";
import {
  type OrbOutcome,
  type OrbProgress,
  type OrbState,
  orbLabel,
} from "@qstudio/q-orbs";

/**
 * The one place where platform events become Q-Orb states. An orb plays only
 * while the work it shows is happening: these functions return null when
 * nothing is running, and a final (still) frame once a run has ended.
 */

/** Node types whose circuits work by interference (amplitude amplification, Fourier transforms). */
const INTERFERENCE = new Set([
  "grover",
  "qft",
  "iqft",
  "qpe",
  "bernstein_vazirani",
  "shor",
  "amplitude_estimation",
]);

/** What each event means for the orb: a state, "phase" (read the event's phase), or nothing. */
export const ORB_FOR_EVENT: Record<
  RunEvent["type"],
  OrbState | "phase" | "outcome" | "pipeline" | null
> = {
  queued: "queued",
  running: null,
  phase: "phase",
  run_start: null,
  warning: null,
  boundary: null,
  stage_start: null,
  compiled: null,
  log: null,
  stage_end: null,
  run_end: null,
  error: "outcome",
  cache_hit: "cached",
  cancelled: "outcome",
  drain: null,
  engine_fallback: null,
  iteration: "optimizing",
  paused: "outcome",
  resumed: "queued",
  sweep_point: "sweeping",
  progress: null,
  pipeline: "pipeline",
  assertion: null,
  status: "outcome",
};

export function orbForPhase(
  phase: RunPhase,
  nodeTypes: string[] = [],
  nodes = 0,
): OrbState {
  switch (phase) {
    case "compiling":
      return "compiling";
    case "routing":
      return "routing";
    case "measuring":
      return "measuring";
    case "verifying":
      return "verifying";
    case "simulating":
      if (nodeTypes.some((t) => INTERFERENCE.has(t))) return "interfering";
      // A coherent composition of several blocks in one circuit.
      if (nodes >= 2) return "entangling";
      return "superposing";
  }
}

export type RunOrb = {
  state: OrbState;
  outcome: OrbOutcome | null;
  progress?: OrbProgress;
  /** The stage the orb is about, when it is about one. */
  stage?: string;
  label: string;
};

const OUTCOME: Record<
  "succeeded" | "failed" | "cancelled" | "paused",
  OrbOutcome
> = {
  succeeded: "success",
  failed: "failure",
  cancelled: "warning",
  paused: "warning",
};

/**
 * The orb for a run, from its status and events. Null when nothing runs and
 * nothing has run (idle): no orb plays without a live job.
 */
/** The orb for each check stage (Build → Validate → Debug checks → Compile → Cost gate → Execute). */
const PIPELINE_ORB: Record<string, { state: OrbState; label: string }> = {
  build: { state: "building", label: "Building the graph…" },
  validate: { state: "building", label: "Validating…" },
  checks: { state: "verifying", label: "Running the debug checks…" },
  compile: { state: "compiling", label: "Compiling…" },
  cost: { state: "building", label: "Estimating the cost…" },
  execute: { state: "queued", label: "Starting…" },
};

export function runOrb(
  status: RunStatus | "idle" | "validating",
  events: readonly RunEvent[],
): RunOrb | null {
  if (status === "idle") return null;
  if (status === "validating")
    return { state: "building", outcome: null, label: "Building the graph…" };
  let current: RunOrb = { state: "queued", outcome: null, label: "Queued…" };
  for (const e of events) {
    const kind = ORB_FOR_EVENT[e.type];
    if (kind === "phase" && e.phase) {
      const state = orbForPhase(e.phase, e.node_types, e.nodes?.length ?? 0);
      current = {
        state,
        outcome: null,
        stage: e.stage,
        label: orbLabel(state),
      };
    } else if (kind === "queued") {
      current = {
        state: "queued",
        outcome: null,
        label: e.no_worker
          ? "Waiting for a worker"
          : e.position != null && e.position > 0
            ? `Queued: ${e.position} ahead`
            : "Queued…",
      };
    } else if (kind === "optimizing" && e.i !== undefined) {
      current = {
        state: "optimizing",
        outcome: null,
        stage: e.stage,
        progress: { done: e.i, total: e.max_iters },
        label: `Optimizing: iteration ${e.i}${e.max_iters ? ` of up to ${e.max_iters}` : ""}`,
      };
    } else if (kind === "sweeping" && e.total !== undefined) {
      current = {
        state: "sweeping",
        outcome: null,
        stage: e.stage,
        progress: { done: e.done ?? 0, total: e.total },
        label: `Sweeping: ${e.done ?? 0} of ${e.total} points${e.cached ? ` (${e.cached} from the cache)` : ""}`,
      };
    } else if (kind === "cached") {
      current = { state: "cached", outcome: null, label: "Served from cache" };
    } else if (kind === "pipeline" && e.status === "running") {
      // The checks before a run: each stage has the orb of what it really does.
      const step = PIPELINE_ORB[e.stage ?? ""];
      if (step)
        current = { state: step.state, outcome: null, label: step.label };
    }
  }
  if (status === "blocked")
    return { ...current, outcome: "failure", label: "Stopped by the checks" };
  if (
    status === "succeeded" ||
    status === "failed" ||
    status === "cancelled" ||
    status === "paused"
  ) {
    const label =
      status === "succeeded"
        ? current.state === "cached"
          ? "Served from cache"
          : "Run succeeded"
        : status === "failed"
          ? "Run failed"
          : status === "paused"
            ? "Run paused: resume continues from the checkpoint"
            : "Run cancelled";
    return { ...current, outcome: OUTCOME[status], label };
  }
  return current;
}

/**
 * The graph nodes of the stage executing right now (IR paths, e.g.
 * "diff/core/blk"), or an empty list when none is.
 */
export function executingNodes(
  status: RunStatus | "idle" | "validating",
  events: readonly RunEvent[],
): string[] {
  if (status !== "running") return [];
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.type === "stage_end" || e.type === "run_end") return [];
    if (e.nodes?.length) return e.nodes;
  }
  return [];
}

/** Canvas node ids, in the composite being viewed (`scope`), for IR paths. */
export function nodesInScope(
  paths: readonly string[],
  scope: readonly string[],
): Set<string> {
  const out = new Set<string>();
  for (const p of paths) {
    const parts = p.split("/");
    if (parts.length > scope.length && scope.every((s, i) => parts[i] === s))
      out.add(parts[scope.length]);
  }
  return out;
}
