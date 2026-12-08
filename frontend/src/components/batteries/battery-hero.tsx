import { BatteryCells } from "@/components/batteries/battery-cells";
import { fmtBatteries, untilLabel } from "@/hooks/use-batteries";
import type { BatteryStatus } from "@/lib/api/client";

/** Fixed star positions (percent), so the banner is the same on every render. */
const STARS = [
  [6, 22],
  [14, 64],
  [23, 30],
  [31, 78],
  [44, 18],
  [52, 58],
  [61, 26],
  [70, 70],
  [78, 16],
  [88, 48],
  [94, 80],
  [38, 46],
] as const;

/**
 * The top of the Batteries page: a banner in the plan's colour, and under it the charge in large type, its cells and the next recharge.
 */
export function BatteryHero({
  status: s,
  workspace,
}: {
  status: Extract<BatteryStatus, { enabled: true }>;
  workspace: string;
}) {
  const color = s.plan.color;
  const share = s.plan.recharge
    ? Math.min(100, Math.round((100 * s.level) / s.plan.recharge))
    : null;
  return (
    <section
      aria-label="Your batteries"
      className="overflow-hidden rounded-2xl bg-panel ring-1 ring-divider"
    >
      <div
        className="relative h-28 overflow-hidden"
        style={{
          background: `linear-gradient(120deg, ${color} 0%, ${color}b3 45%, ${color}40 100%)`,
        }}
      >
        {STARS.map(([x, y]) => (
          <span
            key={`${x}-${y}`}
            aria-hidden="true"
            className="absolute h-[3px] w-[3px] bg-white/70"
            style={{ left: `${x}%`, top: `${y}%` }}
          />
        ))}
        <span
          aria-hidden="true"
          className="absolute -bottom-6 left-0 right-0 h-12 rounded-[50%] bg-panel/90 blur-md"
        />
        <div className="absolute left-6 top-5 flex flex-col">
          <span className="text-caption font-medium text-white/85">
            {workspace}
          </span>
          <span className="font-chivo text-[30px] font-bold leading-tight tracking-[-0.01em] text-white">
            {s.plan.name}
          </span>
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-x-10 gap-y-4 px-6 pb-5 pt-4">
        <div className="flex flex-col gap-2">
          <span className="text-caption text-muted-foreground">Charge</span>
          <div className="flex items-baseline gap-2">
            <span className="font-mono text-[34px] leading-none text-foreground">
              {fmtBatteries(s.level)}
            </span>
            <span className="text-body-sm text-muted-foreground">
              batteries
            </span>
          </div>
          <BatteryCells
            level={s.level}
            low={s.low}
            size="lg"
            color={color}
            capacity={s.plan.recharge}
          />
        </div>
        <p className="m-0 max-w-[22rem] text-body-sm text-muted-foreground">
          {share !== null ? (
            <>
              <span className="text-foreground">{share}%</span> of a month's
              charge.{" "}
            </>
          ) : null}
          <span className="text-foreground">+{s.plan.recharge}</span> arrives in{" "}
          {untilLabel(s.period.end)}, on{" "}
          {new Date(s.period.end * 1000).toLocaleDateString()}.
          {s.low ? (
            <span className="text-status-warn">
              {" "}
              Low: runs are refused at zero, cached runs still work.
            </span>
          ) : null}
        </p>
      </div>
    </section>
  );
}
