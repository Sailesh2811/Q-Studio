import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { type ProjectRow, projectsApi } from "@/lib/api/projects";
import { cn } from "@/lib/cn";
import { exactTime, fromEpoch, timeLabel } from "@/lib/time-label";
import { useCallback, useEffect, useState } from "react";

/** Days a deleted project stays in the Trash (the server's TRASH_DAYS). */
const TRASH_DAYS = 30;

/**
 * Deleted projects: restore one (with its workflows), or delete it for good
 * after a second click. The server purges anything older than 30 days.
 */
export function ProjectTrashDialog({
  open,
  onOpenChange,
  onRestored,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** A project came back: re-read the project list. */
  onRestored: (id: string) => void;
}) {
  const [rows, setRows] = useState<ProjectRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    projectsApi
      .list(true)
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(() => {
    if (!open) return;
    setRows(null);
    setConfirming(null);
    load();
  }, [open, load]);

  const act = (id: string, run: () => Promise<unknown>, after?: () => void) => {
    setBusy(id);
    setError(null);
    run()
      .then(() => {
        setRows((r) => r?.filter((x) => x.id !== id) ?? null);
        after?.();
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => {
        setBusy(null);
        setConfirming(null);
      });
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="h-fit max-h-[80vh] w-[min(30rem,94vw)] gap-3 overflow-y-auto p-4">
        <DialogTitle className="text-[14px] font-medium">
          Deleted projects
        </DialogTitle>
        <p className="text-[12.5px] text-muted-foreground">
          Projects stay here for {TRASH_DAYS} days, then they and their
          workflows are removed for good. Runs, datasets and artifacts are not
          affected.
        </p>
        {error ? (
          <p role="alert" className="text-caption text-status-error">
            {error}
          </p>
        ) : null}
        {rows === null && !error ? (
          <p className="text-caption text-faint" aria-busy="true">
            Loading…
          </p>
        ) : rows?.length === 0 ? (
          <p className="text-caption text-faint">The Trash is empty.</p>
        ) : (
          <ul className="flex flex-col" data-list="project-trash">
            {rows?.map((p) => {
              const left = p.deleted_at
                ? Math.max(
                    0,
                    Math.ceil(
                      TRASH_DAYS - (Date.now() / 1000 - p.deleted_at) / 86400,
                    ),
                  )
                : null;
              return (
                <li
                  key={p.id}
                  className="flex items-center gap-2 border-b border-divider py-2 text-[12.5px] last:border-b-0"
                >
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span className="truncate text-foreground" title={p.name}>
                      {p.name}
                    </span>
                    <span className="text-caption text-faint">
                      {p.workflows ?? 0} workflow
                      {p.workflows === 1 ? "" : "s"}
                      {p.deleted_at ? (
                        <>
                          {" · deleted "}
                          <span title={exactTime(fromEpoch(p.deleted_at))}>
                            {timeLabel(fromEpoch(p.deleted_at))}
                          </span>
                          {left !== null
                            ? ` · removed in ${left} day${left === 1 ? "" : "s"}`
                            : ""}
                        </>
                      ) : null}
                    </span>
                  </span>
                  <button
                    type="button"
                    disabled={busy === p.id}
                    data-control="project-trash.restore"
                    onClick={() =>
                      act(
                        p.id,
                        () => projectsApi.restore(p.id),
                        () => onRestored(p.id),
                      )
                    }
                    className={BUTTON}
                  >
                    Restore
                  </button>
                  {confirming === p.id ? (
                    <button
                      type="button"
                      disabled={busy === p.id}
                      data-control="project-trash.purge-confirm"
                      onClick={() =>
                        act(p.id, () => projectsApi.remove(p.id, true))
                      }
                      className={cn(
                        BUTTON,
                        "bg-status-error/15 text-status-error hover:bg-status-error/25",
                      )}
                    >
                      Delete for good
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={busy === p.id}
                      data-control="project-trash.purge"
                      onClick={() => setConfirming(p.id)}
                      className={BUTTON}
                    >
                      Delete permanently…
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </DialogContent>
    </Dialog>
  );
}

const BUTTON =
  "h-7 shrink-0 rounded-md bg-panel-raised px-2.5 text-[12px] text-foreground transition-colors hover:bg-ink/10 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";
