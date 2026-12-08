import { cn } from "@/lib/cn";
import { GripVertical } from "lucide-react";

/**
 * Small drag grip for moveable canvas pills. Dragging anywhere on the pill
 * moves it; double-clicking or pressing 0/Home on this grip resets its spot,
 * and arrow keys nudge it.
 */
export function OverlayGrip({
  label,
  dragging,
  onReset,
  onNudge,
  className,
}: {
  label: string;
  dragging?: boolean;
  onReset: () => void;
  onNudge: (dx: number, dy: number) => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      aria-label={`Move ${label}`}
      title={`Drag to move ${label} · Double-click to reset`}
      onDoubleClick={(e) => {
        e.stopPropagation();
        onReset();
      }}
      onKeyDown={(e) => {
        const step = e.shiftKey ? 32 : 8;
        if (e.key === "ArrowLeft") {
          e.preventDefault();
          e.stopPropagation();
          onNudge(-step, 0);
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          e.stopPropagation();
          onNudge(step, 0);
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          e.stopPropagation();
          onNudge(0, -step);
        } else if (e.key === "ArrowDown") {
          e.preventDefault();
          e.stopPropagation();
          onNudge(0, step);
        } else if (e.key === "Home" || e.key === "0") {
          e.preventDefault();
          e.stopPropagation();
          onReset();
        }
      }}
      className={cn(
        "flex h-5 w-3.5 shrink-0 items-center justify-center rounded text-faint transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        dragging ? "cursor-grabbing text-foreground" : "cursor-grab",
        className,
      )}
    >
      <GripVertical className="h-3 w-3" aria-hidden="true" />
    </button>
  );
}
