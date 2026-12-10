import type { SessionRun } from "@/hooks/use-workspace";
import { type StopAllResult, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { Square } from "lucide-react";
import { useState } from "react";
import { exactTime, fromEpoch, timeLabel } from "@/lib/time-label";
import type { Workflow } from "@/types";

export type RecentRun = {
  workflowId: string;
  name: string;
  status: string;
  /** ISO time the run started (or last changed). */
  at: string;
  backend: string | null;
};

/**
 * The latest runs: every workflow's last run (kept by the platform, so it outlives a reload),
 * with the backend taken from this session's runs where one is known. Newest first.
 */
export function recentRuns(
  workflows: Workflow[],
  session: SessionRun[],
  limit = 3,
): RecentRun[] {
  // Oldest first, so each workflow keeps its newest session run.
  const ordered = [...session].sort((a, b) =>
    a.startedAt.localeCompare(b.startedAt),
  );
  const backendOf = new Map(ordered.map((r) => [r.workflowId, r.backend]));
  const fromSession = new Map(ordered.map((r) => [r.workflowId, r]));
  const out: RecentRun[] = [];
  for (const w of workflows) {
    const live = fromSession.get(w.id);
    if (
      live &&
      (!w.lastRun || live.startedAt > fromEpoch(w.lastRun.at).toISOString())
    )
      out.push({
        workflowId: w.id,
        name: w.name,
        status: live.status,
        at: live.startedAt,
        backend: live.backend,
      });
    else if (w.lastRun)
      out.push({
        workflowId: w.id,
        name: w.name,
        status: w.lastRun.status,
        at: fromEpoch(w.lastRun.at).toISOString(),
        backend: backendOf.get(w.id) ?? null,
      });
  }
  return out.sort((a, b) => b.at.localeCompare(a.at)).slice(0, limit);
}

const TONE: Record<string, string> = {
  succeeded: "bg-status-ok",
  failed: "bg-status-error",
  running: "bg-status-warn",
  queued: "bg-status-warn",
};

/** What the stop switch did, in a sentence. */
export function stopAllText(r: StopAllResult): string {
  const parts: string[] = [];
  if (r.stopped.length)
    parts.push(
      `Stopped ${r.stopped.length} simulation${r.stopped.length === 1 ? "" : "s"}.`,
    );
  if (r.stopping.length)
    parts.push(
      `${r.stopping.length} running ${r.stopping.length === 1 ? "one stops" : "ones stop"} at the next step.`,
    );
  if (r.skipped_hardware)
    parts.push(
      `${r.skipped_hardware} real-hardware run${r.skipped_hardware === 1 ? " was" : "s were"} left running.`,
    );
  return parts.length
    ? parts.join(" ")
    : "No simulations were queued or running.";
}

/** Recent runs, pinned to the foot of the Project panel, with the switch that stops all of my simulations. */
export function RecentRunsFooter({
  runs,
  onOpen,
}: {
  runs: RecentRun[];
  onOpen: (workflowId: string) => void;
}) {
  const [stopping, setStopping] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const stopAll = async () => {
    setStopping(true);
    setNote(null);
    try {
      setNote(stopAllText(await api.stopAllSimulations()));
    } catch (e) {
      setNote(`Could not stop the simulations: ${(e as Error).message}`);
    } finally {
      setStopping(false);
    }
  };
  return (
    <section
      aria-labelledby="recent-runs-heading"
      className="shrink-0 border-t border-divider px-1.5 pb-1.5 pt-2"
    >
      <div className="flex items-center justify-between gap-2 px-1.5 pb-1">
        <h2
          id="recent-runs-heading"
          className="m-0 text-caption font-medium text-muted-foreground"
        >
          Recent runs
        </h2>
        <button
          type="button"
          data-control="runs.stop-all"
          onClick={() => void stopAll()}
          disabled={stopping}
          title="Stop every simulation of yours that is queued or running (real-hardware runs are left alone)"
          className="flex h-6 items-center gap-1 rounded-md px-1.5 text-caption text-muted-foreground hover:bg-status-error/10 hover:text-status-error focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50"
        >
          <Square className="h-3 w-3" aria-hidden="true" />
          {stopping ? "Stopping…" : "Stop all"}
        </button>
      </div>
      {note ? (
        <output className="block m-0 px-1.5 pb-1 text-caption text-muted-foreground">
          {note}
        </output>
      ) : null}
      {runs.length === 0 ? (
        <p className="m-0 px-1.5 pb-1 text-caption text-faint">
          No runs yet. Run a workflow to see it here.
        </p>
      ) : (
        <ul className="m-0 flex list-none flex-col p-0">
          {runs.map((r) => (
            <li key={`${r.workflowId}-${r.at}`}>
              <button
                type="button"
                onClick={() => onOpen(r.workflowId)}
                title={`${r.name}: ${r.status}${r.backend ? ` on ${r.backend}` : ""}, ${exactTime(r.at)}`}
                className="flex h-7 w-full items-center gap-2 rounded-md px-1.5 text-left text-mmd text-muted-foreground hover:bg-panel-raised/60 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <span
                  className={cn(
                    "h-1.5 w-1.5 shrink-0 rounded-full",
                    TONE[r.status] ?? "bg-faint",
                    (r.status === "running" || r.status === "queued") &&
                      "motion-safe:animate-pulse",
                  )}
                >
                  <span className="sr-only">{r.status}</span>
                </span>
                <span className="min-w-0 flex-1 truncate">{r.name}</span>
                {r.backend ? (
                  <span className="max-w-[5.5rem] shrink truncate font-mono text-xxs text-faint">
                    {r.backend}
                  </span>
                ) : null}
                <span className="shrink-0 font-mono text-xxs text-faint">
                  {timeLabel(r.at)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
