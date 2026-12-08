import { useCallback, useEffect, useState } from "react";
import { type HostStatus, type InstalledExt, logLines, vsx } from "@/lib/api/vsx";
import { diagnosticBundle } from "./model";
import { StateBlock, btn } from "./ui";

/** Logs: the tail of the extension's log with a refresh. */
export function LogsTab({ id }: { id: string }) {
  const [lines, setLines] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        setLines(logLines(await vsx.logs(id, 200, signal)));
      } catch (e) {
        if ((e as Error).name !== "AbortError") setError((e as Error).message);
      } finally {
        setLoading(false);
      }
    },
    [id],
  );
  useEffect(() => {
    const ctl = new AbortController();
    void load(ctl.signal);
    return () => ctl.abort();
  }, [load]);

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-2">
        <button type="button" onClick={() => void load()} disabled={loading} className={btn()}>
          {loading ? "Refreshing…" : "Refresh"}
        </button>
        <span className="text-[12px] text-muted-foreground">Last 200 lines</span>
      </div>
      {error ? (
        <StateBlock kind="error" onRetry={() => void load()}>
          The log could not be read: {error}
        </StateBlock>
      ) : lines === null ? (
        <StateBlock kind="loading">Reading the log…</StateBlock>
      ) : lines.length === 0 ? (
        <StateBlock kind="empty">This extension has written nothing to its log yet.</StateBlock>
      ) : (
        <textarea readOnly aria-label="Extension log" rows={16} value={lines.join("\n")} className="w-full resize-y rounded-md bg-panel p-3 font-mono text-[12px] leading-snug text-foreground" />
      )}
    </div>
  );
}

/** Runtime: the extension host's state and errors, and "Report error", which copies a diagnostic bundle. */
export function RuntimeTab({ ext }: { ext: Pick<InstalledExt, "id" | "version" | "state" | "problems"> & { installedVersion?: string | null } }) {
  const [host, setHost] = useState<HostStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [copied, setCopied] = useState<string | null>(null);
  const [bundle, setBundle] = useState<string | null>(null);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` re-runs the read on Refresh
  useEffect(() => {
    const ctl = new AbortController();
    setError(null);
    vsx
      .host(ctl.signal)
      .then(setHost)
      .catch((e: Error) => e.name !== "AbortError" && setError(e.message));
    return () => ctl.abort();
  }, [attempt]);

  const report = async () => {
    setCopied(null);
    let logs: string[] = [];
    try {
      logs = logLines(await vsx.logs(ext.id, 30));
    } catch (e) {
      logs = [`(the log could not be read: ${(e as Error).message})`];
    }
    const text = diagnosticBundle(
      { id: ext.id, version: ext.installedVersion ?? ext.version, state: ext.state, problems: ext.problems },
      host,
      logs,
    );
    try {
      await navigator.clipboard.writeText(text);
      setCopied("Diagnostic bundle copied to the clipboard.");
    } catch {
      setCopied("The clipboard is not available here; the bundle is shown below so you can copy it.");
      setBundle(text);
    }
  };
  const loaded = host?.loaded.some((l) => l.toLowerCase() === ext.id.toLowerCase());
  return (
    <div className="flex flex-col gap-3 text-[13px]">
      {error ? (
        <StateBlock kind="error" onRetry={() => setAttempt((a) => a + 1)}>
          The extension host status could not be read: {error}
        </StateBlock>
      ) : host === null ? (
        <StateBlock kind="loading">Reading the host status…</StateBlock>
      ) : (
        <dl className="grid max-w-[520px] grid-cols-[160px_1fr] gap-x-3 gap-y-1">
          <dt className="text-muted-foreground">Host</dt>
          <dd data-host-state={host.state}>{host.state}</dd>
          <dt className="text-muted-foreground">This extension</dt>
          <dd>{loaded ? "loaded in the host" : "not loaded in the host"}</dd>
          <dt className="text-muted-foreground">Extension state</dt>
          <dd>{ext.state}</dd>
          <dt className="text-muted-foreground">Process</dt>
          <dd>
            pid {host.pid ?? "none"}, {host.restarts} restart{host.restarts === 1 ? "" : "s"}
            {host.memoryMb !== null ? `, ${host.memoryMb} MB` : ""}
          </dd>
        </dl>
      )}
      {ext.problems?.length ? (
        <div>
          <h3 className="mb-1 font-medium text-status-error">Errors</h3>
          <ul className="list-disc pl-5">
            {ext.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="text-muted-foreground">No errors are recorded for this extension.</p>
      )}
      {host?.errors?.length ? (
        <ul aria-label="Host errors" className="list-disc pl-5 text-status-error">
          {host.errors.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      ) : null}
      <div className="flex items-center gap-3">
        <button type="button" onClick={() => void report()} className={btn()}>
          Report error
        </button>
        <button type="button" onClick={() => setAttempt((a) => a + 1)} className={btn()}>
          Refresh
        </button>
        <output className="text-muted-foreground">
          {copied}
        </output>
      </div>
      {bundle ? (
        <textarea readOnly aria-label="Diagnostic bundle" rows={10} value={bundle} className="w-full resize-y rounded-md bg-panel p-3 font-mono text-[12px]" />
      ) : null}
    </div>
  );
}
