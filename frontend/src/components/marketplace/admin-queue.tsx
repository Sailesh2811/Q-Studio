import { useNotice } from "@/components/ui/notices";
import { type Report, market } from "@/lib/api/marketplace";
import { cn } from "@/lib/cn";
import { exactTime, fromEpoch, timeLabel } from "@/lib/time-label";
import { ArrowLeft } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

const STATUSES = ["open", "actioned", "dismissed"] as const;

/** Platform admins (QSTUDIO_ADMINS): reports to review; takedown suspends a listing. */
export function AdminQueue({
  onBack,
  onOpen,
}: {
  onBack: () => void;
  onOpen: (listingId: string) => void;
}) {
  const notice = useNotice();
  const [status, setStatus] = useState<(typeof STATUSES)[number]>("open");
  const [items, setItems] = useState<Report[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});

  const load = useCallback(() => {
    setItems(null);
    setError(null);
    market
      .reports(status)
      .then(setItems)
      .catch((e: Error) => setError(e.message));
  }, [status]);
  useEffect(() => {
    load();
  }, [load]);

  const resolve = (r: Report, action: "dismiss" | "takedown" | "restore") =>
    market
      .resolve(r.id, action, notes[r.id] ?? "")
      .then(() => {
        notice({
          message:
            action === "takedown"
              ? `"${r.title}" is suspended.`
              : action === "restore"
                ? `"${r.title}" is published again.`
                : "Report dismissed.",
        });
        load();
      })
      .catch((e: Error) => notice({ tone: "error", message: e.message }));

  return (
    <div className="flex h-full min-h-0 flex-col gap-3 px-6 py-4">
      <button
        type="button"
        onClick={onBack}
        className="flex w-fit items-center gap-1 rounded-md px-1 text-caption text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
        Marketplace
      </button>
      <h1 className="text-heading-3">Reports</h1>
      <div role="tablist" aria-label="Report status" className="flex gap-1">
        {STATUSES.map((s) => (
          <button
            key={s}
            type="button"
            role="tab"
            aria-selected={status === s}
            onClick={() => setStatus(s)}
            className={cn(
              "rounded-md px-2.5 py-1 text-body-sm capitalize",
              status === s
                ? "bg-panel-raised text-foreground"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {s}
          </button>
        ))}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {error ? (
          <p role="alert" className="text-body-sm text-muted-foreground">
            {error}
          </p>
        ) : items === null ? (
          <p className="text-body-sm text-faint">Loading…</p>
        ) : items.length === 0 ? (
          <p className="text-body-sm text-muted-foreground">
            No {status} reports.
          </p>
        ) : (
          <ul className="flex max-w-3xl flex-col gap-3">
            {items.map((r) => (
              <li
                key={r.id}
                className="flex flex-col gap-2 rounded-lg p-3 ring-1 ring-divider"
              >
                <div className="flex items-center gap-2 text-body-sm">
                  <button
                    type="button"
                    onClick={() => onOpen(r.listing_id)}
                    className="font-medium underline-offset-2 hover:underline"
                  >
                    {r.title}
                  </button>
                  <span className="text-caption text-faint">
                    listing {r.listing_status}
                  </span>
                  <span
                    className="ml-auto text-caption text-faint"
                    title={exactTime(fromEpoch(r.created))}
                  >
                    {timeLabel(fromEpoch(r.created))}
                  </span>
                </div>
                <p className="whitespace-pre-line text-body-sm text-muted-foreground">
                  {r.reason}
                </p>
                {status === "open" ? (
                  <>
                    <input
                      aria-label="Review notes"
                      placeholder="Notes (kept with the decision)"
                      value={notes[r.id] ?? ""}
                      onChange={(e) =>
                        setNotes((n) => ({ ...n, [r.id]: e.target.value }))
                      }
                      className="h-8 rounded-md bg-background px-2 text-body-sm ring-1 ring-divider focus:outline-none focus-visible:ring-ring"
                    />
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={() => void resolve(r, "takedown")}
                        className="h-8 rounded-md px-3 text-body-sm text-status-error ring-1 ring-status-error/50 hover:bg-status-error/10"
                      >
                        Take down
                      </button>
                      <button
                        type="button"
                        onClick={() => void resolve(r, "dismiss")}
                        className="h-8 rounded-md px-3 text-body-sm ring-1 ring-divider hover:bg-panel-raised"
                      >
                        Dismiss
                      </button>
                    </div>
                  </>
                ) : r.listing_status === "suspended" ? (
                  <button
                    type="button"
                    onClick={() => void resolve(r, "restore")}
                    className="h-8 w-fit rounded-md px-3 text-body-sm ring-1 ring-divider hover:bg-panel-raised"
                  >
                    Restore listing
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
