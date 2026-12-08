import type { RunEvent, RunStatus } from "@/lib/api/client";
import type { RunOrb } from "@/lib/orb-state";
import { useSyncExternalStore } from "react";

/**
 * The live run, for anything outside the editor that wants to feel it. The editor publishes
 * here as its run state changes; readers subscribe with `useRunPulse`.
 */
export type RunPulse = {
  workflowId: string | null;
  status: RunStatus | "idle" | "validating";
  orb: RunOrb | null;
  /** The newest event, with a counter so equal events still register. */
  event: RunEvent | null;
  seq: number;
  /** When the run reached a final status (ms), null while live or idle. */
  finishedAt: number | null;
};

export const RUN_PULSE_EVENT = "qstudio:run-pulse";

const IDLE: RunPulse = {
  workflowId: null,
  status: "idle",
  orb: null,
  event: null,
  seq: 0,
  finishedAt: null,
};

let current: RunPulse = IDLE;
const listeners = new Set<() => void>();

const FINAL = new Set<string>(["succeeded", "failed", "cancelled", "blocked"]);

/** The editor's run state, as it changes. */
export function publishRunPulse(
  next: Omit<RunPulse, "seq" | "finishedAt">,
): void {
  const final = FINAL.has(next.status);
  const changed =
    next.status !== current.status ||
    next.workflowId !== current.workflowId ||
    next.event !== current.event ||
    next.orb?.state !== current.orb?.state ||
    next.orb?.outcome !== current.orb?.outcome;
  if (!changed) return;
  current = {
    ...next,
    seq: current.seq + 1,
    finishedAt: final
      ? FINAL.has(current.status)
        ? current.finishedAt
        : Date.now()
      : null,
  };
  for (const l of listeners) l();
  if (typeof window !== "undefined")
    window.dispatchEvent(new CustomEvent(RUN_PULSE_EVENT, { detail: current }));
}

/** Nothing running (the editor unmounted). */
export function clearRunPulse(): void {
  if (current === IDLE) return;
  current = { ...IDLE, seq: current.seq + 1 };
  for (const l of listeners) l();
}

export function readRunPulse(): RunPulse {
  return current;
}

export function useRunPulse(): RunPulse {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
    () => IDLE,
  );
}

/** Tests: back to idle. */
export function resetRunPulse(): void {
  current = IDLE;
}
