import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/cn";
import type { RightPanelId } from "@/types";
import {
  Archive,
  History,
  ListChecks,
  type LucideIcon,
  SlidersHorizontal,
} from "lucide-react";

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
 * it again closes the panel. Off while no workflow is open.
 */
export function StudioRightRail({
  active,
  enabled,
  onSelect,
}: {
  active: RightPanelId | null;
  enabled: boolean;
  onSelect: (id: RightPanelId | null) => void;
}) {
  return (
    <nav
      aria-label="Workflow panels"
      className="flex w-rail shrink-0 flex-col items-center gap-1 bg-background pb-2 pt-1"
    >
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
                  "flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-[9px] transition-colors",
                  "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                  "disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent",
                  on
                    ? "bg-rail-active text-rail-active-foreground"
                    : "text-faint hover:bg-panel-raised hover:text-foreground",
                )}
              >
                <Icon className="h-4 w-4" strokeWidth={1.6} aria-hidden="true" />
              </button>
            </TooltipTrigger>
            <TooltipContent side="left">
              {enabled ? label : `${label} (open a workflow)`}
            </TooltipContent>
          </Tooltip>
        );
      })}
    </nav>
  );
}
