import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/cn";
import type { RightPanelId } from "@/types";
import {
  Archive,
  ChevronsLeft,
  ChevronsRight,
  History,
  ListChecks,
  type LucideIcon,
  SlidersHorizontal,
} from "lucide-react";

/** A rail button's height plus the gap below it (h-8 + gap-1), in px. */
const RAIL_PITCH = 36;

const ENTRIES: { id: RightPanelId; label: string; icon: LucideIcon }[] = [
  { id: "inspector", label: "Inspector", icon: SlidersHorizontal },
  { id: "artifacts", label: "Artifacts of this workflow", icon: Archive },
  { id: "runs", label: "Runs", icon: History },
  { id: "checks", label: "Checks", icon: ListChecks },
];

/**
 * The rail at the far right: the panels about the open workflow, whatever
 * view it is on (the node inspector, its artifacts, its runs, the checks
 * report). The active one is the filled square, as on the left rail; clicking
 * it again closes the panel. Off while no workflow is open. The chevron at
 * the foot folds the rail to a thin edge; the edge's chevron unfolds it.
 */
export function StudioRightRail({
  active,
  enabled,
  onSelect,
  collapsed = false,
  onToggleCollapsed,
}: {
  active: RightPanelId | null;
  enabled: boolean;
  onSelect: (id: RightPanelId | null) => void;
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
}) {
  if (collapsed)
    return (
      <nav
        aria-label="Workflow panels"
        className="flex w-4 shrink-0 flex-col items-center justify-end bg-background pb-2"
      >
        <RailEdge
          label="Show the right rail"
          icon={ChevronsLeft}
          side="left"
          onClick={onToggleCollapsed}
        />
      </nav>
    );
  const activeIndex = ENTRIES.findIndex((e) => e.id === active);
  return (
    <nav
      aria-label="Workflow panels"
      className="relative flex w-rail shrink-0 flex-col items-center gap-1 bg-background pb-2 pt-1"
    >
      {/* The active square, one for the group: it slides to the open panel and fades when none is. */}
      <span
        aria-hidden="true"
        className={cn(
          "absolute left-1/2 top-1 h-8 w-8 rounded-[9px] bg-rail-active transition-[transform,opacity] duration-200 ease-shell",
          activeIndex < 0 && "opacity-0",
        )}
        style={{
          transform: `translate(-50%, ${Math.max(0, activeIndex) * RAIL_PITCH}px)`,
        }}
      />
      {ENTRIES.map(({ id, label, icon: Icon }) => {
        const on = active === id;
        return (
          <Tooltip key={id} delayDuration={400}>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-label={label}
                aria-pressed={on}
                disabled={!enabled}
                onClick={() => onSelect(on ? null : id)}
                className={cn(
                  "relative flex h-8 w-8 shrink-0 items-center justify-center rounded-[9px] transition-colors duration-200",
                  "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                  "disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent",
                  on
                    ? "text-rail-active-foreground"
                    : "text-faint hover:bg-panel-raised hover:text-foreground",
                )}
              >
                <Icon
                  className="h-[17px] w-[17px]"
                  strokeWidth={1.5}
                  aria-hidden="true"
                />
              </button>
            </TooltipTrigger>
            <TooltipContent side="left">
              {enabled ? label : `${label} (open a workflow)`}
            </TooltipContent>
          </Tooltip>
        );
      })}
      {onToggleCollapsed ? (
        <>
          <span className="mt-auto" />
          <RailEdge
            label="Hide the right rail"
            icon={ChevronsRight}
            side="left"
            onClick={onToggleCollapsed}
          />
        </>
      ) : null}
    </nav>
  );
}

/** The small chevron that folds or unfolds a rail. */
export function RailEdge({
  label,
  icon: Icon,
  side,
  onClick,
}: {
  label: string;
  icon: LucideIcon;
  /** Where its tooltip opens. */
  side: "left" | "right";
  onClick?: () => void;
}) {
  return (
    <Tooltip delayDuration={400}>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          onClick={onClick}
          className="flex h-6 w-4 shrink-0 items-center justify-center rounded text-faint transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <Icon className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
        </button>
      </TooltipTrigger>
      <TooltipContent side={side}>{label}</TooltipContent>
    </Tooltip>
  );
}
