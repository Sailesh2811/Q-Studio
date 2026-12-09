import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/cn";
import type { PanelId } from "@/types";
import { RailEdge } from "@/components/studio/studio-right-rail";
import {
  Archive,
  Blocks,
  Boxes,
  ChevronsLeft,
  ChevronsRight,
  Database,
  FolderClosed,
  type LucideIcon,
  Puzzle,
  Settings,
  Sparkles,
  Store,
} from "lucide-react";
import type { ReactNode } from "react";

const ENTRIES: {
  id: PanelId;
  label: string;
  icon: LucideIcon;
  control?: string;
}[] = [
  { id: "explorer", label: "Project", icon: Boxes },
  { id: "components", label: "Components", icon: Blocks },
  // The files are views of the workflows: the same JSON Save writes.
  { id: "files", label: "Files", icon: FolderClosed },
  { id: "datasets", label: "Datasets", icon: Database },
  // Installed extensions; their details and the registry open in the middle.
  { id: "extensions", label: "Extensions", icon: Puzzle, control: "rail-extensions" },
];

/**
 * The rail at the far left: what is used anywhere in the process, whatever
 * step you are on. Top, the left panel's views (Project, Components, Files,
 * Datasets, Extensions); then the pages (Marketplace, Artifacts); at the foot
 * Aiden, the account (with the theme) and Settings. The active view is the
 * filled square, the only inverted surface in the workspace. The chevron at
 * the foot folds the rail to a thin edge; the edge's chevron unfolds it.
 */
export function StudioRail({
  activePanelId,
  onSelectPanel,
  onOpenArtifacts,
  onOpenMarketplace,
  onOpenAiden,
  onOpenSettings,
  accountMenu,
  collapsed = false,
  onToggleCollapsed,
}: {
  activePanelId: PanelId;
  onSelectPanel: (id: PanelId) => void;
  /** Artifacts: everything the project's runs produced (a page). */
  onOpenArtifacts?: () => void;
  /** The Marketplace (a page). */
  onOpenMarketplace?: () => void;
  /** Aiden, Studio's assistant (a page). */
  onOpenAiden?: () => void;
  /** Settings (a page). */
  onOpenSettings?: () => void;
  /** The account button (icon only, menu opens to the right). */
  accountMenu?: ReactNode;
  /** Folded to a thin edge with one chevron that unfolds it. */
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
}) {
  if (collapsed)
    return (
      <nav
        aria-label="Studio sections"
        className="flex w-4 shrink-0 flex-col items-center justify-end bg-background pb-2"
      >
        <RailEdge
          label="Show the left rail"
          icon={ChevronsRight}
          side="right"
          onClick={onToggleCollapsed}
        />
      </nav>
    );
  return (
    <nav
      aria-label="Studio sections"
      className="flex w-rail shrink-0 flex-col items-center gap-1 bg-background pb-2 pt-1"
    >
      {ENTRIES.map((entry) => (
        <RailButton
          key={entry.id}
          label={entry.label}
          icon={entry.icon}
          active={entry.id === activePanelId}
          current
          control={entry.control}
          onClick={() => onSelectPanel(entry.id)}
        />
      ))}

      <span aria-hidden="true" className="my-1 h-px w-5 shrink-0 bg-divider" />
      {onOpenMarketplace ? (
        <RailButton
          label="Marketplace"
          icon={Store}
          control="rail-marketplace"
          onClick={onOpenMarketplace}
        />
      ) : null}
      {onOpenArtifacts ? (
        <RailButton label="Artifacts" icon={Archive} onClick={onOpenArtifacts} />
      ) : null}

      <span className="mt-auto" />
      {onOpenAiden ? (
        <RailButton label="Aiden" icon={Sparkles} onClick={onOpenAiden} />
      ) : null}
      {accountMenu ? (
        <div className="flex shrink-0 items-center justify-center">
          {accountMenu}
        </div>
      ) : null}
      {onOpenSettings ? (
        <RailButton label="Settings" icon={Settings} onClick={onOpenSettings} />
      ) : null}
      {onToggleCollapsed ? (
        <RailEdge
          label="Hide the left rail"
          icon={ChevronsLeft}
          side="right"
          onClick={onToggleCollapsed}
        />
      ) : null}
    </nav>
  );
}

function RailButton({
  label,
  icon: Icon,
  active = false,
  current = false,
  control,
  onClick,
}: {
  label: string;
  icon: LucideIcon;
  active?: boolean;
  /** A view of the left panel: the active one is `aria-current`. */
  current?: boolean;
  control?: string;
  onClick: () => void;
}) {
  return (
    <Tooltip delayDuration={400}>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          aria-current={current && active ? "page" : undefined}
          data-control={control}
          onClick={onClick}
          className={cn(
            "flex h-[34px] w-[34px] shrink-0 items-center justify-center rounded-[9px] transition-colors",
            "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
            active
              ? "bg-rail-active text-rail-active-foreground"
              : "text-faint hover:bg-panel-raised hover:text-foreground",
          )}
        >
          <Icon className="h-6 w-6" strokeWidth={1.5} aria-hidden="true" />
        </button>
      </TooltipTrigger>
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  );
}
