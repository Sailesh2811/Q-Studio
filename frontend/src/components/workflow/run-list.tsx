import { SkeletonRows } from "@/components/ui/skeleton-rows";
import { StageIcon } from "@/components/workflow/checks-report";
import { fmtBatteries } from "@/hooks/use-batteries";
import type { QStudioRun } from "@/hooks/use-qstudio-run";
import { type RunSummary, api } from "@/lib/api/client";
import { exactTime, timeLabel } from "@/lib/time-label";
import { useEffect, useState } from "react";

/** The stage icon's state for a run's outcome. */
export function runIconState(status: string) {
  return status === "succeeded"
    ? "passed"
    : status === "failed" || status === "blocked"
      ? "failed"
      : status === "cancelled"
        ? "skipped"
        : "running";
}

/** One run: its outcome, when, what it cost, and Re-run exactly. */
export function RunRow({
  run: r,
  onRerun,
  control,
}: {
  run: RunSummary;
  onRerun: () => void;
  /** A `data-control` for the Re-run button (the run bar's menu has one). */
  control?: string;
}) {
  return (
    <div
      className="flex items-center gap-2 px-2 py-1 text-caption"
      data-run={r.id}
    >
      <StageIcon state={runIconState(r.status)} />
      <span className="min-w-0 flex-1 truncate text-foreground">
        {r.status}
      </span>
      <span
        className="shrink-0 text-faint"
        title={r.created ? exactTime(r.created * 1000) : undefined}
      >
        {r.created ? timeLabel(r.created * 1000) : ""}
      </span>
      <span className="w-12 shrink-0 text-right font-mono text-faint">
        {r.drained_micro != null
          ? fmtBatteries(r.drained_micro / 1e6)
          : r.cached_from
            ? "cached"
            : "—"}
      </span>
      <span className="flex shrink-0 gap-1">
        <button
          type="button"
          data-control={control}
          onClick={onRerun}
          className="whitespace-nowrap rounded px-1 text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          Re-run exactly
        </button>
      </span>
    </div>
  );
}

/**
 * The open workflow's recent runs, newest first (the right panel's Runs).
 * Re-read whenever the live run changes state, so a run that just ended is
 * at the top.
 */
export function RunList({
  workflowId,
  run,
  onView,
}: {
  workflowId: string;
  run: QStudioRun;
  onView: (v: "History" | "Compare") => void;
}) {
  const [rows, setRows] = useState<RunSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const liveStatus = run.state.status;
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read when the live run changes state
  useEffect(() => {
    let live = true;
    api
      .runs({ workflow_id: workflowId, limit: 20 })
      .then((r) => {
        if (!live) return;
        setRows(r);
        setError(null);
      })
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [workflowId, liveStatus]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="custom-scroll min-h-0 flex-1 overflow-y-auto py-1">
        {error ? (
          <p className="m-0 px-3 py-1 text-caption text-status-error">
            Could not load: {error}
          </p>
        ) : null}
        {rows === null && !error ? (
          <div className="px-2 py-1">
            <SkeletonRows label="Loading runs" rows={4} />
          </div>
        ) : null}
        {rows?.length === 0 ? (
          <p className="m-0 px-3 py-1 text-caption text-faint">
            No runs yet. Run the workflow to see them here.
          </p>
        ) : null}
        {rows?.map((r) => (
          <RunRow key={r.id} run={r} onRerun={() => void run.rerun(r.id)} />
        ))}
      </div>
      <div className="flex shrink-0 flex-col gap-0.5 border-t border-divider p-2">
        <PanelLink onClick={() => onView("History")}>
          Open History: every run, open or compare
        </PanelLink>
        <PanelLink onClick={() => onView("Compare")}>
          Compare backends
        </PanelLink>
      </div>
    </div>
  );
}

function PanelLink({
  onClick,
  children,
}: {
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="rounded-md px-2 py-1 text-left text-caption text-muted-foreground transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      {children}
    </button>
  );
}
