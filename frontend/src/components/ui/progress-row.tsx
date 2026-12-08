import { cn } from "@/lib/cn";
import { type Progress, formatBytes, percent } from "@/lib/progress";

/**
 * One real progress bar: the item's name, then a percentage, bytes and speed
 * only when they are known. Without a known total it is indeterminate (a
 * moving band, still with reduced motion), never a made-up number.
 */
export function ProgressRow({
  progress,
  className,
}: {
  progress: Progress;
  className?: string;
}) {
  const pct = percent(progress);
  const fmt = (n: number) =>
    progress.unit === "bytes" ? formatBytes(n) : n.toLocaleString();
  const facts = [
    pct != null ? `${Math.floor(pct)}%` : null,
    progress.done != null && progress.total != null
      ? `${fmt(progress.done)} of ${fmt(progress.total)}`
      : progress.done != null && progress.done > 0
        ? fmt(progress.done)
        : null,
    progress.rate != null && !progress.final
      ? `${fmt(Math.round(progress.rate))}/s`
      : null,
  ].filter(Boolean);
  return (
    <div
      className={cn("flex items-center gap-3 text-[11.5px]", className)}
      data-progress={progress.name}
    >
      <span
        className="min-w-0 max-w-[40%] truncate text-foreground"
        title={progress.name}
      >
        {progress.name}
      </span>
      {/* For assistive tech: a native progress (no value while the total is unknown). */}
      <progress
        className="sr-only"
        aria-label={progress.name}
        max={100}
        {...(progress.final
          ? { value: 100 }
          : pct != null
            ? { value: pct }
            : {})}
      />
      <div
        aria-hidden="true"
        className="relative h-1.5 min-w-16 flex-1 overflow-hidden rounded-full bg-panel-raised"
      >
        {pct != null ? (
          <div
            className="h-full rounded-full bg-[hsl(var(--port-qubits))] transition-[width] duration-200"
            style={{ width: `${pct}%` }}
          />
        ) : (
          <div className="qs-indeterminate absolute inset-y-0 w-1/3 rounded-full bg-[hsl(var(--port-qubits))]" />
        )}
      </div>
      <span className="shrink-0 font-mono text-faint">
        {progress.final ? "done" : facts.join(" · ")}
      </span>
    </div>
  );
}
