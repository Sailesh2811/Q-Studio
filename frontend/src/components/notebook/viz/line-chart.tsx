import { formatValue } from "@/components/workflow/workflow-live-results-view";
import { useRef, useState } from "react";

const W = 640;
const H = 180;
const PAD = { left: 52, right: 12, top: 12, bottom: 26 };

function ticks(lo: number, hi: number, n = 4): number[] {
  if (lo === hi) return [lo];
  const step = (hi - lo) / n;
  return Array.from({ length: n + 1 }, (_, i) => lo + i * step);
}

/**
 * A training curve: the objective at every evaluation. Hover anywhere for
 * the exact value at that step; the best value is marked.
 */
export function LineChart({
  values,
  label,
}: { values: number[]; label: string }) {
  const svg = useRef<SVGSVGElement>(null);
  const [at, setAt] = useState<number | null>(null);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const x = (i: number) =>
    PAD.left +
    (i / Math.max(values.length - 1, 1)) * (W - PAD.left - PAD.right);
  const y = (v: number) =>
    PAD.top + (1 - (v - lo) / span) * (H - PAD.top - PAD.bottom);
  const best = values.indexOf(lo);
  const path = values
    .map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`)
    .join(" ");

  const onMove = (e: React.PointerEvent) => {
    const box = svg.current?.getBoundingClientRect();
    if (!box) return;
    const px = ((e.clientX - box.left) / box.width) * W;
    const i = Math.round(
      ((px - PAD.left) / (W - PAD.left - PAD.right)) * (values.length - 1),
    );
    setAt(Math.min(values.length - 1, Math.max(0, i)));
  };

  return (
    <figure className="flex flex-col gap-1">
      <svg
        ref={svg}
        viewBox={`0 0 ${W} ${H}`}
        className="h-auto w-full touch-none"
        role="img"
        aria-label={`${label}: ${values.length} evaluations, from ${formatValue(values[0])} to best ${formatValue(lo)}`}
        onPointerMove={onMove}
        onPointerLeave={() => setAt(null)}
      >
        {ticks(lo, hi).map((t) => (
          <g key={t}>
            <line
              x1={PAD.left}
              x2={W - PAD.right}
              y1={y(t)}
              y2={y(t)}
              className="stroke-divider"
              strokeWidth={1}
            />
            <text
              x={PAD.left - 6}
              y={y(t) + 3}
              textAnchor="end"
              className="fill-faint font-mono text-[10px]"
            >
              {formatValue(t)}
            </text>
          </g>
        ))}
        <text
          x={PAD.left}
          y={H - 6}
          className="fill-faint font-mono text-[10px]"
        >
          1
        </text>
        <text
          x={W - PAD.right}
          y={H - 6}
          textAnchor="end"
          className="fill-faint font-mono text-[10px]"
        >
          {values.length}
        </text>
        <text
          x={(W + PAD.left) / 2}
          y={H - 6}
          textAnchor="middle"
          className="fill-faint text-[10px]"
        >
          evaluation
        </text>
        <path
          d={path}
          fill="none"
          className="stroke-port-qubits"
          strokeWidth={2}
          strokeLinejoin="round"
          vectorEffect="non-scaling-stroke"
        />
        <circle
          cx={x(best)}
          cy={y(lo)}
          r={4}
          className="fill-port-qubits stroke-background"
          strokeWidth={2}
        />
        {at !== null ? (
          <g pointerEvents="none">
            <line
              x1={x(at)}
              x2={x(at)}
              y1={PAD.top}
              y2={H - PAD.bottom}
              className="stroke-muted-foreground"
              strokeDasharray="3 3"
              strokeWidth={1}
            />
            <circle
              cx={x(at)}
              cy={y(values[at])}
              r={4}
              className="fill-foreground stroke-background"
              strokeWidth={2}
            />
          </g>
        ) : null}
      </svg>
      <figcaption className="flex justify-between font-mono text-[11px] text-faint">
        <span>
          {at !== null
            ? `evaluation ${at + 1}: ${formatValue(values[at])}`
            : `${label} · ${values.length} evaluations · hover to read`}
        </span>
        <span>
          {formatValue(values[0])} → best {formatValue(lo)} at {best + 1}
        </span>
      </figcaption>
    </figure>
  );
}

/** Trained parameters, signed bars around zero; hover for the exact value. */
export function ParamBars({
  values,
  label,
}: { values: number[]; label: string }) {
  const [at, setAt] = useState<number | null>(null);
  const peak = Math.max(...values.map(Math.abs), 1e-9);
  return (
    <figure className="flex flex-col gap-1.5" aria-label={label}>
      <div
        className="flex h-24 items-stretch gap-1"
        onMouseLeave={() => setAt(null)}
      >
        {values.map((v, i) => (
          <div
            // biome-ignore lint/suspicious/noArrayIndexKey: one bar per parameter index
            key={i}
            className="relative flex min-w-[6px] flex-1 flex-col"
            onMouseEnter={() => setAt(i)}
          >
            <div className="flex flex-1 items-end">
              {v > 0 ? (
                <div
                  className={
                    at === i
                      ? "w-full rounded-t-[4px] bg-port-params"
                      : "w-full rounded-t-[4px] bg-port-params/70"
                  }
                  style={{ height: `${(v / peak) * 100}%` }}
                />
              ) : null}
            </div>
            <div className="h-px bg-divider" />
            <div className="flex flex-1 items-start">
              {v < 0 ? (
                <div
                  className={
                    at === i
                      ? "w-full rounded-b-[4px] bg-port-params"
                      : "w-full rounded-b-[4px] bg-port-params/70"
                  }
                  style={{ height: `${(-v / peak) * 100}%` }}
                />
              ) : null}
            </div>
          </div>
        ))}
      </div>
      <figcaption className="font-mono text-[11px] text-faint">
        {at !== null
          ? `${label}[${at}] = ${formatValue(values[at])}`
          : `${label}: ${values.length} values · hover a bar`}
      </figcaption>
    </figure>
  );
}
