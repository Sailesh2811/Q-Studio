import { cn } from "@/lib/cn";
import {
  ArrowDown,
  ArrowUp,
  ChevronsDownUp,
  ChevronsUpDown,
  Trash2,
  Workflow,
} from "lucide-react";

/** A move that is not allowed says why (dependency order). */
export type Move = { run: () => void } | { blocked: string };

/**
 * The hover toolbar at a cell's top right: move up/down, collapse, show the
 * node in Flow, delete. Visible on hover and whenever focus is inside the cell.
 */
export function CellToolbar({
  up,
  down,
  collapsed,
  onCollapse,
  onShowInFlow,
  onDelete,
  label,
}: {
  up: Move;
  down: Move;
  collapsed?: boolean;
  onCollapse?: () => void;
  /** Absent for Text cells (they exist only in Code). */
  onShowInFlow?: () => void;
  onDelete: () => void;
  label: string;
}) {
  const button = (
    name: string,
    icon: React.ReactNode,
    action: (() => void) | undefined,
    blocked?: string,
  ) => (
    <button
      type="button"
      onClick={action}
      disabled={!action}
      aria-label={blocked ? `${name}: ${blocked}` : `${name} (${label})`}
      title={blocked ?? name}
      className="flex h-6 w-6 items-center justify-center rounded text-muted-foreground hover:bg-tab-active hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-35 disabled:hover:bg-transparent"
    >
      {icon}
    </button>
  );
  return (
    <div
      role="toolbar"
      aria-label={`${label} cell actions`}
      className={cn(
        "absolute right-2 top-1.5 z-10 flex items-center gap-0.5 rounded-md bg-panel p-0.5 shadow-overlay ring-1 ring-window-rim",
        "opacity-0 transition-opacity group-focus-within/cell:opacity-100 group-hover/cell:opacity-100",
      )}
    >
      {button(
        "Move up",
        <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />,
        "run" in up ? up.run : undefined,
        "blocked" in up ? up.blocked : undefined,
      )}
      {button(
        "Move down",
        <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />,
        "run" in down ? down.run : undefined,
        "blocked" in down ? down.blocked : undefined,
      )}
      {onCollapse
        ? button(
            collapsed ? "Expand" : "Collapse",
            collapsed ? (
              <ChevronsUpDown className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronsDownUp className="h-3.5 w-3.5" aria-hidden="true" />
            ),
            onCollapse,
          )
        : null}
      {onShowInFlow
        ? button(
            "Show in Flow",
            <Workflow className="h-3.5 w-3.5" aria-hidden="true" />,
            onShowInFlow,
          )
        : null}
      {button(
        "Delete",
        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />,
        onDelete,
      )}
    </div>
  );
}
