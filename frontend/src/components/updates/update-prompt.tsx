import { desktop } from "@/lib/api/app-settings";
import { type InstallResult, type UpdateStatus, updates } from "@/lib/api/updates";
import { formatBytes } from "@/lib/datasets/upload";
import { X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

/**
 * "Qaulium Studio X is available": shown in a corner, never in the way, never installing by itself.
 * Update now downloads and verifies, then hands the installer to the system (its own password prompt);
 * Later hides it for this session; Skip this version does not offer it again.
 */
export function UpdatePrompt() {
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [later, setLater] = useState<string | null>(null);
  const [notes, setNotes] = useState(false);
  const [result, setResult] = useState<InstallResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    updates
      .status()
      .then(setStatus)
      .catch(() => {});
  }, []);
  useEffect(() => {
    refresh();
    const t = window.setInterval(refresh, 60_000);
    return () => window.clearInterval(t);
  }, [refresh]);
  // While downloading, follow the progress closely.
  const downloading = status?.progress.state === "downloading";
  useEffect(() => {
    if (!downloading) return;
    const t = window.setInterval(refresh, 500);
    return () => window.clearInterval(t);
  }, [downloading, refresh]);

  const rel = status?.last?.studio;
  if (!status || !rel || !rel.newer || rel.skipped || later === rel.version) return null;
  const p = status.progress;
  const mine = p.version === rel.version;
  const pct = mine && p.total ? Math.min(100, Math.round(((p.done ?? 0) / p.total) * 100)) : 0;

  return (
    <aside
      aria-labelledby="update-title"
      className="fixed bottom-12 right-4 z-40 flex w-[360px] flex-col gap-2 rounded-lg bg-panel p-4 text-[13px] shadow-overlay ring-1 ring-ink/[0.08]"
    >
      <div className="flex items-start gap-2">
        <h2 id="update-title" className="flex-1 font-medium text-foreground">
          Qaulium Studio {rel.version} is available
        </h2>
        <button
          type="button"
          aria-label="Later"
          onClick={() => setLater(rel.version)}
          className="flex h-5 w-5 items-center justify-center rounded text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      <p className="text-muted-foreground">
        You have {status.current}.
        {rel.below_minimum ? " This version is no longer supported by the publisher." : ""}
        {rel.artifact ? ` Download: ${formatBytes(rel.artifact.size)}.` : ""}
      </p>
      {rel.notes ? (
        <>
          <button
            type="button"
            aria-expanded={notes}
            onClick={() => setNotes((n) => !n)}
            className="self-start text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            {notes ? "Hide what's new" : "What's new"}
          </button>
          {notes ? <pre className="max-h-40 overflow-auto whitespace-pre-wrap font-sans text-[12px] text-foreground">{rel.notes}</pre> : null}
        </>
      ) : null}
      {rel.artifact_missing ? <p className="text-status-warn">{rel.artifact_missing}.</p> : null}
      {mine && p.state === "downloading" ? (
        <div className="flex flex-col gap-1">
          <progress
            className="h-1 w-full appearance-none overflow-hidden rounded bg-background [&::-moz-progress-bar]:bg-accent [&::-webkit-progress-bar]:bg-background [&::-webkit-progress-value]:bg-accent"
            aria-label="Downloading the update"
            max={100}
            value={pct}
          />
          <output className="text-[12px] text-muted-foreground">
            Downloading {formatBytes(p.done ?? 0)} of {formatBytes(p.total ?? 0)}
          </output>
        </div>
      ) : null}
      {mine && p.state === "failed" ? <p role="alert" className="text-status-error">{p.error}</p> : null}
      {error ? <p role="alert" className="text-status-error">{error}</p> : null}
      {result ? (
        <p role={result.installed === false ? "alert" : undefined} className={result.installed === false ? "text-status-warn" : "text-foreground"}>
          {result.installed ? "Installed. " : ""}
          {result.reason}
          {result.installed === false && result.path ? ` The verified installer is ${result.path}.` : ""}
        </p>
      ) : null}
      <div className="flex flex-wrap justify-end gap-2 pt-1">
        {!result?.installed ? (
          <button
            type="button"
            onClick={() => void updates.skip(rel.version).then(setStatus)}
            className="rounded-md px-2.5 py-1 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            Skip this version
          </button>
        ) : null}
        <button
          type="button"
          onClick={() => setLater(rel.version)}
          className="rounded-md px-2.5 py-1 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          Later
        </button>
        {result?.installed ? (
          desktop() ? (
            <button
              type="button"
              onClick={() => void desktop()?.restart()}
              className="rounded-md bg-foreground px-3 py-1 text-background hover:bg-foreground/90 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              Restart now
            </button>
          ) : null
        ) : mine && p.state === "verified" ? (
          <button
            type="button"
            onClick={async () => {
              setError(null);
              try {
                setResult(await updates.install());
              } catch (e) {
                setError((e as Error).message);
              }
            }}
            className="rounded-md bg-foreground px-3 py-1 text-background hover:bg-foreground/90 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            Install
          </button>
        ) : (
          <button
            type="button"
            disabled={!rel.artifact || (mine && p.state === "downloading")}
            onClick={async () => {
              setError(null);
              try {
                setStatus(await updates.download());
              } catch (e) {
                setError((e as Error).message);
              }
            }}
            className="rounded-md bg-foreground px-3 py-1 text-background hover:bg-foreground/90 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60"
          >
            {mine && p.state === "failed" ? "Try again" : "Update now"}
          </button>
        )}
      </div>
    </aside>
  );
}

/** Settings → Updates: check now, and what the last check found. */
export function UpdatesPanel() {
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    updates
      .status()
      .then(setStatus)
      .catch((e: Error) => setError(e.message));
  }, []);
  const last = status?.last;
  return (
    <section aria-labelledby="settings-update-check" className="flex flex-col gap-2">
      <h2 id="settings-update-check" className="text-[12px] font-medium uppercase tracking-wide text-faint">
        Updates
      </h2>
      <div className="flex flex-col gap-2 rounded-lg bg-panel px-4 py-3 text-[13px]">
        <p className="text-foreground">
          This is Qaulium Studio {status?.current ?? "…"}
          {status ? ` (${status.platform}, ${status.channel} channel)` : ""}.
        </p>
        {status?.off ? <p className="text-muted-foreground">Checking is off: {status.off}.</p> : null}
        {last?.checked_at ? (
          <p className="text-muted-foreground">
            Last checked {new Date(last.checked_at * 1000).toLocaleString()}:{" "}
            {last.studio ? (last.studio.newer ? `${last.studio.version} is available${last.studio.skipped ? " (skipped)" : ""}.` : "up to date.") : "the release could not be read."}
            {last.extensions?.length ? ` ${last.extensions.filter((e) => e.update).length} extension update(s).` : ""}
          </p>
        ) : null}
        {last?.errors?.map((e) => (
          <p key={e.what} className="text-status-warn">
            {e.what}: {e.message}
          </p>
        ))}
        {error ? <p role="alert" className="text-status-error">{error}</p> : null}
        <button
          type="button"
          disabled={busy || Boolean(status?.off)}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              await updates.check();
              setStatus(await updates.status());
            } catch (e) {
              setError((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
          className="self-start rounded-md bg-background px-3 py-1.5 text-foreground ring-1 ring-ink/10 hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring disabled:opacity-60"
        >
          {busy ? "Checking…" : "Check now"}
        </button>
      </div>
    </section>
  );
}
