import { batteriesChanged } from "@/hooks/use-batteries";
import {
  ApiError,
  type BackendInfo,
  type BatteryRefusal,
  type ConditionSet,
  type Diagnostic,
  type RunEvent,
  type RunRecord,
  type RunStatus,
  type SweepSpec,
  type WorkflowRef,
  api,
  batteryRefusal,
} from "@/lib/api/client";
import { appendOutput } from "@/lib/output";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { useCallback, useEffect, useRef, useState } from "react";

export type RunState = {
  status: RunStatus | "idle" | "validating";
  events: RunEvent[];
  record: RunRecord | null;
  diagnostics: Diagnostic[];
  error: string | null;
  /** The backend the current run was sent to. */
  backend: string | null;
  /** The current run's id, once started. */
  runId: string | null;
  /** Why the server refused to start it (plan, battery, budget, QPU confirmation). */
  refusal: BatteryRefusal | null;
  /** The refusal answered a resume (a paused real-hardware loop): confirming resumes that run. */
  refusalOnResume?: boolean;
};

/** The run settings the run bar and the Run view share. */
export type RunSettings = {
  backend: string;
  overrides: Partial<ConditionSet>;
  sweep: SweepSpec | null;
  /** Estimated-fidelity target: compilers are compared and the cheapest that meets it is used. */
  fidelityTarget: number | null;
};

/** A blocked run's located problems as diagnostics (for the canvas and the notebook). */
function blockedState(record: RunRecord): Partial<RunState> {
  const items = (record.checks?.stages ?? []).flatMap((st) =>
    st.items.filter((i) => i.status === "error" || i.status === "warning"),
  );
  return {
    diagnostics: items.map((i) => ({
      code: i.check,
      message: i.message,
      severity: i.status === "error" ? "error" : "warning",
      ...(i.node ? { node: i.node } : {}),
      ...(i.edge ? { edge: i.edge } : {}),
      ...(i.fix ? { fix: i.fix as Diagnostic["fix"] } : {}),
    })),
  };
}

const IDLE: RunState = {
  status: "idle",
  backend: null,
  runId: null,
  refusal: null,
  events: [],
  record: null,
  diagnostics: [],
  error: null,
};

/**
 * One workflow's run lifecycle against the backend: validate → start → stream
 * the log over WebSocket → fetch the final record. Owned by the workflow
 * editor so Run and Results read the same state.
 */
export function useQStudioRun() {
  const [state, setState] = useState<RunState>(IDLE);
  const [backends, setBackends] = useState<BackendInfo[] | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const close = useRef<(() => void) | null>(null);

  const loadBackends = useCallback(() => {
    setBackendError(null);
    api
      .backends()
      .then(setBackends)
      .catch((e: Error) => setBackendError(e.message));
  }, []);

  useEffect(() => {
    loadBackends();
    return () => close.current?.();
  }, [loadBackends]);

  /** Stream an already-started run's log, then fetch its record. */
  const follow = useCallback(
    (
      run_id: string,
      diagnostics: Diagnostic[],
      first: RunState["status"] = "running",
    ) => {
      setState((s) => ({ ...s, status: first, diagnostics, runId: run_id }));
      // The Output tab's "Runs" channel: what the run itself reported, as it arrives.
      const tag = `run ${run_id.slice(-8)}`;
      appendOutput("Runs", `${tag}: started`);
      close.current = api.streamRun(run_id, (event) => {
        if (event.type !== "status" && event.message)
          appendOutput(
            "Runs",
            `${tag} ${event.type}: ${event.message}`,
            event.type === "error" ? "error" : "info",
          );
        if (event.type === "status") {
          batteriesChanged();
          api
            .run(run_id)
            .then((record) => {
              appendOutput(
                "Runs",
                `${tag}: ${record.status}${record.error ? ` (${record.error})` : ""}`,
                record.status === "failed" ? "error" : "info",
              );
              return record;
            })
            .then((record) =>
              setState((s) => ({
                ...s,
                record,
                status: record.status,
                error: record.error,
                ...(record.status === "blocked" ? blockedState(record) : {}),
              })),
            )
            .catch((e: Error) =>
              setState((s) => ({ ...s, status: "failed", error: e.message })),
            );
          return;
        }
        setState((s) => ({
          ...s,
          events: [...s.events, event],
          // The checks passed and the run is queued: from here it is an ordinary run.
          ...(s.status === "checking" &&
          (event.type === "queued" ||
            event.type === "cache_hit" ||
            (event.type === "pipeline" && event.stage === "execute"))
            ? { status: "queued" as const }
            : {}),
          ...(event.type === "running" &&
          (s.status === "checking" || s.status === "queued")
            ? { status: "running" as const }
            : {}),
        }));
      });
    },
    [],
  );

  /**
   * Attach to a run that already exists (the Run page after a reload or a shared
   * link): its record first, then, unless it has finished, its live log, which
   * the server replays from the start.
   */
  const attach = useCallback(
    async (runId: string) => {
      close.current?.();
      setState({ ...IDLE, status: "checking", runId });
      try {
        const record = await api.run(runId);
        const done = ["succeeded", "failed", "cancelled", "blocked", "paused"];
        const base = {
          ...IDLE,
          runId,
          record,
          backend: record.backends?.[0] ?? null,
          status: record.status,
          error: record.error,
          ...(record.status === "blocked" ? blockedState(record) : {}),
        };
        if (done.includes(record.status)) setState(base);
        else {
          setState({ ...base, record: null });
          follow(runId, base.diagnostics ?? [], record.status);
        }
        return record;
      } catch (e) {
        setState({
          ...IDLE,
          runId,
          status: "failed",
          error: (e as Error).message,
        });
        return null;
      }
    },
    [follow],
  );

  /** Re-run a stored run exactly (same IR, config and seeds). */
  const rerun = useCallback(
    async (runId: string) => {
      close.current?.();
      setState({ ...IDLE, status: "validating" });
      try {
        const res = await api.rerun(runId);
        const original = await api.run(runId);
        setState((s) => ({ ...s, backend: original.backends?.[0] ?? null }));
        follow(res.run_id, []);
        return res;
      } catch (e) {
        setState({
          ...IDLE,
          status: "failed",
          error: (e as Error).message,
          refusal: batteryRefusal(e),
        });
        return null;
      }
    },
    [follow],
  );

  /**
   * Start a run. Every run goes through the checks first (Build → Validate →
   * Debug checks → Compile → Cost gate → Execute, on the server); the run
   * exists from the first moment and its stepper streams on its event log.
   * The fidelity target and approximation tolerance come from the run settings.
   */
  const start = useCallback(
    async (
      graph: QStudioGraph,
      backend: string,
      conditions: Partial<ConditionSet>,
      workflow?: WorkflowRef,
      /** Recompute even when an identical seeded run is cached. */
      noCache = false,
      /** The exact drain the user confirmed for a costly run. */
      confirmDrain?: number,
      /** Run one circuit stage at every point of this sweep. */
      sweep?: SweepSpec | null,
      /** Run only up to the stage holding this node (a notebook cell). */
      stopAfter?: string | null,
      /** Allow approximate compression within this tolerance (when no compiler meets the target). */
      allowApproximate?: number | null,
    ) => {
      close.current?.();
      setState({ ...IDLE, status: "checking", backend });
      try {
        const { run_id } = await api.startRun(
          graph,
          [backend],
          { [backend]: conditions },
          workflow,
          noCache,
          confirmDrain,
          sweep,
          stopAfter,
          {
            fidelity_target: settingsRef.current.fidelityTarget,
            allow_approximate: allowApproximate ?? null,
          },
        );
        lastStart.current = {
          graph,
          backend,
          conditions,
          workflow,
          noCache,
          sweep,
          stopAfter,
        };
        follow(run_id, [], "checking");
      } catch (e) {
        const err = e as ApiError;
        const refusal = batteryRefusal(e);
        setState({
          ...IDLE,
          backend,
          // A drain to confirm is a question, not a failure.
          status: refusal?.code === "confirm_drain" ? "idle" : "failed",
          error: refusal?.code === "confirm_drain" ? null : err.message,
          refusal,
          diagnostics: err instanceof ApiError ? err.diagnostics : [],
        });
      }
    },
    [follow],
  );

  // What the run bar's green Run and the Run view share: backend, conditions, sweep, fidelity target.
  const [settings, setSettingsState] = useState<RunSettings>({
    backend: "menos",
    overrides: {},
    sweep: null,
    fidelityTarget: null,
  });
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const setSettings = useCallback(
    (patch: Partial<RunSettings>) =>
      setSettingsState((s) => ({ ...s, ...patch })),
    [],
  );
  useEffect(() => {
    if (backends?.length && !backends.some((b) => b.name === settings.backend))
      setSettings({
        backend: backends.find((b) => b.available)?.name ?? backends[0].name,
      });
  }, [backends, settings.backend, setSettings]);

  /** The last start's arguments, so a blocked run can be retried with an option (confirm, approximate…). */
  const lastStart = useRef<{
    graph: QStudioGraph;
    backend: string;
    conditions: Partial<ConditionSet>;
    workflow?: WorkflowRef;
    noCache: boolean;
    sweep?: SweepSpec | null;
    stopAfter?: string | null;
  } | null>(null);

  /** Run again after a blocked run, with what the user chose (confirm the cost, allow approximation). */
  const retry = useCallback(
    (opts: { confirmDrain?: number; allowApproximate?: number }) => {
      const l = lastStart.current;
      if (!l) return;
      void start(
        l.graph,
        l.backend,
        l.conditions,
        l.workflow,
        l.noCache,
        opts.confirmDrain,
        l.sweep,
        l.stopAfter,
        opts.allowApproximate,
      );
    },
    [start],
  );

  /** Ask the server to stop the current run; the log reports the outcome. */
  const cancel = useCallback(async () => {
    const id = state.runId;
    if (!id) return;
    try {
      await api.cancelRun(id);
    } catch (e) {
      setState((s) => ({ ...s, error: (e as Error).message }));
    }
  }, [state.runId]);

  /** Pause a running loop at its next iteration (it keeps a checkpoint). */
  const pause = useCallback(async () => {
    const id = state.runId;
    if (!id) return;
    try {
      await api.pauseRun(id);
    } catch (e) {
      setState((s) => ({ ...s, error: (e as Error).message }));
    }
  }, [state.runId]);

  /** Continue a paused (or cancelled) run from its loop checkpoints. A real-hardware loop first answers with
   * its cost to confirm; resuming with that figure records the person's approval and resumes. */
  const resume = useCallback(
    async (confirmDrain?: number) => {
      const id = state.runId;
      if (!id) return;
      try {
        await api.resumeRun(id, confirmDrain);
        setState((s) => ({
          ...s,
          error: null,
          record: null,
          refusal: null,
          refusalOnResume: false,
        }));
        follow(id, state.diagnostics);
      } catch (e) {
        const refusal = batteryRefusal(e);
        setState((s) => ({
          ...s,
          error:
            refusal?.code === "confirm_drain" ? null : (e as Error).message,
          refusal,
          refusalOnResume: refusal?.code === "confirm_drain",
        }));
      }
    },
    [state.runId, state.diagnostics, follow],
  );

  const reset = useCallback(() => {
    close.current?.();
    setState(IDLE);
  }, []);

  return {
    state,
    start,
    attach,
    /** Whether the last start ran the whole workflow (not one notebook cell). */
    lastWasWhole: () => !lastStart.current?.stopAfter,
    retry,
    settings,
    setSettings,
    rerun,
    cancel,
    pause,
    resume,
    reset,
    backends,
    backendError,
    loadBackends,
  };
}

export type QStudioRun = ReturnType<typeof useQStudioRun>;
