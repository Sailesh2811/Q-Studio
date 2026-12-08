import {
  type ProvenanceManifest,
  type Verification,
  middlewareApi,
} from "@/lib/api/middleware";
import { useState } from "react";

const WORD: Record<Verification["status"], string> = {
  verified: "Signature verified",
  unsigned: "Unsigned (hashes intact)",
  failed: "Verification failed",
};

/**
 * A finished run's provenance bundle (Phase 2.3): its verification, the hash
 * of every entry, what it records about checks, and the archive to export.
 * "Unsigned" is never shown as verified.
 */
export function ProvenancePanel({ runId }: { runId: string }) {
  const [data, setData] = useState<{
    manifest: ProvenanceManifest;
    verification: Verification;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => {
    setBusy(true);
    setError(null);
    middlewareApi
      .provenance(runId)
      .then(setData)
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };
  if (!data)
    return (
      <div
        className="flex items-center gap-2 text-caption"
        data-provenance="closed"
      >
        <button
          type="button"
          onClick={load}
          disabled={busy}
          className="rounded bg-panel-raised px-2 py-1 text-foreground focus-visible:outline focus-visible:outline-2 disabled:opacity-50"
        >
          {busy ? "Loading provenance…" : "Show provenance"}
        </button>
        {error ? <span className="text-status-error">{error}</span> : null}
      </div>
    );
  const { manifest: m, verification: v } = data;
  const meta = m.meta as {
    checks_off?: boolean;
    verified_by_checks?: boolean;
    kind?: string;
  };
  return (
    <section
      aria-label="Provenance"
      className="flex flex-col gap-2 rounded-lg bg-panel p-3 text-caption"
      data-provenance={v.status}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={
            v.status === "verified"
              ? "text-status-ok"
              : v.status === "failed"
                ? "text-status-error"
                : "text-muted-foreground"
          }
        >
          {WORD[v.status]}
        </span>
        {v.key_id ? <span className="text-faint">key {v.key_id}</span> : null}
        <button
          type="button"
          className="ml-auto rounded bg-panel-raised px-2 py-1 text-foreground focus-visible:outline focus-visible:outline-2 disabled:opacity-50"
          disabled={v.status === "failed"}
          onClick={() =>
            middlewareApi
              .downloadBundle(runId)
              .catch((e: Error) => setError(e.message))
          }
        >
          Export bundle
        </button>
      </div>
      {v.reason ? (
        <p className="text-[11px] text-muted-foreground">{v.reason}</p>
      ) : null}
      <p className="text-[11px] text-muted-foreground">
        {meta.checks_off
          ? "Checks were off or not run for this run: it is not verified by checks."
          : meta.verified_by_checks
            ? "Its checks passed before it ran."
            : "Its checks did not all pass."}
      </p>
      <p className="font-mono text-[11px] text-faint">
        manifest {m.manifest_hash}
      </p>
      <table className="w-fit text-[11px]">
        <caption className="sr-only">Bundle entries and their hashes</caption>
        <tbody className="font-mono">
          {Object.entries(m.entries).map(([name, e]) => (
            <tr key={name}>
              <td className="pr-3 text-foreground">{name}</td>
              <td className="pr-3 text-right text-muted-foreground">
                {e.bytes} B
              </td>
              <td className="text-faint">{e.sha256.slice(0, 16)}…</td>
            </tr>
          ))}
        </tbody>
      </table>
      {error ? <p className="text-status-error">{error}</p> : null}
    </section>
  );
}
