import { relativeTime } from "@/components/studio/project-navigator";
import type { QStudioRun } from "@/hooks/use-qstudio-run";
import {
  type RunDiff,
  type RunRecord,
  type RunSummary,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { GitCompare, History, Loader2, RotateCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

/**
 * Every run of this workflow, kept by the backend across restarts. A run can
 * be re-run exactly (its stored IR, backends, condition sets and seeds), its
 * results reopened, and any two runs diffed.
 */
export function RunHistoryView({
  workflowId,
  run,
  onShowRecord,
  onRerunStarted,
}: {
  workflowId: string;
  run: QStudioRun;
  onShowRecord: (record: RunRecord) => void;
  onRerunStarted: () => void;
}) {
  const [rows, setRows] = useState<RunSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [diff, setDiff] = useState<RunDiff | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .runs({ workflow_id: workflowId, limit: 100 })
      .then((r) => {
        setRows(r);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [workflowId]);

  // Refresh when a run of this workflow finishes.
  // biome-ignore lint/correctness/useExhaustiveDependencies: refresh on status change
  useEffect(load, [load, run.state.status]);

  const toggle = (id: string) =>
    setSelected((cur) =>
      cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id].slice(-2),
    );

  useEffect(() => {
    setDiff(null);
    if (selected.length !== 2) return;
    // Older run first, so "delta" reads as change over time.
    const [a, b] = [...selected].sort((x, y) => {
      const rx = rows?.find((r) => r.id === x)?.created ?? 0;
      const ry = rows?.find((r) => r.id === y)?.created ?? 0;
      return rx - ry;
    });
    api
      .diff(a, b)
      .then(setDiff)
      .catch((e: Error) => setError(e.message));
  }, [selected, rows]);

  const rerun = async (id: string) => {
    const res = await run.rerun(id);
    if (!res) return;
    setNotice(
      res.versions_changed.length
        ? `Re-running with the stored IR and settings. Installed versions differ from that run's: ${res.versions_changed.join(", ")}.`
        : "Re-running with the stored IR, backends, settings and seeds.",
    );
    onRerunStarted();
  };

  const open = async (id: string) => {
    try {
      onShowRecord(await api.run(id));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="custom-scroll h-full w-full overflow-y-auto bg-background">
      <div className="mx-auto flex max-w-3xl flex-col gap-5 px-8 py-10">
        <header className="flex items-center gap-2">
          <History className="h-4 w-4 text-muted-foreground" />
          <h2 className="text-[13px] font-semibold text-foreground">
            Run history
          </h2>
          <span className="text-caption text-faint">
            kept by the backend · select two runs to compare them
          </span>
        </header>

        {error ? (
          <p className="text-caption text-port-params">
            History unavailable: {error}
          </p>
        ) : null}
        {notice ? (
          <p className="text-caption text-muted-foreground">{notice}</p>
        ) : null}

        {rows === null && !error ? (
          <p className="flex items-center gap-2 text-caption text-faint">
            <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading…
          </p>
        ) : rows?.length === 0 ? (
          <p className="text-caption text-faint">
            No runs yet. Run this workflow from the Run tab.
          </p>
        ) : rows ? (
          <ul className="flex flex-col overflow-hidden rounded-lg bg-panel">
            {rows.map((r) => (
              <li
                key={r.id}
                className="flex items-center gap-3 border-b border-ink/[0.04] px-3 py-2 text-caption last:border-b-0"
              >
                <input
                  type="checkbox"
                  aria-label={`Select run ${r.id}`}
                  checked={selected.includes(r.id)}
                  onChange={() => toggle(r.id)}
                />
                <span
                  className={cn(
                    "w-[72px] shrink-0 font-mono",
                    // Status colours, not the port colours (cyan on light grey was 1.9:1, axe).
                    r.status === "succeeded"
                      ? "text-status-ok"
                      : r.status === "failed"
                        ? "text-status-error"
                        : "text-faint",
                  )}
                >
                  {r.status}
                </span>
                <span className="min-w-0 flex-1 truncate text-foreground">
                  {r.backends?.join(", ")}
                  <span className="ml-2 font-mono text-faint" title={r.ir_hash}>
                    IR {r.ir_hash.slice(7, 15)}
                  </span>
                  {r.rerun_of ? (
                    <span className="ml-2 text-faint">re-run</span>
                  ) : null}
                  {r.compare_id ? (
                    <span className="ml-2 text-faint">compare</span>
                  ) : null}
                  {r.cached_from ? (
                    <span
                      className="ml-2 text-faint"
                      title={`Served from cache: same result as run ${r.cached_from}`}
                    >
                      cached
                    </span>
                  ) : null}
                </span>
                <span
                  className="shrink-0 text-faint"
                  title={
                    r.created ? new Date(r.created * 1000).toLocaleString() : ""
                  }
                >
                  {r.created
                    ? relativeTime(new Date(r.created * 1000).toISOString())
                    : ""}
                </span>
                <button
                  type="button"
                  disabled={r.status !== "succeeded"}
                  title={
                    r.status === "succeeded"
                      ? undefined
                      : `This run ${r.status === "failed" ? "failed" : `is ${r.status}`}: it has no results`
                  }
                  onClick={() => open(r.id)}
                  className="shrink-0 rounded-md bg-panel-raised px-2 py-0.5 text-foreground hover:bg-ink/10 disabled:opacity-40"
                >
                  Results
                </button>
                <button
                  type="button"
                  onClick={() => rerun(r.id)}
                  title="Same IR, backends, settings and seeds"
                  className="flex shrink-0 items-center gap-1 rounded-md bg-panel-raised px-2 py-0.5 text-foreground hover:bg-ink/10"
                >
                  <RotateCw className="h-3 w-3" /> Re-run
                </button>
              </li>
            ))}
          </ul>
        ) : null}

        {diff ? <DiffPanel diff={diff} /> : null}
      </div>
    </div>
  );
}

const fmt = (v: unknown) =>
  v === undefined || v === null
    ? "—"
    : typeof v === "number"
      ? Number.isInteger(v)
        ? String(v)
        : v.toPrecision(5)
      : JSON.stringify(v);

function DiffPanel({ diff }: { diff: RunDiff }) {
  const g = diff.graph;
  const graphChanges =
    g.nodes_added.length +
    g.nodes_removed.length +
    g.nodes_changed.length +
    g.edges_added.length +
    g.edges_removed.length +
    g.edges_changed.length;
  return (
    <section className="flex flex-col gap-4 rounded-lg bg-panel p-4 text-caption">
      <h3 className="flex items-center gap-2 text-[13px] font-semibold text-foreground">
        <GitCompare className="h-4 w-4 text-muted-foreground" />
        Diff · {diff.a.slice(0, 8)} → {diff.b.slice(0, 8)}
        <span className="font-normal text-faint">
          {diff.same_ir ? "same IR" : "different IR"}
        </span>
      </h3>

      <div>
        <h4 className="mb-1 text-faint">Graph</h4>
        {graphChanges === 0 ? (
          <p className="text-muted-foreground">No changes.</p>
        ) : (
          <ul className="flex flex-col gap-0.5 font-mono text-muted-foreground">
            {g.nodes_added.map((n) => (
              <li key={`+${n}`}>+ node {n}</li>
            ))}
            {g.nodes_removed.map((n) => (
              <li key={`-${n}`}>− node {n}</li>
            ))}
            {g.nodes_changed.flatMap((n) =>
              n.params.map((p) => (
                <li key={`${n.id}.${p.name}`}>
                  ~ {n.id}.{p.name}: {fmt(p.a)} → {fmt(p.b)}
                </li>
              )),
            )}
            {g.edges_added.map((e) => (
              <li key={`+${e}`}>+ edge {e}</li>
            ))}
            {g.edges_removed.map((e) => (
              <li key={`-${e}`}>− edge {e}</li>
            ))}
            {g.edges_changed.map((e) => (
              <li key={`~${e.edge}`}>
                ~ edge {e.edge}: {fmt(e.a)} → {fmt(e.b)}
              </li>
            ))}
          </ul>
        )}
      </div>

      {diff.config.length || diff.versions.length ? (
        <div>
          <h4 className="mb-1 text-faint">Setup</h4>
          <ul className="flex flex-col gap-0.5 font-mono text-muted-foreground">
            {[...diff.config, ...diff.versions].map((c) => (
              <li key={c.name}>
                ~ {c.name}: {fmt(c.a)} → {fmt(c.b)}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div>
        <h4 className="mb-1 text-faint">
          Distributions · total-variation distance (scale: 0 = identical, 1 =
          disjoint)
        </h4>
        {diff.distributions.length === 0 ? (
          <p className="text-muted-foreground">No distributions to compare.</p>
        ) : (
          <ul className="flex flex-col gap-1">
            {diff.distributions.map((d) => (
              <li key={d.key} className="flex items-center gap-3">
                <span className="w-48 shrink-0 truncate font-mono text-muted-foreground">
                  {d.key}
                </span>
                {d.tvd === null ? (
                  <span className="text-faint">only in run {d.in}</span>
                ) : (
                  <>
                    <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink/[0.06]">
                      <span
                        className="block h-full rounded-full bg-port-result"
                        style={{ width: `${Math.max(1, d.tvd * 100)}%` }}
                      />
                    </span>
                    <span className="w-16 shrink-0 text-right font-mono text-foreground">
                      {d.tvd.toFixed(4)}
                    </span>
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      {diff.values.length ? (
        <div>
          <h4 className="mb-1 text-faint">Values that changed</h4>
          <table className="w-full font-mono">
            <tbody>
              {diff.values.map((v) => (
                <tr key={v.key} className="text-muted-foreground">
                  <td className="py-0.5 pr-3">{v.key}</td>
                  <td className="py-0.5 pr-3 text-right">{fmt(v.a)}</td>
                  <td className="py-0.5 pr-3 text-right">{fmt(v.b)}</td>
                  <td className="py-0.5 text-right text-foreground">
                    {v.delta === null ? "" : `Δ ${fmt(v.delta)}`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
