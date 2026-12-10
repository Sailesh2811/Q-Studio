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

/** A rail button's height plus the gap below it (h-8 + gap-1), in px. */
export const RAIL_PITCH = 36;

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
  {
    id: "extensions",
    label: "Extensions",
    icon: Puzzle,
    control: "rail-extensions",
  },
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
  aidenOpen = false,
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
  /** Aiden, Studio's assistant: opens (or closes) its panel at the right. */
  onOpenAiden?: () => void;
  /** Whether Aiden's panel is open (the button shows as pressed). */
  aidenOpen?: boolean;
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
  const activeIndex = ENTRIES.findIndex((e) => e.id === activePanelId);
  return (
    <nav
      aria-label="Studio sections"
      className="relative flex w-rail shrink-0 flex-col items-center gap-1 bg-background pb-2 pt-1"
    >
      {/* The active square, one for the whole group: it slides to the chosen view. */}
      <span
        aria-hidden="true"
        className="absolute left-1/2 top-1 h-8 w-8 rounded-[9px] bg-rail-active transition-transform duration-200 ease-shell"
        style={{
          transform: `translate(-50%, ${Math.max(0, activeIndex) * RAIL_PITCH}px)`,
        }}
      />
      {ENTRIES.map((entry) => (
        <RailButton
          key={entry.id}
          label={entry.label}
          icon={entry.icon}
          active={entry.id === activePanelId}
          current
          floating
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
        <RailButton
          label="Artifacts"
          icon={Archive}
          onClick={onOpenArtifacts}
        />
      ) : null}

      <span className="mt-auto" />
      {onOpenAiden ? (
        <RailButton
          label="Aiden"
          icon={Sparkles}
          pressed={aidenOpen}
          control="rail-aiden"
          onClick={onOpenAiden}
        />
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
  pressed,
  floating = false,
  control,
  onClick,
}: {
  label: string;
  icon: LucideIcon;
  active?: boolean;
  /** A view of the left panel: the active one is `aria-current`. */
  current?: boolean;
  /** A toggle (Aiden's panel): drawn as the active square while on. */
  pressed?: boolean;
  /** The rail draws the active square itself (it slides); the button only recolours. */
  floating?: boolean;
  control?: string;
  onClick: () => void;
}) {
  const on = active || pressed === true;
  return (
    <Tooltip delayDuration={400}>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          aria-current={current && active ? "page" : undefined}
          aria-pressed={pressed}
          data-control={control}
          onClick={onClick}
          className={cn(
            "relative flex h-8 w-8 shrink-0 items-center justify-center rounded-[9px] transition-colors duration-200",
            "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
            on
              ? floating
                ? "text-rail-active-foreground"
                : "bg-rail-active text-rail-active-foreground"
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
      <TooltipContent side="right">{label}</TooltipContent>
    </Tooltip>
  );
}
