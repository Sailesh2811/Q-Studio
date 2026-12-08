import type { RunEvent } from "@/lib/api/client";
import { Fragment } from "react";

/**
 * A variational loop as it runs: the cost per iteration (a line of the real
 * iteration events), the best so far, the parameter norm and the batteries
 * drained so far (estimated from simulator time; the ledger has the exact
 * amount when the stage ends).
 */
export function LoopProgress({ events }: { events: RunEvent[] }) {
  const its = events.filter(
    (e) => e.type === "iteration" && e.value !== undefined,
  );
  if (!its.length) return null;
  const last = its[its.length - 1];
  const stage = last.stage;
  const series = its.filter((e) => e.stage === stage);
  const values = series.map((e) => e.value as number);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const w = 280;
  const h = 64;
  const x = (i: number) =>
    series.length < 2 ? w : (i / (series.length - 1)) * w;
  const y = (v: number) =>
    hi === lo ? h / 2 : 4 + (1 - (v - lo) / (hi - lo)) * (h - 8);
  const points = series
    .map((e, i) => `${x(i).toFixed(1)},${y(e.value as number).toFixed(1)}`)
    .join(" ");
  return (
    <section
      className="flex flex-wrap items-center gap-5 rounded-lg bg-panel px-4 py-3"
      aria-label={`Loop progress of stage ${stage}`}
    >
      <MetricLine series={series} w={w} h={h} />
      <svg
        width={w}
        height={h}
        viewBox={`0 0 ${w} ${h}`}
        role="img"
        aria-label={`cost over ${series.length} reported iterations, from ${values[0].toFixed(4)} to ${last.value?.toFixed(4)}`}
        className="shrink-0"
      >
        <polyline
          points={points}
          fill="none"
          stroke="hsl(var(--foreground))"
          strokeWidth={1.5}
          strokeLinejoin="round"
        />
      </svg>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-0.5 font-mono text-[11px]">
        <dt className="text-faint">iteration</dt>
        <dd className="text-foreground">
          {last.i}
          {last.max_iters ? ` of ≤ ${last.max_iters}` : ""}
          {last.final ? " · done" : ""}
        </dd>
        <dt className="text-faint">cost</dt>
        <dd className="text-foreground">{last.value?.toFixed(6)}</dd>
        <dt className="text-faint">best</dt>
        <dd className="text-foreground">{last.best?.toFixed(6)}</dd>
        <dt className="text-faint">‖θ‖</dt>
        <dd className="text-foreground">{last.param_norm?.toFixed(4)}</dd>
        {last.drained_estimate != null ? (
          <>
            <dt className="text-faint">drained</dt>
            <dd className="text-foreground">
              ~{last.drained_estimate.toFixed(4)} batteries
            </dd>
            {!last.final && last.i && last.max_iters && last.i > 1 ? (
              <>
                <dt className="text-faint">at this pace</dt>
                <dd
                  className="text-foreground"
                  title="the battery drain so far, per iteration, times the iteration cap: an upper bound if it stops early"
                >
                  ≤ ~
                  {((last.drained_estimate / last.i) * last.max_iters).toFixed(
                    4,
                  )}{" "}
                  for {last.max_iters} iterations
                </dd>
              </>
            ) : null}
          </>
        ) : null}
        {Object.entries(last.metrics ?? {}).map(([k, v]) => (
          <Fragment key={k}>
            <dt className="text-faint">{k.replaceAll("_", " ")}</dt>
            <dd className="text-foreground">
              {k.startsWith("epoch") ? Number(v.toFixed(2)) : v.toFixed(4)}
            </dd>
          </Fragment>
        ))}
      </dl>
    </section>
  );
}

/** The loop's first per-iteration metric (e.g. batch accuracy), as reported. */
function MetricLine({
  series,
  w,
  h,
}: { series: RunEvent[]; w: number; h: number }) {
  const key = Object.keys(series.at(-1)?.metrics ?? {}).find(
    (k) => !k.startsWith("epoch"),
  );
  if (!key) return null;
  const pts = series.filter((e) => typeof e.metrics?.[key] === "number");
  if (pts.length < 2) return null;
  const vals = pts.map((e) => e.metrics?.[key] as number);
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const d = pts
    .map(
      (_, i) =>
        `${((i / (pts.length - 1)) * w).toFixed(1)},${(hi === lo ? h / 2 : 4 + (1 - (vals[i] - lo) / (hi - lo)) * (h - 8)).toFixed(1)}`,
    )
    .join(" ");
  return (
    <svg
      width={w}
      height={h}
      viewBox={`0 0 ${w} ${h}`}
      role="img"
      aria-label={`${key.replaceAll("_", " ")} over ${pts.length} reported iterations, now ${vals.at(-1)?.toFixed(3)}`}
      className="shrink-0"
    >
      <polyline
        points={d}
        fill="none"
        stroke="hsl(var(--port-qubits))"
        strokeWidth={1.5}
        strokeLinejoin="round"
      />
    </svg>
  );
}
