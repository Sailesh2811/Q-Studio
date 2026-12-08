import { cn } from "@/lib/cn";
import type React from "react";

/** At most this many cells are drawn; the rest is a count beside them. */
const MAX_CELLS = 5;

/**
 * A battery as cells.
 *
 * With a `capacity` (the plan's monthly recharge) the five cells are that capacity in
 * fifths: 100 batteries on a 100-battery plan fill all five, 30 fill one and a half, and
 * using batteries visibly drains them. Charge above the capacity (carried over) keeps the
 * cells full; the caller writes the exact amount beside them.
 *
 * Without a capacity (a gift, a run's drain), one cell is one battery, as before: the last
 * filled to the fraction left, and above five the count beside them. Purely visual —
 * callers give the exact value in text nearby or in a tooltip.
 */
export function BatteryCells({
  level,
  low = false,
  size = "sm",
  color,
  capacity,
}: {
  level: number;
  low?: boolean;
  size?: "sm" | "lg";
  /** The plan colour; cells use it when the battery is not low. */
  color?: string;
  /** What a full battery holds (the plan's monthly recharge): cells show the share of it. */
  capacity?: number;
}) {
  const clamped = Math.max(0, level);
  const cells: number[] = [];
  let label: string | null = null;
  if (capacity && capacity > 0) {
    const per = capacity / MAX_CELLS;
    for (let i = 0; i < MAX_CELLS; i++)
      cells.push(Math.min(1, Math.max(0, (clamped - i * per) / per)));
  } else {
    const whole = Math.floor(clamped);
    const frac = clamped - whole;
    if (clamped <= MAX_CELLS) {
      for (let i = 0; i < whole; i++) cells.push(1);
      if (frac > 0.0001 || cells.length === 0) cells.push(frac);
    } else {
      for (let i = 0; i < MAX_CELLS; i++) cells.push(1);
      label = `×${Number(clamped.toFixed(clamped >= 100 ? 0 : 1))}`;
    }
  }
  const fill = low
    ? "hsl(var(--destructive, 0 70% 60%))"
    : (color ?? "#3FC1C9");
  return (
    <span className="flex items-center gap-[3px]" aria-hidden="true">
      {cells.map((f, i) => (
        <span
          // biome-ignore lint/suspicious/noArrayIndexKey: cells are positional
          key={i}
          className={cn(
            "relative overflow-hidden rounded-[2px] bg-ink/[0.08] ring-1 ring-ink/[0.06]",
            size === "sm" ? "h-3 w-[7px]" : "h-6 w-4 rounded-[4px]",
          )}
        >
          <span
            className="absolute inset-0 origin-bottom motion-safe:animate-cell-fill"
            style={
              {
                background: fill,
                transform: `scaleY(${f})`,
                "--fill": f,
                animationDelay: `${i * 60}ms`,
              } as React.CSSProperties
            }
          />
        </span>
      ))}
      {label ? (
        <span
          className={cn(
            "font-mono text-faint",
            size === "sm" ? "pl-0.5 text-[10px]" : "pl-1 text-[13px]",
          )}
        >
          {label}
        </span>
      ) : null}
    </span>
  );
}
