import { fmtBatteries } from "@/hooks/use-batteries";
import {
  type ConditionSet,
  type SweepAxisSpec,
  type SweepEstimate,
  type SweepSpec,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { SlidersHorizontal } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

/** The most points the panel lets you describe before it asks you to sample. */
const MAX_POINTS = 10_000;

type AxisDraft = {
  on: boolean;
  mode: "range" | "values";
  start: string;
  stop: string;
  num: string;
  values: string;
};

const FRESH: AxisDraft = {
  on: false,
  mode: "range",
  start: "0",
  stop: "3.1416",
  num: "11",
  values: "0, 0.5, 1",
};

/** Every element of every circuit symbol in the graph: `node.symbol[i]`. */
export function sweepableParams(graph: QStudioGraph): string[] {
  const out: string[] = [];
  for (const n of graph.nodes) {
    const symbols = (n.params?.symbols ?? {}) as Record<string, number>;
    for (const [name, size] of Object.entries(symbols))
      for (let i = 0; i < Number(size); i++) out.push(`${n.id}.${name}[${i}]`);
  }
  return out;
}

function axisSpec(d: AxisDraft): SweepAxisSpec | null {
  if (d.mode === "values") {
    const values = d.values
      .split(/[,\s]+/)
      .filter(Boolean)
      .map(Number);
    return values.length && values.every(Number.isFinite)
      ? { grid: values }
      : null;
  }
  const [start, stop, num] = [Number(d.start), Number(d.stop), Number(d.num)];
  if (![start, stop, num].every(Number.isFinite) || num < 1) return null;
  return { range: { start, stop, num: Math.floor(num) } };
}

function axisLength(spec: SweepAxisSpec): number {
  if ("grid" in spec) return spec.grid.length;
  if ("list" in spec) return spec.list.length;
  return spec.range.num ?? 1;
}

/** Points a spec describes (every combination, or the sample). */
export function sweepPoints(spec: SweepSpec): number {
  const space = Object.values(spec.params).reduce(
    (n, a) => n * axisLength(a),
    1,
  );
  return spec.sample ? Math.min(spec.sample.n, space) : space;
}

/**
 * Sweep parameters: pick symbol elements, give each a range or values, and see
 * the cost before starting: ~ from one point measured on the backend now.
 */
export function SweepPanel({
  graph,
  backend,
  conditions,
  onChange,
  disabled,
}: {
  graph: QStudioGraph;
  backend: string;
  conditions: Partial<ConditionSet>;
  onChange: (spec: SweepSpec | null) => void;
  disabled: boolean;
}) {
  const params = useMemo(() => sweepableParams(graph), [graph]);
  const [open, setOpen] = useState(false);
  const [drafts, setDrafts] = useState<Record<string, AxisDraft>>({});
  const [sample, setSample] = useState({ on: false, n: "50", seed: "1" });

  const spec = useMemo<SweepSpec | null>(() => {
    if (!open) return null;
    const out: SweepSpec["params"] = {};
    for (const name of params) {
      const d = drafts[name];
      if (!d?.on) continue;
      const a = axisSpec(d);
      if (!a) return null;
      out[name] = a;
    }
    if (!Object.keys(out).length) return null;
    const s: SweepSpec = { params: out };
    if (sample.on && Number(sample.n) >= 1)
      s.sample = { n: Math.floor(Number(sample.n)), seed: Number(sample.seed) };
    return s;
  }, [open, params, drafts, sample]);
  const points = spec ? sweepPoints(spec) : 0;
  const tooMany = points > MAX_POINTS;
  const usable = spec && !tooMany ? spec : null;

  useEffect(() => onChange(usable), [usable, onChange]);

  const [estimate, setEstimate] = useState<
    | { kind: "idle" | "loading" }
    | { kind: "ready"; e: SweepEstimate }
    | { kind: "error"; message: string }
  >({ kind: "idle" });
  const key = usable
    ? JSON.stringify([graph, backend, conditions, usable])
    : "";
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed on the request
  useEffect(() => {
    if (!usable) {
      setEstimate({ kind: "idle" });
      return;
    }
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => {
      setEstimate({ kind: "loading" });
      api
        .sweepEstimate(graph, backend, conditions, usable, ctrl.signal)
        .then((e) => setEstimate({ kind: "ready", e }))
        .catch((err: Error) => {
          if (!ctrl.signal.aborted)
            setEstimate({ kind: "error", message: err.message });
        });
    }, 600);
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [key]);

  if (!params.length) return null;
  const set = (name: string, patch: Partial<AxisDraft>) =>
    setDrafts((cur) => ({
      ...cur,
      [name]: { ...(cur[name] ?? FRESH), ...patch },
    }));
  const input =
    "h-7 rounded-md bg-background px-2 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring disabled:opacity-50";

  return (
    <section className="flex flex-col gap-2">
      <label className="flex w-fit items-center gap-2 text-[13px] font-semibold text-foreground">
        <input
          type="checkbox"
          checked={open}
          disabled={disabled}
          onChange={(e) => setOpen(e.target.checked)}
        />
        <SlidersHorizontal className="h-3.5 w-3.5 text-muted-foreground" />
        Sweep parameters
        <span className="font-normal text-caption text-faint">
          run one circuit at many values · compiled once
        </span>
      </label>
      {open ? (
        <div className="flex flex-col gap-2 rounded-lg bg-panel p-3">
          {params.map((name) => {
            const d = drafts[name] ?? FRESH;
            return (
              <div
                key={name}
                className="flex flex-wrap items-center gap-2 text-caption"
              >
                <label className="flex w-40 items-center gap-1.5 font-mono text-foreground">
                  <input
                    type="checkbox"
                    checked={d.on}
                    disabled={disabled}
                    onChange={(e) => set(name, { on: e.target.checked })}
                  />
                  {name}
                </label>
                {d.on ? (
                  <>
                    <select
                      aria-label={`${name} values`}
                      value={d.mode}
                      disabled={disabled}
                      onChange={(e) =>
                        set(name, {
                          mode: e.target.value as AxisDraft["mode"],
                        })
                      }
                      className={input}
                    >
                      <option value="range">range</option>
                      <option value="values">values</option>
                    </select>
                    {d.mode === "range" ? (
                      <>
                        {(["start", "stop", "num"] as const).map((k) => (
                          <label
                            key={k}
                            className="flex items-center gap-1 text-faint"
                          >
                            {k}
                            <input
                              aria-label={`${name} ${k}`}
                              value={d[k]}
                              disabled={disabled}
                              onChange={(e) =>
                                set(name, { [k]: e.target.value })
                              }
                              className={cn(input, "w-20")}
                            />
                          </label>
                        ))}
                      </>
                    ) : (
                      <input
                        aria-label={`${name} list`}
                        value={d.values}
                        disabled={disabled}
                        onChange={(e) => set(name, { values: e.target.value })}
                        placeholder="0, 0.5, 1"
                        className={cn(input, "w-64")}
                      />
                    )}
                    {axisSpec(d) ? null : (
                      <span className="text-port-params">not numbers</span>
                    )}
                  </>
                ) : null}
              </div>
            );
          })}
          <div className="flex flex-wrap items-center gap-2 border-t border-ink/[0.04] pt-2 text-caption">
            <label className="flex items-center gap-1.5 text-foreground">
              <input
                type="checkbox"
                checked={sample.on}
                disabled={disabled}
                onChange={(e) => setSample({ ...sample, on: e.target.checked })}
              />
              sample
            </label>
            {sample.on ? (
              <>
                <input
                  aria-label="sample points"
                  value={sample.n}
                  disabled={disabled}
                  onChange={(e) => setSample({ ...sample, n: e.target.value })}
                  className={cn(input, "w-20")}
                />
                <span className="text-faint">points, seed</span>
                <input
                  aria-label="sample seed"
                  value={sample.seed}
                  disabled={disabled}
                  onChange={(e) =>
                    setSample({ ...sample, seed: e.target.value })
                  }
                  className={cn(input, "w-16")}
                />
              </>
            ) : (
              <span className="text-faint">
                every combination of the values above
              </span>
            )}
          </div>
          <p
            className="font-mono text-[12px] text-foreground"
            aria-live="polite"
          >
            {!spec ? (
              <span className="font-sans text-faint">
                Turn on at least one parameter.
              </span>
            ) : tooMany ? (
              <span className="font-sans text-port-params">
                {points.toLocaleString()} points: at most{" "}
                {MAX_POINTS.toLocaleString()} per sweep. Use fewer values, or
                sample.
              </span>
            ) : estimate.kind === "ready" ? (
              <>
                {estimate.e.points.toLocaleString()} points ·{" "}
                {estimate.e.new_points.toLocaleString()} new
                {estimate.e.seconds !== undefined && estimate.e.new_points
                  ? ` · ~${fmtSeconds(estimate.e.seconds)}`
                  : ""}
                {estimate.e.batteries != null
                  ? ` · ~${fmtBatteries(estimate.e.batteries)} batteries`
                  : ""}
                <span className="block font-sans text-xxs text-faint">
                  {estimate.e.note}
                </span>
              </>
            ) : estimate.kind === "error" ? (
              <span className="font-sans text-port-params">
                {estimate.message}
              </span>
            ) : (
              <span className="font-sans text-faint">
                {points.toLocaleString()} points · measuring one to estimate…
              </span>
            )}
          </p>
        </div>
      ) : null}
    </section>
  );
}

function fmtSeconds(s: number): string {
  if (s < 1) return `${Math.round(s * 1000)} ms`;
  if (s < 120) return `${s.toFixed(1)} s`;
  return `${(s / 60).toFixed(1)} min`;
}
