import type { RunRecord, RunStatus } from "@/lib/api/client";
import { type SimTarget, storedFieldRefs } from "@/lib/simulation";

/**
 * Opening a simulation's results on its own when a run the person started in
 * this tab finishes: the Simulation window when the run stored frames
 * (a diverged run keeps the frames from before it, Phase 2.0 M5), otherwise
 * the run's Results. Only workflows with a multiphysics solver do this; other
 * workflows keep their behaviour (results stay where they are).
 */

/** Node types that run a multiphysics solver (qstudio_nodes/library/physics.py). */
export const SIMULATION_NODE_TYPES: ReadonlySet<string> = new Set([
  "lbm_flow",
  "lbm_thermal_flow",
  "lbm_species",
  // a benchmark case or a heater-placement sweep (it runs the solver itself)
  "field_metrics",
]);

type GraphLike = {
  nodes: { type: string; params?: Record<string, unknown> | null }[];
};

/** Whether the graph (or a composite inside it) holds a multiphysics solver node. */
export function hasSimulationNode(
  graph: GraphLike | null | undefined,
): boolean {
  for (const node of graph?.nodes ?? []) {
    if (SIMULATION_NODE_TYPES.has(node.type)) return true;
    const inner = node.params?.graph as GraphLike | undefined;
    if (inner && Array.isArray(inner.nodes) && hasSimulationNode(inner))
      return true;
  }
  return false;
}

export type AutoOpenTarget =
  | {
      kind: "simulation";
      sim: SimTarget;
      outcome: "succeeded" | "diverged";
      message: string;
    }
  | {
      kind: "results";
      outcome: "succeeded" | "failed";
      message: string;
    };

/**
 * Where a finished run's results open, or null when nothing opens on its own
 * (not a simulation workflow, still going, cancelled, paused, or blocked by
 * the checks before it ran: the run bar already shows those).
 */
export function autoOpenTarget(
  record: Pick<RunRecord, "id" | "status" | "error" | "result">,
  simulationWorkflow: boolean,
): AutoOpenTarget | null {
  if (!simulationWorkflow) return null;
  const status: RunStatus = record.status;
  if (status !== "succeeded" && status !== "failed") return null;
  const refs = storedFieldRefs(record);
  // A diverged solver's frame set first: that is the one worth looking at.
  const ref = refs.find((r) => r.ref.diverged) ?? refs[0];
  if (ref) {
    const diverged = status === "failed" || !!ref.ref.diverged;
    const step = ref.ref.diverged?.step;
    return {
      kind: "simulation",
      outcome: diverged ? "diverged" : "succeeded",
      sim: {
        runId: record.id,
        node: ref.node,
        title: `${ref.node} · simulation`,
      },
      message: diverged
        ? `Simulation diverged${step !== undefined ? ` at step ${step}` : ""}: its stored frames are open`
        : "Simulation finished: its frames are open",
    };
  }
  return status === "succeeded"
    ? {
        kind: "results",
        outcome: "succeeded",
        message: "Simulation finished: its results are open",
      }
    : {
        kind: "results",
        outcome: "failed",
        message: `Simulation failed${record.error ? `: ${record.error}` : ""}`,
      };
}

/** The toast's words when the results are not opened for the person. */
export function finishedLabel(target: AutoOpenTarget): string {
  if (target.outcome === "failed") return "Simulation failed";
  if (target.outcome === "diverged") return "Simulation diverged";
  return "Simulation finished";
}

/**
 * Whether opening now would take the person away from what they are doing:
 * they moved to another view since pressing Run, the tab is in the
 * background, or another dialog or menu is open.
 */
export function mayTakeFocus(
  startedOn: string,
  nowOn: string,
  doc: Document | null = typeof document === "undefined" ? null : document,
): boolean {
  if (startedOn !== nowOn) return false;
  if (!doc) return true;
  if (doc.visibilityState === "hidden") return false;
  return !doc.querySelector(
    '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]',
  );
}
