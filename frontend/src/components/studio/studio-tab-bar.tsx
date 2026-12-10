import { FileIcon } from "@/components/studio/file-icon";
import { cn } from "@/lib/cn";
import type { StudioTab } from "@/types";
import { Plus, X } from "lucide-react";
import { useEffect, useRef } from "react";

/**
 * Pill tabs in one strip. The active tab is a filled lighter pill; there is no
 * border or edge indicator anywhere in this strip.
 */
export function StudioTabBar({
  tabs,
  activeTabId,
  onSelect,
  onClose,
  onNew,
}: {
  tabs: StudioTab[];
  activeTabId: string | null;
  onSelect: (id: string) => void;
  onClose: (id: string) => void;
  onNew: () => void;
}) {
  const stripRef = useRef<HTMLElement>(null);

  // Keep the active tab on screen once the strip starts scrolling.
  useEffect(() => {
    if (!activeTabId) return;
    const tab = stripRef.current?.querySelector<HTMLElement>(
      `[data-tab-id="${CSS.escape(activeTabId)}"]`,
    );
    tab?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [activeTabId]);

  const groups: [StudioTab[], StudioTab[]] = [
    tabs.filter((t) => t.group === 0),
    tabs.filter((t) => t.group === 1),
  ];

  return (
    <div className="flex h-tabstrip shrink-0 items-center gap-2 pl-2 pr-2">
      <nav
        ref={stripRef}
        aria-label="Open files"
        className="scrollbar-hide flex min-w-0 flex-1 items-center gap-2 overflow-x-auto"
      >
        {groups.map((group, groupIndex) =>
          group.length === 0 ? null : (
            <div
              key={groupIndex === 0 ? "primary" : "secondary"}
              className="flex shrink-0 items-center gap-0.5"
            >
              {group.map((tab) => {
                const active = tab.id === activeTabId;
                return (
                  <div
                    key={tab.id}
                    data-tab-id={tab.id}
                    className={cn(
                      "group flex h-[26px] shrink-0 items-center gap-1.5 rounded-lg pl-2.5 pr-1.5 transition-colors duration-200 motion-safe:animate-fade-in",
                      active
                        ? "bg-tab-active text-foreground"
                        : "text-muted-foreground hover:bg-panel hover:text-foreground",
                    )}
                  >
                    <button
                      type="button"
                      aria-current={active ? "page" : undefined}
                      onClick={() => onSelect(tab.id)}
                      className="flex min-w-0 items-center gap-1.5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                    >
                      <FileIcon name={tab.label} kind="file" />
                      <span
                        className={cn(
                          "max-w-[160px] truncate text-[13px] leading-none",
                          tab.preview && "italic",
                        )}
                      >
                        {tab.label}
                      </span>
                    </button>
                    <button
                      type="button"
                      aria-label={`Close ${tab.label}`}
                      onClick={() => onClose(tab.id)}
                      className={cn(
                        "flex h-4 w-4 shrink-0 items-center justify-center rounded transition-all",
                        "hover:bg-ink/10 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                        active
                          ? "opacity-100"
                          : "opacity-0 group-hover:opacity-100",
                      )}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                );
              })}
              <button
                type="button"
                aria-label="New workflow"
                title="New workflow"
                onClick={onNew}
                className="flex h-[26px] w-[26px] shrink-0 items-center justify-center rounded-lg text-faint transition-colors hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <Plus className="h-3.5 w-3.5" strokeWidth={1.5} />
              </button>
            </div>
          ),
        )}
      </nav>
    </div>
  );
}
