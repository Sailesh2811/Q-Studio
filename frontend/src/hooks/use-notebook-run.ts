import type { FlowState } from "@/components/flow/studio-flow-canvas";
import type { CellRun } from "@/components/notebook/code-cell";
import type { QStudioRun } from "@/hooks/use-qstudio-run";
import { type RunEvent, type WorkflowRef, api } from "@/lib/api/client";
import type { Cell } from "@/lib/notebook/cells";
import { flatCells } from "@/lib/notebook/cells";
import {
  type CellOutput,
  cellOutputs,
  contentKeys,
  dependencies,
  executedPaths,
  outputsByNode,
  stageMessages,
  stageOf,
  upstream,
} from "@/lib/notebook/run-state";
import { executingNodes, runOrb } from "@/lib/orb-state";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export type RunMode = "cell" | "above" | "below" | "all";

/** What one cell got from the last run that included it. */
type Ran = {
  count: number;
  key: string;
  outputs: CellOutput[];
  /** The outputs are another node's in the same stage (e.g. its Measure). */
  from?: string;
  stage?: string;
  messages: RunEvent[];
  /** The run these outputs came from (its artifacts are saved under it). */
  runId?: string;
};

export type Connection = "connected" | "busy" | "disconnected" | "checking";

const ACTIVE = new Set(["validating", "checking", "queued", "running"]);

/**
 * Running from the notebook, through the same run as the Run view (validate,
 * queue, sandboxed worker, Battery metering). "Run this cell" sends
 * `stop_after` = the cell's node: the server runs it and what it depends on,
 * reusing unchanged stages from the stage cache.
 */
export function useNotebookRun({
  run,
  graph,
  root,
  cells,
  workflow,
  active: visible,
}: {
  run: QStudioRun;
  graph: QStudioGraph;
  root: FlowState;
  cells: Cell[];
  workflow: WorkflowRef;
  /** The Code view is on screen: only then is the connection polled. */
  active: boolean;
}) {
  const [backend, setBackend] = useState<string>("menos");
  const [ran, setRan] = useState<Record<string, Ran>>({});
  const counter = useRef(0);
  const started = useRef<{
    keys: Map<string, string>;
    target: string | null;
    runId?: string;
  } | null>(null);
  const [pending, setPending] = useState<Set<string>>(new Set());

  const { backends } = run;
  useEffect(() => {
    if (
      backends?.length &&
      !backends.some((b) => b.name === backend && b.available)
    )
      setBackend(backends.find((b) => b.available)?.name ?? backends[0].name);
  }, [backends, backend]);

  const deps = useMemo(() => dependencies(root), [root]);
  const keys = useMemo(() => contentKeys(root), [root]);
  const nodeCells = useMemo(
    () => flatCells(cells).filter((c) => c.kind !== "text"),
    [cells],
  );

  const start = useCallback(
    (
      path: string | null,
      mode: RunMode,
      { noCache = false }: { noCache?: boolean } = {},
    ) => {
      let target: string | null = null;
      if (mode === "cell") target = path;
      else if (mode === "above") {
        const i = nodeCells.findIndex((c) => c.path === path);
        if (i <= 0) return;
        target = nodeCells[i - 1].path;
      }
      // "below" and "all" run the whole graph; what is unchanged above comes
      // from the stage cache. "below" expects new output from the cell on.
      const from =
        mode === "below"
          ? Math.max(
              0,
              nodeCells.findIndex((c) => c.path === path),
            )
          : 0;
      const wanted = target
        ? nodeCells.filter((c) => {
            const up = new Set<string>();
            const stack = [target as string];
            while (stack.length) {
              const p = stack.pop() as string;
              if (up.has(p)) continue;
              up.add(p);
              for (const d of deps.get(p) ?? []) stack.push(d);
            }
            return up.has(c.path) || c.path.startsWith(`${target}/`);
          })
        : nodeCells.slice(from);
      setPending(new Set(wanted.map((c) => c.path)));
      started.current = { keys, target };
      run.start(graph, backend, {}, workflow, noCache, undefined, null, target);
    },
    [nodeCells, deps, keys, graph, backend, workflow, run],
  );

  // A finished run: number the cells it ran (in reading order), keep their outputs.
  const { status, record, events, runId } = run.state;
  useEffect(() => {
    if (!record || !started.current || started.current.runId === record.id)
      return;
    if (record.status !== "succeeded" && record.status !== "failed") return;
    const at = started.current;
    at.runId = record.id;
    setPending(new Set());
    const outputs = outputsByNode(record);
    // Stage events say what ran; a run served whole from the result cache
    // has none, so its outputs (and what they needed) count too.
    const executed = new Set([
      ...executedPaths(record.events?.length ? record.events : events, deps),
      ...upstream(deps, outputs.keys()),
    ]);
    const allEvents = record.events?.length ? record.events : events;
    // Numbered here, not in the state updater (which may run twice).
    const next: Record<string, Ran> = {};
    for (const c of nodeCells) {
      if (!executed.has(c.path)) continue;
      counter.current += 1;
      const stage =
        stageOf(allEvents, c.path, deps) ?? outputs.get(c.path)?.[0]?.stage;
      const shown = cellOutputs(outputs, stage, c.path);
      next[c.path] = {
        count: counter.current,
        key: at.keys.get(c.path) ?? "",
        ...shown,
        stage,
        messages: stageMessages(allEvents, new Set(stage ? [stage] : [])),
        runId: record.id,
      };
    }
    setRan((prev) => ({ ...prev, ...next }));
  }, [record, events, deps, nodeCells]);

  const active = ACTIVE.has(status);
  const executing = useMemo(
    () => new Set(executingNodes(status, events)),
    [status, events],
  );
  const orb = useMemo(() => runOrb(status, events), [status, events]);

  const cellRun = useCallback(
    (path: string): CellRun => {
      const r = ran[path];
      const runningHere =
        active &&
        [...executing].some((p) => p === path || p.startsWith(`${path}/`));
      return {
        ...(runningHere && orb ? { orb: orb.state } : {}),
        queued: active && !runningHere && pending.has(path),
        count: r?.count,
        stale: !!r && r.key !== keys.get(path),
      };
    },
    [ran, active, executing, orb, pending, keys],
  );

  const result = useCallback((path: string) => ran[path], [ran]);

  // Connection: the API's health, polled; busy while this notebook's run is live.
  const [reachable, setReachable] = useState<boolean | null>(null);
  useEffect(() => {
    if (!visible) return;
    let live = true;
    let timer: number | undefined;
    const check = () => {
      const controller = new AbortController();
      const abort = window.setTimeout(() => controller.abort(), 5000);
      api
        .health(controller.signal)
        .then(() => live && setReachable(true))
        .catch(() => live && setReachable(false))
        .finally(() => {
          window.clearTimeout(abort);
          if (live) timer = window.setTimeout(check, 15_000);
        });
    };
    check();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [visible]);
  // Re-check right after each run ends.
  useEffect(() => {
    if (!active && status !== "idle")
      api
        .health()
        .then(() => setReachable(true))
        .catch(() => setReachable(false));
  }, [active, status]);

  const connection: Connection =
    reachable === null
      ? "checking"
      : !reachable
        ? "disconnected"
        : active
          ? "busy"
          : "connected";

  // Batteries this session's notebook runs drained (the run's drain events).
  const drained = useRef<Record<string, number>>({});
  for (const e of events)
    if (e.type === "drain" && runId && typeof e.total_micro === "number")
      drained.current[runId] = e.total_micro;
  const sessionMicro = Object.values(drained.current).reduce(
    (a, b) => a + b,
    0,
  );

  return {
    start,
    stop: run.cancel,
    active,
    /** The live run's events (progress, logs), as they stream. */
    events,
    status,
    error: run.state.error,
    diagnostics: run.state.diagnostics,
    refusal: run.state.refusal,
    cellRun,
    result,
    backend,
    setBackend,
    backends: backends ?? [],
    connection,
    sessionMicro,
  };
}

export type NotebookRun = ReturnType<typeof useNotebookRun>;
