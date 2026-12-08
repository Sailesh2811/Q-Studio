import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/cn";
import {
  Code2,
  Eye,
  FileSearch,
  Folder,
  KeyRound,
  ListTree,
  Table2,
} from "lucide-react";
import {
  type ReactNode,
  createContext,
  useContext,
  useLayoutEffect,
  useRef,
} from "react";
import { createPortal } from "react-dom";

export type RailPanel =
  | "contents"
  | "find"
  | "snippets"
  | "variables"
  | "secrets"
  | "files"
  | "data";

export type NotebookSidebarHost = {
  /** True while the active view is Code in Build and showing the Code sidebar. */
  active: boolean;
  sidebarHost: HTMLElement | null;
  onPanelChange: (panel: RailPanel | null) => void;
};

export const NotebookSidebarContext =
  createContext<NotebookSidebarHost | null>(null);

export const RAIL: { id: RailPanel; label: string; icon: typeof ListTree }[] = [
  { id: "contents", label: "Contents", icon: ListTree },
  { id: "find", label: "Find and replace", icon: FileSearch },
  { id: "snippets", label: "Snippets", icon: Code2 },
  { id: "variables", label: "Variables", icon: Eye },
  { id: "secrets", label: "Secrets", icon: KeyRound },
  { id: "files", label: "Files", icon: Folder },
  { id: "data", label: "Data", icon: Table2 },
];

/**
 * The Code view's tool rail: one item per panel, one panel open at a time.
 * ↑/↓ move between items, Enter or Space opens, Esc closes the panel.
 * When hosted inside StudioShell, portals the named tools and active panel
 * into the main left sidebar (leaving the leftmost StudioRail unchanged).
 */
export function ToolRail({
  open,
  onOpen,
  children,
  wide,
}: {
  open: RailPanel | null;
  onOpen: (panel: RailPanel | null) => void;
  /** The open panel's content. */
  children: ReactNode;
  /** The Data panel wants more room. */
  wide?: boolean;
}) {
  const host = useContext(NotebookSidebarContext);
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);

  const hosted = host !== null;
  const hostActive = host?.active ?? false;
  const onPanelChange = host?.onPanelChange;

  useLayoutEffect(() => {
    if (!hosted || !hostActive || !onPanelChange) return;
    onPanelChange(open);
  }, [hosted, hostActive, onPanelChange, open]);

  const move = (from: number, by: number) => {
    const next = (from + by + RAIL.length) % RAIL.length;
    buttons.current[next]?.focus();
  };

  const toolbar = (
    <div
      role="toolbar"
      aria-orientation="vertical"
      aria-label="Notebook tools"
      className={cn(
        "flex shrink-0 flex-col",
        hosted ? "gap-0.5 px-2 pb-2" : "w-10 items-center gap-1 py-1",
      )}
    >
      {RAIL.map((item, i) => {
        const Icon = item.icon;
        const active = open === item.id;
        const button = (
          <button
            ref={(el) => {
              buttons.current[i] = el;
            }}
            type="button"
            data-control={`nb.rail.${item.id}`}
            aria-label={item.label}
            aria-pressed={active}
            aria-controls={active ? "nb-rail-panel" : undefined}
            tabIndex={active || (!open && i === 0) ? 0 : -1}
            onClick={() => onOpen(active ? null : item.id)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                move(i, 1);
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                move(i, -1);
              } else if (e.key === "Escape" && open) {
                e.preventDefault();
                onOpen(null);
              }
            }}
            className={cn(
              "flex shrink-0 items-center transition-colors focus-visible:outline-none",
              hosted
                ? cn(
                    "h-7 w-full gap-2 rounded-md px-2 text-left text-[12.5px] focus-visible:ring-1 focus-visible:ring-ring",
                    active
                      ? "bg-panel-raised font-medium text-foreground"
                      : "text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground",
                  )
                : cn(
                    "h-8 w-8 justify-center rounded-md focus-visible:ring-2 focus-visible:ring-ring",
                    active
                      ? "bg-tab-active text-foreground"
                      : "text-muted-foreground hover:bg-panel hover:text-foreground",
                  ),
            )}
          >
            <Icon
              className={cn(hosted ? "h-3.5 w-3.5 shrink-0" : "h-4 w-4")}
              strokeWidth={hosted ? 1.6 : undefined}
              aria-hidden="true"
            />
            {hosted ? <span className="truncate">{item.label}</span> : null}
          </button>
        );
        if (hosted) return <div key={item.id}>{button}</div>;
        return (
          <Tooltip key={item.id}>
            <TooltipTrigger asChild>{button}</TooltipTrigger>
            <TooltipContent side="right">{item.label}</TooltipContent>
          </Tooltip>
        );
      })}
    </div>
  );

  const panel = open ? (
    <section
      id="nb-rail-panel"
      aria-label={RAIL.find((r) => r.id === open)?.label}
      onKeyDown={(e) => {
        if (e.key === "Escape" && !e.defaultPrevented) {
          e.stopPropagation();
          onOpen(null);
        }
      }}
      className={cn(
        "flex min-h-0 min-w-0 flex-1 flex-col",
        hosted
          ? "border-t border-divider"
          : cn("shrink border-r border-divider", wide ? "w-[30rem]" : "w-72"),
      )}
    >
      <h2 className="shrink-0 px-3 pb-1 pt-2 text-[11px] font-medium uppercase tracking-wider text-faint">
        {RAIL.find((r) => r.id === open)?.label}
      </h2>
      <div className="custom-scroll min-h-0 flex-1 overflow-y-auto px-3 pb-4">
        {children}
      </div>
    </section>
  ) : null;

  if (hosted) {
    if (!hostActive || !host.sidebarHost) return null;
    return createPortal(
      <>
        {toolbar}
        {panel}
      </>,
      host.sidebarHost,
    );
  }

  return (
    // At most 60% of the notebook (rail and panel together): on a narrow window the cells keep room.
    <div className="flex min-h-0 max-w-[60%] shrink-0">
      {toolbar}
      {panel}
    </div>
  );
}
