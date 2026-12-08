import type { FlowState } from "@/components/flow/studio-flow-canvas";
import { OutputViews } from "@/components/notebook/viz/output-views";
import { useQStudioRun } from "@/hooks/use-qstudio-run";
import type { SweepResult, WorkflowRef } from "@/lib/api/client";
import type { Op } from "@/lib/circuit-model";
import { cn } from "@/lib/cn";
import type { NodeCell } from "@/lib/notebook/cells";
import {
  ANGLE_POINTS,
  type Control,
  applyControls,
  controlsFor,
  snapAngle,
  unchanged,
} from "@/lib/notebook/interact";
import {
  type CellOutput,
  cellOutputs,
  dependencies,
  outputsByNode,
  stageOf,
} from "@/lib/notebook/run-state";
import { executingNodes, runOrb } from "@/lib/orb-state";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import type { FlowNodeData } from "@/types";
import { QOrb } from "@qstudio/q-orbs/react";
import { Check, RotateCcw, SlidersHorizontal } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

/** A computed θ sweep along one angle, the other values held fixed. */
type Sweep = { axis: string; base: string; result: SweepResult };

const DEBOUNCE_MS = 350;

/**
 * "What if?" for one cell, like a notebook's interact(): the node's own
 * settings as sliders, toggles and choices, found from its manifest. Moving
 * one re-runs the cell (and what it needs) on the notebook's simulator and
 * redraws the output; the graph is not changed until "Apply to node". A
 * circuit's θ angles are computed as a sweep once, then scrub instantly.
 */
export function InteractPanel({
  cell,
  root,
  graphWith,
  backend,
  workflow,
  onApply,
  portKind,
}: {
  cell: NodeCell;
  root: FlowState;
  /** The whole graph with this node's params replaced. */
  graphWith: (params: Record<string, unknown>) => QStudioGraph;
  backend: string;
  workflow: WorkflowRef;
  onApply: (params: Record<string, unknown>) => void;
  portKind: (port: string) => string;
}) {
  const params = (cell.node.data as FlowNodeData).params ?? {};
  const controls = useMemo(
    () => controlsFor(cell.node, cell.inputs),
    [cell.node, cell.inputs],
  );
  const [values, setValues] = useState<Record<string, unknown>>({});
  const run = useQStudioRun();
  const deps = useMemo(() => dependencies(root), [root]);
  const [sweeps, setSweeps] = useState<Record<string, Sweep>>({});
  const pendingSweep = useRef<{ axis: string; base: string } | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const nodeId = cell.path;

  // The node changed under the panel (code edit, Flow, undo): start from it again.
  const paramsKey = JSON.stringify(params);
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset when the node changes
  useEffect(() => {
    setValues({});
    setSweeps({});
  }, [paramsKey]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const whatIf = useCallback(
    (next: Record<string, unknown>) =>
      graphWith(applyControls(params, controls, next)),
    [graphWith, params, controls],
  );

  const runLive = (next: Record<string, unknown>) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      pendingSweep.current = null;
      run.start(
        whatIf(next),
        backend,
        {},
        workflow,
        false,
        undefined,
        null,
        cell.path,
      );
    }, DEBOUNCE_MS);
  };

  /** Other angles' values: a sweep along one angle is valid while these hold. */
  const baseKey = (axis: string, v: Record<string, unknown>) =>
    JSON.stringify(
      controls
        .filter((c) => c.kind === "angle" && c.param !== axis)
        .map((c) => v[c.param] ?? c.value),
    );

  const startSweep = (axis: string) => {
    if (sweeps[axis]?.base === "unsweepable") return;
    const base = baseKey(axis, values);
    if (
      sweeps[axis]?.base === base ||
      (pendingSweep.current?.axis === axis &&
        pendingSweep.current.base === base)
    )
      return;
    pendingSweep.current = { axis, base };
    window.clearTimeout(timer.current);
    run.start(whatIf(values), backend, {}, workflow, false, undefined, {
      params: {
        [`${nodeId}.${axis}`]: {
          range: { start: -Math.PI, stop: Math.PI, num: ANGLE_POINTS },
        },
      },
    });
  };

  // A finished sweep becomes scrubbable.
  const { record, status, events } = run.state;
  // biome-ignore lint/correctness/useExhaustiveDependencies: reacts to a finished run only
  useEffect(() => {
    const want = pendingSweep.current;
    if (!want || !record) return;
    if (record.status === "failed" || record.status === "cancelled") {
      // Not sweepable here (e.g. an angle inside a training loop): run it live instead.
      pendingSweep.current = null;
      setSweeps((m) => ({
        ...m,
        [want.axis]: {
          axis: want.axis,
          base: "unsweepable",
          result: {
            axes: [],
            points: [],
            total: 0,
            space: 0,
            computed: 0,
            cached: 0,
            resumed: 0,
            per_point_ms: null,
          },
        },
      }));
      runLive(values);
      return;
    }
    if (record.status !== "succeeded") return;
    const swept = record.result?.stages.find((s) => s.sweep)?.sweep;
    if (!swept) return;
    pendingSweep.current = null;
    setSweeps((m) => ({
      ...m,
      [want.axis]: { axis: want.axis, base: want.base, result: swept },
    }));
  }, [record]);

  const change = (c: Control, v: unknown) => {
    const next = { ...values, [c.param]: v };
    setValues(next);
    if (c.kind === "angle") {
      const sweep = sweeps[c.param];
      if (sweep && sweep.base === baseKey(c.param, next)) return; // scrubbing a computed sweep
      if (sweep?.base !== "unsweepable") {
        startSweep(c.param);
        return;
      }
    }
    runLive(next);
  };

  // What to draw: the computed sweep point for the angle being scrubbed, else the last live run.
  // biome-ignore lint/correctness/useExhaustiveDependencies: baseKey reads controls
  const angleShown = useMemo(() => {
    for (const c of controls) {
      if (c.kind !== "angle") continue;
      const sweep = sweeps[c.param];
      if (!sweep || sweep.base !== baseKey(c.param, values)) continue;
      const v = Number(values[c.param] ?? c.value);
      const name = sweep.result.axes[0]?.name;
      const point = sweep.result.points.reduce((best, p) =>
        Math.abs((p.values[name] ?? 0) - v) <
        Math.abs((best.values[name] ?? 0) - v)
          ? p
          : best,
      );
      return { point, name };
    }
    return null;
  }, [controls, sweeps, values]);

  const live = useMemo(() => {
    if (!record?.result || pendingSweep.current) return null;
    const byNode = outputsByNode(record);
    const stage =
      stageOf(
        record.events?.length ? record.events : events,
        cell.path,
        deps,
      ) ?? byNode.get(cell.path)?.[0]?.stage;
    return cellOutputs(byNode, stage, cell.path);
  }, [record, events, deps, cell.path]);

  const shown = useMemo((): {
    outputs: CellOutput[];
    from?: string;
    note: string;
  } | null => {
    if (angleShown) {
      const byNode = new Map<string, CellOutput[]>();
      for (const [key, value] of Object.entries(angleShown.point.outputs)) {
        const dot = key.lastIndexOf(".");
        const node = key.slice(0, dot);
        byNode.set(node, [
          ...(byNode.get(node) ?? []),
          { port: key.slice(dot + 1), value, stage: "sweep", cached: true },
        ]);
      }
      const picked = cellOutputs(byNode, "sweep", cell.path);
      return {
        ...picked,
        note: `θ sweep point ${angleShown.point.index + 1} of ${ANGLE_POINTS} (computed once; scrubbing is instant)`,
      };
    }
    return live ? { ...live, note: `live run on ${backend}` } : null;
  }, [angleShown, live, cell.path, backend]);

  if (!controls.length) return null;
  const active =
    status === "validating" ||
    status === "checking" ||
    status === "queued" ||
    status === "running";
  const orb = runOrb(status, events);
  const busyHere =
    active &&
    (executingNodes(status, events).length > 0 || status !== "running");
  const ownCircuit =
    cell.type === "circuit_block"
      ? {
          ops: (params.ops ?? []) as Op[],
          numQubits: Number(params.num_qubits ?? 1),
        }
      : undefined;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2 text-[11.5px] text-muted-foreground">
        <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
        <span className="font-medium text-foreground">Interact</span>
        <span className="text-faint">
          what if? Each change re-runs this cell on {backend}; the node keeps
          its settings until you apply.
        </span>
        {busyHere && orb ? (
          <span className="ml-auto flex items-center gap-1.5">
            <QOrb state={orb.state} size={20} label={orb.label} />
            <span className="text-faint">
              {pendingSweep.current
                ? `computing ${ANGLE_POINTS} θ points…`
                : orb.label}
            </span>
          </span>
        ) : null}
      </div>

      <div className="grid grid-cols-1 gap-x-6 gap-y-2 md:grid-cols-2">
        {controls.map((c) => (
          <ControlRow
            key={c.param}
            control={c}
            value={values[c.param]}
            onChange={(v) => change(c, v)}
            onPick={() => c.kind === "angle" && startSweep(c.param)}
          />
        ))}
      </div>

      <div className="flex items-center gap-2">
        <button
          type="button"
          disabled={unchanged(controls, values)}
          onClick={() => onApply(applyControls(params, controls, values))}
          className="flex h-7 items-center gap-1.5 rounded-md bg-tab-active px-2.5 text-[12px] font-medium text-foreground hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40"
        >
          <Check className="h-3.5 w-3.5" aria-hidden="true" /> Apply to node
        </button>
        <button
          type="button"
          disabled={!Object.keys(values).length}
          onClick={() => {
            setValues({});
            run.reset();
          }}
          className="flex h-7 items-center gap-1.5 rounded-md px-2 text-[12px] text-muted-foreground hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" /> Reset
        </button>
        {run.state.error ? (
          <span className="truncate text-[11.5px] text-[hsl(var(--danger))]">
            {run.state.error}
          </span>
        ) : null}
      </div>

      {shown ? (
        <div
          className={cn(
            "rounded-lg bg-background/40 p-3",
            active && !angleShown && "opacity-60",
          )}
        >
          <p className="pb-2 text-[11px] text-faint">{shown.note}</p>
          <OutputViews
            outputs={shown.outputs}
            from={shown.from}
            messages={[]}
            graph={whatIf(values)}
            path={cell.path}
            quantum
            ownCircuit={ownCircuit ? { ...ownCircuit } : undefined}
            portKind={portKind}
          />
        </div>
      ) : (
        <p className="text-[11.5px] text-faint">
          Move a control to see what changes.
        </p>
      )}
    </div>
  );
}

function ControlRow({
  control: c,
  value,
  onChange,
  onPick,
}: {
  control: Control;
  value: unknown;
  onChange: (v: unknown) => void;
  onPick: () => void;
}) {
  const id = `ctl-${c.param.replace(/\W/g, "_")}`;
  if (c.kind === "toggle") {
    const on = (value as boolean | undefined) ?? c.value;
    return (
      <label htmlFor={id} className="flex items-center gap-3 text-[12px]">
        <span className="w-28 shrink-0 truncate text-muted-foreground">
          {c.label}
        </span>
        <input
          id={id}
          type="checkbox"
          checked={on}
          onChange={(e) => onChange(e.target.checked)}
          className="h-4 w-4 accent-[hsl(var(--ring))]"
        />
      </label>
    );
  }
  if (c.kind === "choice") {
    const v = (value as string | number | undefined) ?? c.value;
    return (
      <label htmlFor={id} className="flex items-center gap-3 text-[12px]">
        <span className="w-28 shrink-0 truncate text-muted-foreground">
          {c.label}
        </span>
        <select
          id={id}
          value={String(v)}
          onChange={(e) =>
            onChange(
              c.options.find((o) => String(o) === e.target.value) ??
                e.target.value,
            )
          }
          className="h-7 min-w-0 flex-1 rounded-md bg-background/60 px-1.5 text-[12px] text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {c.options.map((o) => (
            <option key={String(o)} value={String(o)}>
              {String(o)}
            </option>
          ))}
        </select>
      </label>
    );
  }
  const auto =
    c.kind === "range" && c.auto && (value === undefined || value === "auto");
  const v = typeof value === "number" ? value : c.value;
  const shownValue =
    c.kind === "angle"
      ? `${(v / Math.PI).toFixed(2)}π`
      : c.kind === "range" && !c.integer
        ? v.toPrecision(3)
        : String(v);
  return (
    <div className="flex items-center gap-3 text-[12px]">
      <label
        htmlFor={id}
        className="w-28 shrink-0 truncate text-muted-foreground"
      >
        {c.label}
      </label>
      <input
        id={id}
        type="range"
        min={c.min}
        max={c.max}
        step={c.step}
        value={c.kind === "angle" ? snapAngle(v) : v}
        disabled={auto}
        onPointerDown={onPick}
        onFocus={onPick}
        onChange={(e) => onChange(Number(e.target.value))}
        className="qs-range min-w-0 flex-1 disabled:opacity-40"
      />
      <span className="w-14 shrink-0 text-right font-mono text-[11.5px] text-foreground">
        {auto ? "auto" : shownValue}
      </span>
      {c.kind === "range" && c.auto ? (
        <label className="flex items-center gap-1 text-[11px] text-faint">
          <input
            type="checkbox"
            checked={auto}
            onChange={(e) => onChange(e.target.checked ? "auto" : c.value)}
            className="accent-[hsl(var(--ring))]"
          />
          auto
        </label>
      ) : null}
    </div>
  );
}
