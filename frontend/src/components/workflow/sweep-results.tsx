import { api } from "@/lib/api/client";
import type { StageResult, SweepPoint, SweepResult } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { Download } from "lucide-react";
import { useMemo, useState } from "react";

/** The series hue (one series: the chosen probability). */
const HUE = "#4B9FE1";
/** Rows shown in the table; every row is in the CSV and Parquet export. */
const TABLE_ROWS = 100;

type Metric = { output: string; outcome: string };

/** Each point's measured distribution for one output (counts → probabilities). */
function distribution(p: SweepPoint, output: string): Record<string, number> {
  if (output === "probabilities") return p.probabilities ?? {};
  const counts = p.outputs[output];
  if (!counts || typeof counts !== "object") return {};
  const entries = Object.entries(counts as Record<string, number>);
  const total = entries.reduce((n, [, c]) => n + c, 0) || 1;
  return Object.fromEntries(entries.map(([k, c]) => [k, c / total]));
}

/** Outputs that are distributions (counts, or final-state probabilities). */
function outputsOf(sweep: SweepResult): string[] {
  const first = sweep.points[0];
  if (!first) return [];
  const out = Object.entries(first.outputs)
    .filter(
      ([, v]) =>
        v &&
        typeof v === "object" &&
        Object.values(v as object).every((c) => typeof c === "number"),
    )
    .map(([k]) => k);
  return first.probabilities ? [...out, "probabilities"] : out;
}

/** Outcomes of an output, the one that varies most across these points first. */
function outcomesOf(points: SweepPoint[], output: string): string[] {
  const all = new Set<string>();
  const dists = points.map((p) => distribution(p, output));
  for (const d of dists) for (const k of Object.keys(d)) all.add(k);
  const spread = (k: string) => {
    const vs = dists.map((d) => d[k] ?? 0);
    const mean = vs.reduce((a, b) => a + b, 0) / vs.length;
    return vs.reduce((a, b) => a + (b - mean) ** 2, 0);
  };
  return [...all].sort((a, b) => spread(b) - spread(a) || a.localeCompare(b));
}

const fmt = (v: number) =>
  Math.abs(v) >= 100 || v === 0
    ? String(+v.toFixed(2))
    : String(+v.toPrecision(4));

/**
 * A sweep's results: pick an output and an outcome; P(outcome) is drawn
 * against one parameter (a line) or two (a heatmap), any others held at a
 * chosen value. Every point is in the table and in the CSV / Parquet export.
 */
export function SweepResults({
  runId,
  stage,
}: {
  runId: string;
  stage: StageResult & { sweep: SweepResult };
}) {
  const sweep = stage.sweep;
  const outputs = useMemo(() => outputsOf(sweep), [sweep]);
  const [output, setOutput] = useState(outputs[0] ?? "");
  const names = sweep.axes.map((a) => a.name);
  const [xAxis, setX] = useState(names[0]);
  const [yAxis, setY] = useState<string>(names[1] ?? "");
  const [slice, setSlice] = useState<Record<string, number>>({});
  const held = names.filter((n) => n !== xAxis && n !== yAxis);
  const fixed = Object.fromEntries(
    held.map((n) => [
      n,
      slice[n] ?? sweep.axes.find((a) => a.name === n)?.values[0] ?? 0,
    ]),
  );
  const shown = sweep.points.filter((p) =>
    held.every((n) => p.values[n] === fixed[n]),
  );
  const outcomes = outcomesOf(shown, output);
  const [outcomePick, setOutcome] = useState<string | null>(null);
  const outcome =
    outcomePick && outcomes.includes(outcomePick) ? outcomePick : outcomes[0];
  const metric: Metric = { output, outcome: outcome ?? "" };

  const value = (p: SweepPoint) =>
    distribution(p, metric.output)[metric.outcome] ?? 0;
  const [error, setError] = useState<string | null>(null);

  const select =
    "h-7 rounded-md bg-background px-1.5 font-mono text-caption text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring";

  return (
    <section className="flex flex-col gap-3" aria-label="Sweep results">
      <h3 className="flex flex-wrap items-baseline gap-2 text-[13px] font-semibold text-foreground">
        Sweep · {stage.id}
        <span className="font-normal text-caption text-faint">
          {sweep.total.toLocaleString()} points ·{" "}
          {sweep.computed.toLocaleString()} computed
          {sweep.cached
            ? ` · ${sweep.cached.toLocaleString()} from the cache`
            : ""}
          {sweep.resumed
            ? ` · ${sweep.resumed.toLocaleString()} before a pause`
            : ""}{" "}
          · compiled once ({Math.round(stage.compile_ms ?? 0)} ms)
          {sweep.per_point_ms != null
            ? ` · ${sweep.per_point_ms.toFixed(2)} ms per point`
            : ""}
        </span>
      </h3>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-caption text-muted-foreground">
        <label className="flex items-center gap-1.5">
          output
          <select
            className={select}
            value={output}
            onChange={(e) => setOutput(e.target.value)}
          >
            {outputs.map((o) => (
              <option key={o}>{o}</option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-1.5">
          P(
          <select
            className={select}
            value={outcome}
            onChange={(e) => setOutcome(e.target.value)}
          >
            {outcomes.map((o) => (
              <option key={o}>{o}</option>
            ))}
          </select>
          )
        </label>
        <label className="flex items-center gap-1.5">
          x
          <select
            className={select}
            value={xAxis}
            onChange={(e) => {
              setX(e.target.value);
              if (e.target.value === yAxis) setY("");
            }}
          >
            {names.map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
        {names.length > 1 ? (
          <label className="flex items-center gap-1.5">
            y
            <select
              className={select}
              value={yAxis}
              onChange={(e) => setY(e.target.value)}
            >
              <option value="">— (a line)</option>
              {names
                .filter((n) => n !== xAxis)
                .map((n) => (
                  <option key={n}>{n}</option>
                ))}
            </select>
          </label>
        ) : null}
        {held.map((n) => (
          <label key={n} className="flex items-center gap-1.5">
            at {n} =
            <select
              className={select}
              value={fixed[n]}
              onChange={(e) =>
                setSlice({ ...slice, [n]: Number(e.target.value) })
              }
            >
              {sweep.axes
                .find((a) => a.name === n)
                ?.values.map((v) => (
                  <option key={v} value={v}>
                    {fmt(v)}
                  </option>
                ))}
            </select>
          </label>
        ))}
      </div>

      {outcome ? (
        yAxis ? (
          <Heatmap
            points={shown}
            x={sweep.axes.find((a) => a.name === xAxis)?.values ?? []}
            y={sweep.axes.find((a) => a.name === yAxis)?.values ?? []}
            xName={xAxis}
            yName={yAxis}
            value={value}
            label={`P(${outcome})`}
          />
        ) : (
          <Line
            points={shown}
            xName={xAxis}
            value={value}
            label={`P(${outcome})`}
          />
        )
      ) : (
        <p className="text-caption text-faint">No distribution to plot.</p>
      )}

      <PointsTable
        points={sweep.points}
        names={names}
        value={value}
        label={`P(${outcome})`}
        output={output}
      />

      <div className="flex items-center gap-2">
        {(["csv", "parquet"] as const).map((f) => (
          <button
            key={f}
            type="button"
            onClick={() =>
              api
                .downloadSweep(runId, f)
                .catch((e: Error) => setError(e.message))
            }
            className="flex h-7 items-center gap-1.5 rounded-md border border-border px-2 text-caption text-foreground hover:bg-ink/[0.06]"
          >
            <Download className="h-3 w-3" aria-hidden="true" />
            {f === "csv" ? "CSV" : "Parquet"}
          </button>
        ))}
        <span className="text-xxs text-faint">
          one row per point, output and outcome
        </span>
        {error ? (
          <span className="text-caption text-port-params">{error}</span>
        ) : null}
      </div>
    </section>
  );
}

const W = 640;
const H = 240;
const PAD = { l: 44, r: 24, t: 10, b: 34 };

function Line({
  points,
  xName,
  value,
  label,
}: {
  points: SweepPoint[];
  xName: string;
  value: (p: SweepPoint) => number;
  label: string;
}) {
  const data = points
    .map((p) => ({ x: p.values[xName], y: value(p), p }))
    .sort((a, b) => a.x - b.x);
  const [hover, setHover] = useState<number | null>(null);
  if (!data.length) return null;
  const lo = data[0].x;
  const hi = data[data.length - 1].x;
  const sx = (x: number) =>
    PAD.l + (hi === lo ? 0.5 : (x - lo) / (hi - lo)) * (W - PAD.l - PAD.r);
  const sy = (y: number) => PAD.t + (1 - y) * (H - PAD.t - PAD.b);
  const ticks =
    data.length <= 6
      ? data.map((d) => d.x)
      : [0, 0.25, 0.5, 0.75, 1].map((f) => lo + f * (hi - lo));
  const near = (clientX: number, rect: DOMRect) => {
    const x = ((clientX - rect.left) / rect.width) * W;
    let best = 0;
    for (let i = 1; i < data.length; i++)
      if (Math.abs(sx(data[i].x) - x) < Math.abs(sx(data[best].x) - x))
        best = i;
    return best;
  };
  const h = hover !== null ? data[hover] : null;
  return (
    <figure className="relative m-0 rounded-lg bg-panel p-3">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="w-full"
        role="img"
        aria-label={`${label} against ${xName}, ${data.length} points`}
        onMouseMove={(e) =>
          setHover(near(e.clientX, e.currentTarget.getBoundingClientRect()))
        }
        onMouseLeave={() => setHover(null)}
      >
        {[0, 0.25, 0.5, 0.75, 1].map((t) => (
          <g key={t}>
            <line
              x1={PAD.l}
              x2={W - PAD.r}
              y1={sy(t)}
              y2={sy(t)}
              stroke="currentColor"
              className="text-ink/[0.06]"
            />
            <text
              x={PAD.l - 6}
              y={sy(t) + 3}
              textAnchor="end"
              className="fill-faint font-mono text-[10px]"
            >
              {t}
            </text>
          </g>
        ))}
        {ticks.map((t) => (
          <text
            key={t}
            x={sx(t)}
            y={H - PAD.b + 14}
            textAnchor="middle"
            className="fill-faint font-mono text-[10px]"
          >
            {fmt(t)}
          </text>
        ))}
        <text
          x={(PAD.l + W - PAD.r) / 2}
          y={H - 4}
          textAnchor="middle"
          className="fill-muted-foreground font-mono text-[10px]"
        >
          {xName}
        </text>
        {h ? (
          <line
            x1={sx(h.x)}
            x2={sx(h.x)}
            y1={PAD.t}
            y2={H - PAD.b}
            stroke="currentColor"
            className="text-ink/20"
          />
        ) : null}
        <polyline
          fill="none"
          stroke={HUE}
          strokeWidth={2}
          strokeLinejoin="round"
          points={data.map((d) => `${sx(d.x)},${sy(d.y)}`).join(" ")}
        />
        {data.map((d, i) => (
          <circle
            key={d.p.index}
            cx={sx(d.x)}
            cy={sy(d.y)}
            r={i === hover ? 5 : 4}
            fill={HUE}
            stroke="hsl(var(--panel))"
            strokeWidth={2}
          />
        ))}
      </svg>
      {h ? (
        <Tip
          left={`${(sx(h.x) / W) * 100}%`}
          top={`${(sy(h.y) / H) * 100}%`}
          rows={[
            [xName, fmt(h.x)],
            [label, h.y.toFixed(4)],
            ...(h.p.cached
              ? ([["", "from the cache"]] as [string, string][])
              : []),
          ]}
        />
      ) : null}
      <figcaption className="pt-1 text-xxs text-faint">
        {label} against {xName}. Hover a point for its value.
      </figcaption>
    </figure>
  );
}

function Heatmap({
  points,
  x,
  y,
  xName,
  yName,
  value,
  label,
}: {
  points: SweepPoint[];
  x: number[];
  y: number[];
  xName: string;
  yName: string;
  value: (p: SweepPoint) => number;
  label: string;
}) {
  const [hover, setHover] = useState<SweepPoint | null>(null);
  const at = new Map(
    points.map((p) => [`${p.values[xName]}|${p.values[yName]}`, p]),
  );
  const cw = (W - PAD.l - PAD.r) / Math.max(1, x.length);
  const ch = (H - PAD.t - PAD.b) / Math.max(1, y.length);
  const gap = Math.min(2, cw / 4, ch / 4);
  const every = (n: number) => Math.max(1, Math.ceil(n / 8));
  return (
    <figure className="relative m-0 rounded-lg bg-panel p-3">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="w-full"
        role="img"
        aria-label={`${label} over ${xName} and ${yName}`}
        onMouseLeave={() => setHover(null)}
      >
        {y.map((yv, j) =>
          x.map((xv, i) => {
            const p = at.get(`${xv}|${yv}`);
            const v = p ? value(p) : null;
            return (
              <rect
                key={`${xv}|${yv}`}
                x={PAD.l + i * cw + gap / 2}
                y={PAD.t + (y.length - 1 - j) * ch + gap / 2}
                width={cw - gap}
                height={ch - gap}
                rx={Math.min(4, cw / 6, ch / 6)}
                fill={v === null ? "transparent" : shade(v)}
                stroke={v === null ? "rgba(255,255,255,0.08)" : "none"}
                strokeDasharray={v === null ? "2 2" : undefined}
                onMouseEnter={() => setHover(p ?? null)}
              />
            );
          }),
        )}
        {x.map((xv, i) =>
          i % every(x.length) === 0 ? (
            <text
              key={xv}
              x={PAD.l + (i + 0.5) * cw}
              y={H - PAD.b + 14}
              textAnchor="middle"
              className="fill-faint font-mono text-[10px]"
            >
              {fmt(xv)}
            </text>
          ) : null,
        )}
        {y.map((yv, j) =>
          j % every(y.length) === 0 ? (
            <text
              key={yv}
              x={PAD.l - 6}
              y={PAD.t + (y.length - 1 - j + 0.5) * ch + 3}
              textAnchor="end"
              className="fill-faint font-mono text-[10px]"
            >
              {fmt(yv)}
            </text>
          ) : null,
        )}
        <text
          x={(PAD.l + W - PAD.r) / 2}
          y={H - 4}
          textAnchor="middle"
          className="fill-muted-foreground font-mono text-[10px]"
        >
          {xName}
        </text>
        <text
          x={10}
          y={PAD.t + (H - PAD.t - PAD.b) / 2}
          textAnchor="middle"
          transform={`rotate(-90 10 ${PAD.t + (H - PAD.t - PAD.b) / 2})`}
          className="fill-muted-foreground font-mono text-[10px]"
        >
          {yName}
        </text>
      </svg>
      {hover ? (
        <Tip
          left={`${((PAD.l + (x.indexOf(hover.values[xName]) + 0.5) * cw) / W) * 100}%`}
          top={`${((PAD.t + (y.length - 1 - y.indexOf(hover.values[yName])) * ch) / H) * 100}%`}
          rows={[
            [xName, fmt(hover.values[xName])],
            [yName, fmt(hover.values[yName])],
            [label, value(hover).toFixed(4)],
          ]}
        />
      ) : null}
      <figcaption className="flex items-center gap-2 pt-1 text-xxs text-faint">
        <span>{label}</span>
        <span>0</span>
        <span
          className="h-2 w-32 rounded-sm"
          style={{
            background: `linear-gradient(to right, ${shade(0)}, ${shade(0.5)}, ${shade(1)})`,
          }}
        />
        <span>1</span>
        {points.length < x.length * y.length ? (
          <span>· dashed cells were not sampled</span>
        ) : null}
      </figcaption>
    </figure>
  );
}

/** One hue, dark (0) to bright (1), on the dark panel. */
function shade(v: number): string {
  const pct = Math.round(8 + Math.max(0, Math.min(1, v)) * 92);
  return `color-mix(in oklab, ${HUE} ${pct}%, hsl(var(--panel)))`;
}

function Tip({
  left,
  top,
  rows,
}: {
  left: string;
  top: string;
  rows: [string, string][];
}) {
  return (
    <div
      className="pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-full rounded-md bg-panel-raised px-2 py-1.5 text-[11px] shadow-lg ring-1 ring-ink/10"
      style={{ left, top }}
    >
      {rows.map(([k, v]) => (
        <div key={`${k}${v}`} className="flex gap-3">
          <span className="text-faint">{k}</span>
          <span className="ml-auto font-mono text-foreground">{v}</span>
        </div>
      ))}
    </div>
  );
}

function PointsTable({
  points,
  names,
  value,
  label,
  output,
}: {
  points: SweepPoint[];
  names: string[];
  value: (p: SweepPoint) => number;
  label: string;
  output: string;
}) {
  const rows = points.slice(0, TABLE_ROWS);
  return (
    <div className="custom-scroll max-h-72 overflow-auto rounded-lg bg-panel">
      <table className="w-full text-left text-caption">
        <thead className="sticky top-0 bg-panel text-[11px] text-faint">
          <tr>
            <th className="px-3 py-2 font-normal">#</th>
            {names.map((n) => (
              <th key={n} className="px-3 py-2 font-normal">
                {n}
              </th>
            ))}
            <th className="px-3 py-2 font-normal">{label}</th>
            <th className="px-3 py-2 font-normal">most likely</th>
            <th className="px-3 py-2 font-normal" />
          </tr>
        </thead>
        <tbody className="font-mono text-foreground">
          {rows.map((p) => {
            const d = distribution(p, output);
            const top = Object.entries(d).sort((a, b) => b[1] - a[1])[0];
            return (
              <tr key={p.index} className="border-t border-ink/[0.04]">
                <td className="px-3 py-1.5 text-faint">{p.index}</td>
                {names.map((n) => (
                  <td key={n} className="px-3 py-1.5">
                    {fmt(p.values[n])}
                  </td>
                ))}
                <td className="px-3 py-1.5">{value(p).toFixed(4)}</td>
                <td className="px-3 py-1.5 text-muted-foreground">
                  {top ? `${top[0]} (${top[1].toFixed(3)})` : "—"}
                </td>
                <td
                  className={cn(
                    "px-3 py-1.5 font-sans text-xxs",
                    p.cached ? "text-faint" : "text-transparent",
                  )}
                >
                  {p.cached ? "cached" : ""}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {points.length > TABLE_ROWS ? (
        <p className="px-3 py-2 text-xxs text-faint">
          The first {TABLE_ROWS} of {points.length.toLocaleString()} points;
          every point is in the CSV and Parquet export.
        </p>
      ) : null}
    </div>
  );
}
