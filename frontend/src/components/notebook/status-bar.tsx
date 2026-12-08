import type { NotebookRun } from "@/hooks/use-notebook-run";
import { cn } from "@/lib/cn";
import { Keyboard } from "lucide-react";

const LABEL = {
  connected: "Connected",
  busy: "Busy",
  disconnected: "Disconnected",
  checking: "Checking…",
} as const;

const DOT = {
  connected: "bg-[hsl(var(--accent-run))]",
  busy: "bg-port-params animate-pulse",
  disconnected: "bg-[hsl(var(--danger))]",
  checking: "bg-faint",
} as const;

const formatBatteries = (micro: number) => {
  const b = micro / 1_000_000;
  return b >= 10 ? b.toFixed(0) : b >= 0.1 ? b.toFixed(2) : b.toFixed(3);
};

/**
 * Top right of the notebook: the backend runs go to, the real connection
 * state (the API's health, and busy while this notebook's run is live) and
 * the batteries this session's runs drained.
 */
export function StatusBar({
  nb,
  onHelp,
}: { nb: NotebookRun; onHelp: () => void }) {
  const simulators = nb.backends.filter((b) => b.kind === "simulator");
  return (
    <div className="flex min-w-0 items-center justify-end gap-2 text-[12px]">
      <label className="flex min-w-0 items-center gap-1.5 text-muted-foreground">
        <span className="sr-only">Backend</span>
        <select
          value={nb.backend}
          onChange={(e) => nb.setBackend(e.target.value)}
          disabled={nb.active}
          className="h-7 min-w-0 rounded-md bg-panel px-1.5 text-[12px] text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
        >
          {simulators.length === 0 ? (
            <option value={nb.backend}>{nb.backend}</option>
          ) : null}
          {simulators.map((b) => (
            <option key={b.name} value={b.name} disabled={!b.available}>
              {b.name}
              {b.available ? "" : " (unavailable)"}
            </option>
          ))}
        </select>
      </label>
      <output
        aria-live="polite"
        className="flex shrink-0 items-center gap-1.5 rounded-md bg-panel px-2 py-1 text-muted-foreground"
        title={
          nb.connection === "disconnected"
            ? "The Qaulium Studio server is not reachable."
            : nb.connection === "busy"
              ? "A run from this notebook is in progress."
              : "The Qaulium Studio server is reachable."
        }
      >
        <span
          className={cn("h-2 w-2 rounded-full", DOT[nb.connection])}
          aria-hidden="true"
        />
        {LABEL[nb.connection]}
        {nb.sessionMicro > 0 ? (
          <span className="text-faint">
            · {formatBatteries(nb.sessionMicro)} batteries this session
          </span>
        ) : null}
      </output>
      <button
        type="button"
        onClick={onHelp}
        aria-label="Keyboard shortcuts"
        title="Keyboard shortcuts (Ctrl/⌘+M H)"
        className="flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Keyboard className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </div>
  );
}
