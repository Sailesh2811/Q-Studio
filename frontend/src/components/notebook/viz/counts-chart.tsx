import { cn } from "@/lib/cn";
import { Pause, Play } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

type Sort = "count" | "bits";
type Show = "probability" | "counts";

/** 32-bit seeded generator, so a replay is the same every time. */
function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * The shots as one sequence. The order they ran in is not recorded, so the
 * replay shuffles them (seeded); the final counts are exactly the run's.
 */
export function shotSequence(
  counts: Record<string, number>,
  seed = 7,
): string[] {
  const seq: string[] = [];
  for (const [bits, n] of Object.entries(counts))
    for (let i = 0; i < n; i++) seq.push(bits);
  const rand = mulberry32(seed);
  for (let i = seq.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1));
    [seq[i], seq[j]] = [seq[j], seq[i]];
  }
  return seq;
}

const TOPS = [8, 16, 32] as const;

/**
 * Measurement counts, interactive: hover a bar for its exact numbers, sort
 * by count or by bitstring, show counts or probabilities, keep the top k,
 * and replay the shots arriving one by one.
 */
export function CountsChart({
  counts,
  label,
}: { counts: Record<string, number>; label?: string }) {
  const total = useMemo(
    () => Object.values(counts).reduce((a, b) => a + b, 0),
    [counts],
  );
  const [sort, setSort] = useState<Sort>("count");
  const [show, setShow] = useState<Show>("probability");
  const [top, setTop] = useState<number>(16);
  const [shots, setShots] = useState(total);
  const [playing, setPlaying] = useState(false);
  const [hover, setHover] = useState<string | null>(null);
  const seq = useMemo(() => shotSequence(counts), [counts]);

  useEffect(() => setShots(total), [total]);
  const frame = useRef<number | undefined>(undefined);
  // biome-ignore lint/correctness/useExhaustiveDependencies: starts from the slider's position once
  useEffect(() => {
    if (!playing) return;
    const start = performance.now();
    const from = shots >= total ? 0 : shots;
    const duration = 2400 * ((total - from) / Math.max(total, 1));
    const tick = (now: number) => {
      const done = Math.min(1, (now - start) / Math.max(duration, 1));
      setShots(Math.round(from + (total - from) * done));
      if (done < 1) frame.current = requestAnimationFrame(tick);
      else setPlaying(false);
    };
    frame.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame.current as number);
  }, [playing, total]);

  const shown = useMemo(() => {
    const partial: Record<string, number> = {};
    if (shots >= total) Object.assign(partial, counts);
    else
      for (let i = 0; i < shots; i++)
        partial[seq[i]] = (partial[seq[i]] ?? 0) + 1;
    // Every outcome of the full run keeps its row, so rows do not jump while replaying.
    const rows = Object.keys(counts).map(
      (bits) => [bits, partial[bits] ?? 0] as const,
    );
    rows.sort(
      sort === "bits"
        ? (a, b) => a[0].localeCompare(b[0])
        : (a, b) =>
            (counts[b[0]] ?? 0) - (counts[a[0]] ?? 0) ||
            a[0].localeCompare(b[0]),
    );
    return rows;
  }, [counts, seq, shots, total, sort]);
  const rows = shown.slice(0, top);
  const peak = Math.max(...rows.map(([, n]) => n), 1);
  const denominator = Math.max(shots, 1);

  return (
    <figure
      className="flex flex-col gap-2"
      aria-label={label ?? "Measurement counts"}
    >
      <div className="flex flex-wrap items-center gap-2 text-[11.5px]">
        <Segmented
          value={show}
          options={[
            ["probability", "Probability"],
            ["counts", "Counts"],
          ]}
          onChange={setShow}
          label="Show"
        />
        <Segmented
          value={sort}
          options={[
            ["count", "By count"],
            ["bits", "By bitstring"],
          ]}
          onChange={setSort}
          label="Sort"
        />
        {shown.length > TOPS[0] ? (
          <Segmented
            value={String(top)}
            options={[
              ...TOPS.filter((t) => t < shown.length).map(
                (t) => [String(t), `Top ${t}`] as const,
              ),
              [String(shown.length), `All ${shown.length}`],
            ]}
            onChange={(v) => setTop(Number(v))}
            label="Rows"
          />
        ) : null}
      </div>

      <div
        className="flex flex-col gap-[3px]"
        onMouseLeave={() => setHover(null)}
      >
        {rows.map(([bits, n]) => {
          const p = n / denominator;
          return (
            <div
              key={bits}
              className="group/row grid grid-cols-[minmax(3.5rem,auto)_1fr_4.5rem] items-center gap-3"
              onMouseEnter={() => setHover(bits)}
            >
              <span
                className={cn(
                  "font-mono text-[12px]",
                  hover === bits ? "text-foreground" : "text-muted-foreground",
                )}
              >
                {bits}
              </span>
              <div className="relative h-[18px] min-w-0">
                <div
                  className={cn(
                    "h-full rounded-r-[4px] transition-[width] duration-75",
                    hover === bits ? "bg-port-result" : "bg-port-result/70",
                  )}
                  style={{ width: `${(n / peak) * 100}%`, minWidth: n ? 2 : 0 }}
                />
                {hover === bits ? (
                  <span className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 rounded bg-background/90 px-1.5 py-px font-mono text-[11px] text-foreground shadow-overlay">
                    {bits} · {n.toLocaleString()} of {shots.toLocaleString()}{" "}
                    shots · {(p * 100).toFixed(2)}%
                  </span>
                ) : null}
              </div>
              <span className="text-right font-mono text-[11.5px] text-muted-foreground">
                {show === "counts"
                  ? n.toLocaleString()
                  : `${(p * 100).toFixed(1)}%`}
              </span>
            </div>
          );
        })}
        {shown.length > rows.length ? (
          <span className="pt-0.5 text-[11px] text-faint">
            + {shown.length - rows.length} more outcomes (
            {(
              (shown.slice(top).reduce((a, [, n]) => a + n, 0) / denominator) *
              100
            ).toFixed(1)}
            %)
          </span>
        ) : null}
      </div>

      <div className="flex items-center gap-3 pt-1">
        <button
          type="button"
          onClick={() => {
            if (!playing && shots >= total) setShots(0);
            setPlaying((v) => !v);
          }}
          aria-label={playing ? "Pause the replay" : "Replay the shots"}
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-tab-active text-foreground hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {playing ? (
            <Pause className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <Play className="ml-0.5 h-3.5 w-3.5" aria-hidden="true" />
          )}
        </button>
        <input
          type="range"
          min={0}
          max={total}
          value={shots}
          onChange={(e) => {
            setPlaying(false);
            setShots(Number(e.target.value));
          }}
          aria-label="Shots shown"
          className="qs-range min-w-0 flex-1"
        />
        <span className="w-36 shrink-0 text-right font-mono text-[11px] text-faint">
          {shots.toLocaleString()} / {total.toLocaleString()} shots
        </span>
      </div>
      <figcaption className="text-[11px] text-faint">
        Rightmost bit is qubit 0. The replay shows the shots in a shuffled order
        (the order they ran in is not recorded); at the end it is exactly the
        run's counts.
      </figcaption>
    </figure>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: readonly (readonly [T, string])[];
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <fieldset className="flex items-center rounded-md bg-background/60 p-0.5 text-[11.5px]">
      <legend className="sr-only">{label}</legend>
      {options.map(([v, text]) => (
        <button
          key={v}
          type="button"
          aria-pressed={v === value}
          onClick={() => onChange(v)}
          className={cn(
            "rounded px-2 py-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            v === value
              ? "bg-tab-active text-foreground"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {text}
        </button>
      ))}
    </fieldset>
  );
}
