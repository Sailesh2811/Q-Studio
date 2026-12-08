import {
  type ConditionSet,
  type DatasetVersionSummary,
  type WorkflowRef,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { ChevronDown, ChevronRight, Database } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

type Sweep = Awaited<ReturnType<typeof api.dataSweep>>;

const fmt = (v: number) =>
  Math.abs(v) >= 1e4 || (v !== 0 && Math.abs(v) < 1e-3)
    ? v.toExponential(3)
    : Number(v.toPrecision(5)).toString();

/**
 * Run the whole graph once per dataset version × split seed (each point its
 * own run, with its own artifacts) and compare their numeric results.
 * Changing the data changes every stage after it, so this is not the
 * circuit sweep above (which re-binds one stage's angles).
 */
export function DataSweep({
  graph,
  backend,
  conditions,
  workflow,
  disabled,
  onOpenRun,
}: {
  graph: QStudioGraph;
  backend: string;
  conditions: Partial<ConditionSet>;
  workflow?: WorkflowRef;
  disabled: boolean;
  onOpenRun?: (runId: string) => void;
}) {
  const nodes = useMemo(
    () =>
      graph.nodes
        .filter(
          (n) =>
            n.type === "dataset" &&
            typeof n.params?.dataset_id === "string" &&
            n.params.dataset_id,
        )
        .map((n) => ({ id: n.id, dataset: String(n.params?.dataset_id) })),
    [graph],
  );
  const [open, setOpen] = useState(false);
  const [node, setNode] = useState(nodes[0]?.id ?? "");
  const [versions, setVersions] = useState<DatasetVersionSummary[]>([]);
  const [chosen, setChosen] = useState<number[]>([]);
  const [seeds, setSeeds] = useState("0, 1, 2");
  const [sweep, setSweep] = useState<{ id: string; node: string } | null>(null);
  const [table, setTable] = useState<Sweep | null>(null);
  const [error, setError] = useState<string | null>(null);

  const dataset = nodes.find((n) => n.id === node)?.dataset;
  useEffect(() => {
    if (!open || !dataset) return;
    api
      .datasetVersions(dataset)
      .then((v) => {
        setVersions(v);
        setChosen((c) => (c.length ? c : v.slice(0, 1).map((x) => x.version)));
      })
      .catch((e: Error) => setError(e.message));
  }, [open, dataset]);

  useEffect(() => {
    if (!sweep) return;
    let live = true;
    const tick = () =>
      api
        .dataSweep(sweep.id, sweep.node)
        .then((t) => {
          if (!live) return;
          setTable(t);
          if (!t.done) window.setTimeout(tick, 1500);
        })
        .catch((e: Error) => live && setError(e.message));
    tick();
    return () => {
      live = false;
    };
  }, [sweep]);

  if (!nodes.length) return null;
  const seedList = seeds
    .split(/[\s,]+/)
    .filter(Boolean)
    .map(Number)
    .filter((n) => Number.isInteger(n));
  const count = chosen.length * Math.max(1, seedList.length);
  const columns = table
    ? [...new Set(table.points.flatMap((p) => Object.keys(p.results)))].sort()
    : [];

  return (
    <section className="rounded-lg bg-panel">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px] text-foreground"
      >
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 text-faint" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-faint" />
        )}
        <Database className="h-3.5 w-3.5 text-faint" aria-hidden="true" />
        Sweep the data
        <span className="text-[11.5px] text-faint">
          dataset versions × split seeds, one run each
        </span>
      </button>
      {open ? (
        <div className="flex flex-col gap-3 px-3 pb-3">
          <div className="flex flex-wrap items-end gap-3 text-[12px]">
            {nodes.length > 1 ? (
              <label className="flex flex-col gap-1 text-muted-foreground">
                Dataset node
                <select
                  value={node}
                  onChange={(e) => {
                    setNode(e.target.value);
                    setChosen([]);
                  }}
                  className="rounded-md bg-panel-raised px-2 py-1 text-foreground focus:outline-none"
                >
                  {nodes.map((n) => (
                    <option key={n.id} value={n.id}>
                      {n.id}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <fieldset className="flex flex-col gap-1">
              <legend className="pb-1 text-muted-foreground">Versions</legend>
              <div className="flex flex-wrap gap-1.5">
                {versions.map((v) => (
                  <label
                    key={v.version}
                    className={cn(
                      "flex items-center gap-1 rounded-md px-2 py-1 font-mono",
                      chosen.includes(v.version)
                        ? "bg-panel-raised text-foreground"
                        : "text-muted-foreground",
                    )}
                  >
                    <input
                      type="checkbox"
                      checked={chosen.includes(v.version)}
                      onChange={() =>
                        setChosen((c) =>
                          c.includes(v.version)
                            ? c.filter((x) => x !== v.version)
                            : [...c, v.version].sort((a, b) => a - b),
                        )
                      }
                    />
                    v{v.version} · {v.rows} rows
                  </label>
                ))}
              </div>
            </fieldset>
            <label className="flex flex-col gap-1 text-muted-foreground">
              Split seeds
              <input
                value={seeds}
                onChange={(e) => setSeeds(e.target.value)}
                className="w-32 rounded-md bg-panel-raised px-2 py-1 font-mono text-foreground focus:outline-none"
              />
            </label>
            <button
              type="button"
              disabled={
                disabled || !chosen.length || !seedList.length || count > 50
              }
              onClick={async () => {
                setError(null);
                setTable(null);
                try {
                  const r = await api.startDataSweep({
                    graph,
                    node,
                    versions: chosen,
                    seeds: seedList,
                    backends: [backend],
                    conditions: { [backend]: conditions },
                    workflow,
                  });
                  setSweep({ id: r.sweep_id, node });
                } catch (e) {
                  setError((e as Error).message);
                }
              }}
              className="h-7 rounded-md bg-foreground/90 px-3 font-medium text-background hover:bg-foreground disabled:opacity-40"
            >
              Run {count} run{count === 1 ? "" : "s"}
            </button>
          </div>
          {count > 50 ? (
            <p className="text-[11.5px] text-port-params">
              At most 50 runs per data sweep.
            </p>
          ) : null}
          {error ? (
            <p className="text-[11.5px] text-port-params">{error}</p>
          ) : null}
          {table ? (
            <div className="custom-scroll overflow-x-auto">
              <table className="min-w-full font-mono text-[11.5px]">
                <thead>
                  <tr className="text-left text-faint">
                    <th className="pr-3 font-normal">version</th>
                    <th className="pr-3 font-normal">seed</th>
                    <th className="pr-3 font-normal">status</th>
                    {columns.map((c) => (
                      <th key={c} className="pr-3 text-right font-normal">
                        {c}
                      </th>
                    ))}
                    <th className="font-normal" />
                  </tr>
                </thead>
                <tbody>
                  {table.points.map((p) => (
                    <tr key={p.run_id} className="text-muted-foreground">
                      <td className="pr-3 text-foreground">v{p.version}</td>
                      <td className="pr-3">{p.seed}</td>
                      <td
                        className={cn(
                          "pr-3",
                          p.status === "failed" && "text-[hsl(var(--danger))]",
                        )}
                        title={p.error ?? undefined}
                      >
                        {p.status}
                      </td>
                      {columns.map((c) => (
                        <td key={c} className="pr-3 text-right text-foreground">
                          {p.results[c] !== undefined ? fmt(p.results[c]) : "–"}
                        </td>
                      ))}
                      <td>
                        {onOpenRun ? (
                          <button
                            type="button"
                            onClick={() => onOpenRun(p.run_id)}
                            className="text-faint underline-offset-2 hover:text-foreground hover:underline"
                          >
                            artifacts
                          </button>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!table.done ? (
                <p className="pt-1 text-[11px] text-faint">Running…</p>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
