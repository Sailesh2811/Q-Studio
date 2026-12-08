import { BatteryCells } from "@/components/batteries/battery-cells";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  type Batteries,
  fmtBatteries,
  untilLabel,
} from "@/hooks/use-batteries";
import { cn } from "@/lib/cn";

/**
 * The top-bar battery: cells for the charge, the exact value and the real
 * recharge time in its tooltip, a pulse when low. Opens the Batteries page.
 */
export function BatteryWidget({
  batteries,
  onOpen,
}: {
  batteries: Batteries;
  onOpen: () => void;
}) {
  const s = batteries.status;
  if (!s || !s.enabled) return null;
  const alert = s.alerts.at(-1);
  return (
    <Tooltip delayDuration={250}>
      <TooltipTrigger asChild>
        <button
          type="button"
          onClick={onOpen}
          aria-label={`Battery: ${fmtBatteries(s.level)} batteries. Open Batteries.`}
          className={cn(
            "relative flex h-7 items-center gap-1.5 rounded-md px-2 text-[12px] text-muted-foreground transition-colors hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
            s.low && "text-foreground",
          )}
        >
          {s.low ? (
            <span
              className="absolute inset-0 rounded-md ring-1 ring-[#E5645B]/60 motion-safe:animate-pulse"
              aria-hidden="true"
            />
          ) : null}
          <BatteryCells
            level={s.level}
            low={s.low}
            color={s.plan.color}
            capacity={s.plan.recharge}
          />
          <span className="font-mono text-[11px] tabular-nums text-foreground/80">
            {fmtBatteries(s.level)}
          </span>
          <span
            className="font-mono text-[10px] text-faint"
            title="Time until the monthly recharge"
          >
            ↻ {untilLabel(s.period.end).split(" ").slice(0, 2).join("")}
          </span>
          {alert ? (
            <span
              className="h-1.5 w-1.5 rounded-full bg-[#E0A33B]"
              aria-hidden="true"
            />
          ) : null}
        </button>
      </TooltipTrigger>
      <TooltipContent side="bottom" align="end" className="max-w-[18rem]">
        <div className="flex flex-col gap-0.5 py-0.5">
          <span className="text-foreground">
            {fmtBatteries(s.level)} batteries
            <span className="text-faint">
              {" "}
              · {s.level_micro.toLocaleString()} µB
            </span>
          </span>
          <span className="text-muted-foreground">
            {s.plan.name} plan · +{s.plan.recharge} in{" "}
            {untilLabel(s.period.end)} (
            {new Date(s.period.end * 1000).toLocaleDateString()})
          </span>
          {s.low ? <span className="text-[#E5645B]">Low battery</span> : null}
          {alert ? (
            <span className="text-[#E0A33B]">
              {alert.threshold}% of {alert.scope === "you" ? "your" : "the"}{" "}
              {Object.keys(s.budgets).length ? "budget" : "charge"} used this
              month
            </span>
          ) : null}
        </div>
      </TooltipContent>
    </Tooltip>
  );
}
