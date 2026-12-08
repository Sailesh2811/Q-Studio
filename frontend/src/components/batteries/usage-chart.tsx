import { fmtBatteries } from "@/hooks/use-batteries";
import type { BatteryUsage } from "@/lib/api/client";
import { useMemo, useState } from "react";

// Two series on the dark panel, validated (dataviz validator, surface #333333):
// CVD ΔE 26.8, normal-vision ΔE 31.8, both ≥ 3:1 contrast.
const RECHARGED = "#3987e5";
const DRAINED = "#d95926";

type Day = { date: string; recharged: number; drained: number };

/** Every day of the window, zero-filled, oldest first. */
function fillDays(usage: BatteryUsage): Day[] {
  const byDate = new Map(usage.daily.map((d) => [d.date, d]));
  const out: Day[] = [];
  const today = new Date();
  for (let i = usage.days - 1; i >= 0; i--) {
    const d = new Date(
      Date.UTC(
        today.getUTCFullYear(),
        today.getUTCMonth(),
        today.getUTCDate() - i,
      ),
    );
    const key = d.toISOString().slice(0, 10);
    const row = byDate.get(key);
    out.push({
      date: key,
      recharged: row?.recharged ?? 0,
      drained: row?.drained ?? 0,
    });
  }
  return out;
}

/**
 * Recharges and drains per day as two small multiples on one shared time
 * axis. Each has its own scale (a month's recharge dwarfs a day's drain),
 * so they are never drawn against one y-axis. Hover a day for its numbers;
 * the table below has them all.
 */
export function UsageChart({ usage }: { usage: BatteryUsage }) {
  const days = useMemo(() => fillDays(usage), [usage]);
  const [hover, setHover] = useState<number | null>(null);
  const W = 640;
  const H = 72;
  const gap = 2;
  const bw = W / days.length - gap;
  const rows: { key: "recharged" | "drained"; label: string; color: string }[] =
    [
      {
        key: "recharged",
        label: "Recharged and received",
        color: RECHARGED,
      },
      { key: "drained", label: "Drained", color: DRAINED },
    ];
  const h = hover !== null ? days[hover] : null;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-4 text-[11px] text-muted-foreground">
        {rows.map((r) => (
          <span key={r.key} className="flex items-center gap-1.5">
            <span
              className="h-2 w-2 rounded-[2px]"
              style={{ background: r.color }}
              aria-hidden="true"
            />
            {r.label}
          </span>
        ))}
        <span className="ml-auto font-mono text-faint">
          {h
            ? `${h.date} · +${fmtBatteries(h.recharged)} · −${fmtBatteries(h.drained)}`
            : `last ${usage.days} days`}
        </span>
      </div>
      {rows.map((r) => {
        const max = Math.max(...days.map((d) => d[r.key]), 0);
        return (
          <figure key={r.key} className="flex flex-col gap-1">
            <figcaption className="flex justify-between text-[11px] text-faint">
              <span>{r.label}</span>
              <span className="font-mono">max {fmtBatteries(max)} / day</span>
            </figcaption>
            <svg
              viewBox={`0 0 ${W} ${H}`}
              className="h-[72px] w-full"
              preserveAspectRatio="none"
              role="img"
              aria-label={`${r.label} per day, last ${usage.days} days; maximum ${fmtBatteries(max)} batteries`}
              onMouseLeave={() => setHover(null)}
            >
              <line
                x1={0}
                x2={W}
                y1={H - 0.5}
                y2={H - 0.5}
                stroke="rgba(255,255,255,0.12)"
              />
              {days.map((d, i) => {
                const v = d[r.key];
                const bh =
                  max > 0 ? Math.max(v > 0 ? 2 : 0, (v / max) * (H - 4)) : 0;
                const x = i * (bw + gap);
                return (
                  <g key={d.date} onMouseEnter={() => setHover(i)}>
                    {/* hit target: the whole column */}
                    <rect
                      x={x}
                      y={0}
                      width={bw + gap}
                      height={H}
                      fill="transparent"
                    />
                    {bh > 0 ? (
                      <rect
                        x={x}
                        y={H - bh}
                        width={bw}
                        height={bh}
                        rx={Math.min(2, bw / 2)}
                        fill={r.color}
                        opacity={hover === null || hover === i ? 1 : 0.45}
                      />
                    ) : null}
                  </g>
                );
              })}
            </svg>
          </figure>
        );
      })}
      <div className="flex justify-between font-mono text-[10px] text-faint">
        <span>{days[0]?.date}</span>
        <span>{days.at(-1)?.date}</span>
      </div>
      <details className="text-caption text-muted-foreground">
        <summary className="cursor-pointer select-none text-faint hover:text-foreground">
          Table view
        </summary>
        <table className="mt-2 w-full text-left font-mono text-[11px]">
          <thead className="text-faint">
            <tr>
              <th className="py-1 font-normal">day</th>
              <th className="py-1 text-right font-normal">recharged</th>
              <th className="py-1 text-right font-normal">drained</th>
            </tr>
          </thead>
          <tbody>
            {days
              .filter((d) => d.recharged || d.drained)
              .map((d) => (
                <tr key={d.date} className="border-t border-ink/[0.04]">
                  <td className="py-1">{d.date}</td>
                  <td className="py-1 text-right">
                    {fmtBatteries(d.recharged)}
                  </td>
                  <td className="py-1 text-right">{fmtBatteries(d.drained)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}
