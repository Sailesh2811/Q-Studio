import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/cn";
import type { PanelId } from "@/types";
import type { ReactNode } from "react";
import {
  Archive,
  Blocks,
  Boxes,
  Database,
  FolderClosed,
  Puzzle,
  Store,
} from "lucide-react";

const ENTRIES: { id: PanelId; label: string; icon: typeof Boxes }[] = [
  { id: "explorer", label: "Project", icon: Boxes },
  { id: "components", label: "Components", icon: Blocks },
  // The files are views of the workflows: the same JSON Save writes.
  { id: "files", label: "Files", icon: FolderClosed },
  { id: "datasets", label: "Datasets", icon: Database },
];

/**
 * The activity rail. The active panel is a white filled square — the only
 * inverted surface in the workspace, and the target's strongest mark.
 */
export function StudioRail({
  activePanelId,
  onSelectPanel,
  onOpenArtifacts,
  onOpenMarketplace,
  onOpenExtensions,
  accountMenu,
}: {
  /** The account button (icon only, menu opens to the right): sits just above Extensions at the bottom. */
  accountMenu?: ReactNode;
  /** Extensions (a page). */
  onOpenExtensions?: () => void;
  activePanelId: PanelId;
  onSelectPanel: (id: PanelId) => void;
  /** Artifacts too: everything the workspace's runs produced. */
  onOpenArtifacts?: () => void;
  /** The Dataset Marketplace (a page). */
  onOpenMarketplace?: () => void;
}) {
  return (
    <nav
      aria-label="Studio sections"
      className="flex w-rail shrink-0 flex-col items-center gap-1 bg-background pb-2 pt-1"
    >
      {ENTRIES.map((entry) => {
        const Icon = entry.icon;
        const active = entry.id === activePanelId;
        return (
          <Tooltip key={entry.id} delayDuration={400}>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-label={entry.label}
                aria-current={active ? "page" : undefined}
                onClick={() => onSelectPanel(entry.id)}
                className={cn(
                  "flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-[9px] transition-colors",
                  "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                  active
                    ? "bg-rail-active text-rail-active-foreground"
                    : "text-faint hover:bg-panel-raised hover:text-foreground",
                )}
              >
                <Icon
                  className="h-4 w-4"
                  strokeWidth={1.6}
                  aria-hidden="true"
                />
              </button>
            </TooltipTrigger>
            <TooltipContent side="right">{entry.label}</TooltipContent>
          </Tooltip>
        );
      })}
      {accountMenu ? (
        <div className="mt-auto flex shrink-0 items-center justify-center">
          {accountMenu}
        </div>
      ) : null}
      {onOpenExtensions ? (
        <Tooltip delayDuration={400}>
          <TooltipTrigger asChild>
            <button
              type="button"
              aria-label="Extensions"
              data-control="rail-extensions"
              onClick={onOpenExtensions}
              className={cn(accountMenu ? "" : "mt-auto", "flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-[9px] text-faint transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring")}
            >
              <Puzzle className="h-4 w-4" strokeWidth={1.6} aria-hidden="true" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="right">Extensions</TooltipContent>
        </Tooltip>
      ) : null}
      {onOpenMarketplace ? (
        <Tooltip delayDuration={400}>
          <TooltipTrigger asChild>
            <button
              type="button"
              aria-label="Marketplace"
              data-control="rail-marketplace"
              onClick={onOpenMarketplace}
              className={cn(onOpenExtensions || accountMenu ? "" : "mt-auto", "flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-[9px] text-faint transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring")}
            >
              <Store className="h-4 w-4" strokeWidth={1.6} aria-hidden="true" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="right">Marketplace</TooltipContent>
        </Tooltip>
      ) : null}
      {onOpenArtifacts ? (
        <Tooltip delayDuration={400}>
          <TooltipTrigger asChild>
            <button
              type="button"
              aria-label="Artifacts"
              onClick={onOpenArtifacts}
              className={cn(
                onOpenMarketplace || onOpenExtensions || accountMenu ? "" : "mt-auto",
                "flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-[9px] text-faint transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              )}
            >
              <Archive
                className="h-4 w-4"
                strokeWidth={1.6}
                aria-hidden="true"
              />
            </button>
          </TooltipTrigger>
          <TooltipContent side="right">Artifacts</TooltipContent>
        </Tooltip>
      ) : null}
    </nav>
  );
}
