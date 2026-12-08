import { OPEN_DATASET } from "@/components/datasets/dataset-params";
import { type DatasetRows, type DatasetVersion, api } from "@/lib/api/client";
import { useEffect, useState } from "react";

/** A Table value as it crosses a boundary: the descriptor (rows stay in storage). */
export type TableDescriptor = {
  $table: 1;
  source: {
    dataset_id?: string;
    version?: number;
    sha256?: string;
    table_sha256?: string;
  };
  features: string[];
  base_features?: string[];
  label: string | null;
  classes: unknown[] | null;
  split: {
    train: number;
    val: number;
    test: number;
    stratify?: boolean;
    seed?: number;
  };
  counts?: Record<string, number>;
  steps?: { op: string; note?: string; features_out?: string[] }[];
};

export const isTable = (v: unknown): v is TableDescriptor =>
  !!v && typeof v === "object" && (v as { $table?: unknown }).$table === 1;

type FeatureStat = {
  name: string;
  mean: number | null;
  std: number | null;
  min: number | null;
  max: number | null;
};
type SideStats = {
  rows: number;
  features: number;
  numeric?: { columns: FeatureStat[]; listed: number; features: number };
  note?: string;
};
export type StepStats = {
  step: string;
  before: SideStats;
  after: SideStats;
  note?: string;
};

export const isStepStats = (v: unknown): v is StepStats =>
  !!v && typeof v === "object" && "before" in v && "after" in v && "step" in v;

const fmt = (v: number | null | undefined) =>
  v === null || v === undefined
    ? "–"
    : Math.abs(v) >= 1e4 || (v !== 0 && Math.abs(v) < 1e-3)
      ? v.toExponential(2)
      : v.toFixed(3);

const STEP_LABEL: Record<string, string> = {
  standardize: "Standardize",
  minmax_angle: "Scale to angles",
  pca: "PCA",
  select_features: "Select features",
  one_hot: "One-hot encode",
  impute: "Impute missing values",
  balance: "Balance classes",
};

/**
 * A Dataset or preprocessing cell's Table: where the rows come from, how
 * many land in each split, its features and the steps applied, plus the
 * source version's real statistics and first rows.
 */
export function TableView({ table }: { table: TableDescriptor }) {
  const { dataset_id: ds, version } = table.source;
  const counts = table.counts ?? {};
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[12px] text-muted-foreground">
        <span>
          From{" "}
          {ds ? (
            <button
              type="button"
              className="font-mono text-foreground underline-offset-2 hover:underline"
              onClick={() =>
                window.dispatchEvent(
                  new CustomEvent(OPEN_DATASET, {
                    detail: { id: ds, name: ds },
                  }),
                )
              }
            >
              {ds}@{version}
            </button>
          ) : (
            "an inline table"
          )}
        </span>
        <span className="font-mono text-[11px] text-faint">
          split {table.split.train}/{table.split.val}/{table.split.test}
          {table.split.stratify ? " stratified" : ""} · seed{" "}
          {table.split.seed ?? 0}
        </span>
      </div>
      <div className="grid grid-cols-3 gap-2">
        {(["train", "val", "test"] as const).map((k) => (
          <div key={k} className="rounded-lg bg-background/60 px-3 py-2">
            <div className="text-[11px] text-faint">
              {k === "val" ? "validation" : k}
            </div>
            <div className="pt-0.5 font-mono text-[15px] text-foreground">
              {(counts[k] ?? 0).toLocaleString()} rows
            </div>
          </div>
        ))}
      </div>
      <div className="flex flex-col gap-1 text-[12px]">
        <span className="text-faint">
          {table.features.length} feature
          {table.features.length === 1 ? "" : "s"}
          {table.label ? (
            <>
              {" "}
              · label{" "}
              <span className="font-mono text-foreground">{table.label}</span>
              {table.classes
                ? ` (${table.classes.length} classes: ${table.classes.slice(0, 6).map(String).join(", ")}${table.classes.length > 6 ? ", …" : ""})`
                : ""}
            </>
          ) : (
            " · no label"
          )}
        </span>
        <span className="flex flex-wrap gap-1">
          {table.features.slice(0, 24).map((f) => (
            <span
              key={f}
              className="rounded bg-ink/[0.05] px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground"
            >
              {f}
            </span>
          ))}
          {table.features.length > 24 ? (
            <span className="text-[11px] text-faint">
              … {table.features.length - 24} more
            </span>
          ) : null}
        </span>
      </div>
      {table.steps?.length ? (
        <ol className="flex flex-col gap-0.5 text-[12px] text-muted-foreground">
          {table.steps.map((s, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: steps are ordered and may repeat
            <li key={i}>
              <span className="font-mono text-faint">{i + 1}.</span>{" "}
              {STEP_LABEL[s.op] ?? s.op}
              {s.note ? <span className="text-faint"> · {s.note}</span> : null}
            </li>
          ))}
        </ol>
      ) : null}
      {ds && version ? <SourcePreview ds={ds} version={version} /> : null}
    </div>
  );
}

/** The source version's statistics and first rows (before splitting and steps). */
function SourcePreview({ ds, version }: { ds: string; version: number }) {
  const [meta, setMeta] = useState<DatasetVersion | null>(null);
  const [rows, setRows] = useState<DatasetRows | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    Promise.all([
      api.datasetVersion(ds, version),
      api.datasetRows(ds, version, 0, 8),
    ])
      .then(([m, r]) => {
        if (!live) return;
        setMeta(m);
        setRows(r);
      })
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [ds, version]);
  if (error)
    return (
      <p className="text-[11.5px] text-faint">
        Source preview unavailable: {error}
      </p>
    );
  if (!meta || !rows)
    return (
      <p className="text-[11.5px] text-faint">
        Loading the source's statistics…
      </p>
    );
  return (
    <details className="rounded-lg bg-background/40 px-3 py-2">
      <summary className="cursor-pointer text-[12px] text-muted-foreground">
        Source version: {meta.metadata.rows.toLocaleString()} rows ×{" "}
        {meta.metadata.columns.length} columns, {meta.metadata.missing} missing
        values
      </summary>
      <div className="custom-scroll mt-2 overflow-x-auto">
        <table className="min-w-full font-mono text-[11px]">
          <thead>
            <tr className="text-left text-faint">
              <th className="pr-3 font-normal">column</th>
              <th className="pr-3 font-normal">type</th>
              <th className="pr-3 text-right font-normal">missing</th>
              <th className="pr-3 text-right font-normal">mean</th>
              <th className="pr-3 text-right font-normal">min</th>
              <th className="text-right font-normal">max</th>
            </tr>
          </thead>
          <tbody>
            {meta.metadata.columns.map((c) => (
              <tr key={c.name} className="text-muted-foreground">
                <td className="pr-3 text-foreground">{c.name}</td>
                <td className="pr-3">{c.type}</td>
                <td className="pr-3 text-right">{c.missing}</td>
                <td className="pr-3 text-right">
                  {typeof c.mean === "number" ? fmt(c.mean) : "–"}
                </td>
                <td className="pr-3 text-right">
                  {typeof c.min === "number" ? fmt(c.min) : (c.min ?? "–")}
                </td>
                <td className="text-right">
                  {typeof c.max === "number" ? fmt(c.max) : (c.max ?? "–")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <table className="mt-3 min-w-full font-mono text-[11px]">
          <thead>
            <tr className="text-left text-faint">
              {rows.columns.map((c) => (
                <th key={c} className="pr-3 font-normal">
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.rows.map((r, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: a preview row's key is its position
              <tr key={i} className="text-foreground">
                {rows.columns.map((c) => (
                  <td key={c} className="max-w-[12rem] truncate pr-3">
                    {cellText(r[c])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

const cellText = (v: unknown) =>
  v === null || v === undefined
    ? "null"
    : typeof v === "object" && v && "array" in v
      ? `[${(v as { array: unknown[]; length: number }).length} values]`
      : typeof v === "number"
        ? fmt(v)
        : String(v);

/** A preprocessing step's effect on the training split, feature by feature. */
export function StepStatsView({ stats }: { stats: StepStats }) {
  const before = stats.before.numeric?.columns ?? [];
  const after = stats.after.numeric?.columns ?? [];
  return (
    <div className="flex flex-col gap-2">
      <p className="text-[12px] text-muted-foreground">
        Training split: {stats.before.features} feature
        {stats.before.features === 1 ? "" : "s"} → {stats.after.features},{" "}
        {stats.before.rows.toLocaleString()} →{" "}
        {stats.after.rows.toLocaleString()} rows
        {stats.note ? (
          <span className="text-faint"> · {stats.note}</span>
        ) : null}
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        <StatsTable
          title="Before"
          columns={before}
          total={stats.before.numeric?.features}
        />
        <StatsTable
          title="After"
          columns={after}
          total={stats.after.numeric?.features}
        />
      </div>
    </div>
  );
}

function StatsTable({
  title,
  columns,
  total,
}: { title: string; columns: FeatureStat[]; total?: number }) {
  return (
    <div className="custom-scroll overflow-x-auto rounded-lg bg-background/50 p-2">
      <div className="pb-1 text-[11px] font-medium text-faint">{title}</div>
      {columns.length ? (
        <table className="min-w-full font-mono text-[11px]">
          <thead>
            <tr className="text-left text-faint">
              <th className="pr-2 font-normal">feature</th>
              <th className="pr-2 text-right font-normal">mean</th>
              <th className="pr-2 text-right font-normal">sd</th>
              <th className="pr-2 text-right font-normal">min</th>
              <th className="text-right font-normal">max</th>
            </tr>
          </thead>
          <tbody>
            {columns.slice(0, 16).map((c) => (
              <tr key={c.name} className="text-muted-foreground">
                <td className="max-w-[8rem] truncate pr-2 text-foreground">
                  {c.name}
                </td>
                <td className="pr-2 text-right">{fmt(c.mean)}</td>
                <td className="pr-2 text-right">{fmt(c.std)}</td>
                <td className="pr-2 text-right">{fmt(c.min)}</td>
                <td className="text-right">{fmt(c.max)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="text-[11px] text-faint">no numeric features</p>
      )}
      {total && total > Math.min(16, columns.length) ? (
        <p className="pt-1 text-[10.5px] text-faint">showing 16 of {total}</p>
      ) : null}
    </div>
  );
}
