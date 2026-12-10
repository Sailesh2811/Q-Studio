import { useContributions } from "@/lib/contributions";
import { PanelLeft, PanelRight } from "lucide-react";

/** 30px status bar: the left panel's toggle, what extensions add, whether the project is saved, and the right panel's toggle. */
export function StudioStatusBar({
  onToggleSidebar,
  savedAt,
  saveFailed,
  onToggleRightPanel,
  rightPanelOpen = false,
}: {
  onToggleSidebar: () => void;
  savedAt: Date | null;
  saveFailed: string | false;
  /** Absent while no workflow is open (the right panel is about one). */
  onToggleRightPanel?: () => void;
  rightPanelOpen?: boolean;
}) {
  const items = useContributions("statusbar");

  return (
    <footer className="flex h-statusbar shrink-0 items-center gap-1 bg-background pl-1 pr-3 text-[12px] text-muted-foreground">
      <button
        type="button"
        aria-label="Toggle the left panel"
        aria-keyshortcuts="Control+B Meta+B"
        onClick={onToggleSidebar}
        className="flex h-6 w-6 items-center justify-center rounded text-faint transition-colors hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        <PanelLeft
          className="h-3.5 w-3.5"
          strokeWidth={1.5}
          aria-hidden="true"
        />
      </button>
      <div className="ml-auto flex shrink-0 items-center gap-3">
        {items.map((item) =>
          item.run ? (
            <button
              key={item.id}
              type="button"
              title={item.title}
              onClick={item.run}
              className="truncate text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              {item.label}
            </button>
          ) : (
            <span key={item.id} title={item.title} className="truncate">
              {item.label}
            </span>
          ),
        )}
        <SaveState savedAt={savedAt} failed={saveFailed} />
        <button
          type="button"
          aria-label="Toggle the right panel"
          aria-pressed={rightPanelOpen}
          aria-keyshortcuts="Control+Alt+B Meta+Alt+B"
          disabled={!onToggleRightPanel}
          onClick={onToggleRightPanel}
          className="flex h-6 w-6 items-center justify-center rounded text-faint transition-colors hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-40 disabled:hover:bg-transparent"
        >
          <PanelRight
            className="h-3.5 w-3.5"
            strokeWidth={1.5}
            aria-hidden="true"
          />
        </button>
      </div>
    </footer>
  );
}

/** "Saved 12:04", or why autosave is not reaching the platform. */
function SaveState({
  savedAt,
  failed,
}: { savedAt: Date | null; failed: string | false }) {
  if (failed)
    return (
      <output
        className="font-mono text-[11px] text-status-warn"
        title={`Not saved: ${failed}. Edits are kept here and retried every few seconds.`}
      >
        Not saved, retrying
      </output>
    );
  if (!savedAt) return null;
  return (
    <span
      key={savedAt.getTime()}
      className="font-mono text-[11px] text-faint motion-safe:animate-fade-in"
      title="Workflows autosave to your account."
    >
      Saved{" "}
      {savedAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
    </span>
  );
}
