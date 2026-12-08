import {
  type ColumnStats,
  type DatasetSummary,
  type DatasetVersion,
  type DatasetVersionSummary,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { DATASETS_CHANGED } from "@/lib/datasets/upload-queue";
import { ExternalLink, Store } from "lucide-react";
import { useEffect, useState } from "react";

/** Ask the shell to open a dataset's page (the inspector sits inside the canvas). */
export const OPEN_DATASET = "qstudio:open-dataset";
/** Open the Marketplace with this node's context: {qubits, task}. */
export const OPEN_MARKETPLACE = "qstudio:open-marketplace";

type Split = {
  train: number;
  val: number;
  test: number;
  stratify: boolean;
  seed: number;
};
const DEFAULT_SPLIT: Split = {
  train: 0.7,
  val: 0.15,
  test: 0.15,
  stratify: true,
  seed: 0,
};

/** How many matrix columns a column becomes as a feature (null: text, needs One-hot). */
export function featureWidth(c: ColumnStats): number | null {
  if (c.kind === "number" || c.kind === "boolean") return 1;
  if (c.kind === "array" && c.length && c.length.min === c.length.max)
    return c.length.min;
  return null;
}

const field =
  "w-full rounded-md bg-panel-raised px-2 py-1 text-[12px] text-foreground focus:outline-none focus-visible:ring-1 focus-visible:ring-ring";

/**
 * The Dataset node's settings: which dataset and version, label and feature
 * columns (with the feature count they make), the seeded split and subsample.
 * Columns come from the version's real schema.
 */
export function DatasetParams({
  params,
  onChange,
  downstreamQubits = null,
  downstreamTask = null,
}: {
  params: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
  /** The qubits this node's data reaches, for "Find in the marketplace". */
  downstreamQubits?: number | null;
  /** The task of the model it feeds, for the marketplace's recommendations. */
  downstreamTask?: string | null;
}) {
  const pinnedId =
    typeof params.dataset_id === "string" ? params.dataset_id : "";
  const sample = typeof params.sample === "string" ? params.sample : null;
  // A template's node may name a sample instead of a dataset: its workspace copy gives the columns.
  const [sampleId, setSampleId] = useState<string | null>(null);
  const dsId = pinnedId || sampleId || "";
  const version = (params.version ?? null) as number | "latest" | null;
  const label = (params.label ?? null) as string | null;
  const features = (
    Array.isArray(params.features) ? params.features : []
  ) as string[];
  const split = {
    ...DEFAULT_SPLIT,
    ...((params.split as Partial<Split>) ?? {}),
  };

  const [list, setList] = useState<DatasetSummary[] | null>(null);
  const [samples, setSamples] = useState<
    { key: string; name: string; label: string }[]
  >([]);
  useEffect(() => {
    api
      .datasetSamples()
      .then(setSamples)
      .catch(() => setSamples([]));
  }, []);
  useEffect(() => {
    if (pinnedId || !sample) {
      setSampleId(null);
      return;
    }
    api
      .importSample(sample)
      .then((d) => setSampleId(d.id))
      .catch((e: Error) => setError(e.message));
  }, [pinnedId, sample]);
  const [versions, setVersions] = useState<DatasetVersionSummary[]>([]);
  const [meta, setMeta] = useState<DatasetVersion | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const load = () =>
      api
        .datasets()
        .then(setList)
        .catch((e: Error) => setError(e.message));
    load();
    window.addEventListener(DATASETS_CHANGED, load);
    return () => window.removeEventListener(DATASETS_CHANGED, load);
  }, []);
  useEffect(() => {
    if (!dsId) return;
    api
      .datasetVersions(dsId)
      .then(setVersions)
      .catch(() => setVersions([]));
  }, [dsId]);
  useEffect(() => {
    if (!dsId || version === null) {
      setMeta(null);
      return;
    }
    let live = true;
    api
      .datasetVersion(dsId, version)
      .then((v) => {
        if (!live) return;
        setMeta(v);
        setError(null);
      })
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [dsId, version]);

  const update = (patch: Record<string, unknown>) =>
    onChange({ ...params, ...patch });
  const columns = meta?.metadata.columns ?? [];
  const chosen = features.length
    ? features
    : columns.map((c) => c.name).filter((n) => n !== label);
  const widths = chosen
    .map((n) => columns.find((c) => c.name === n))
    .filter(Boolean)
    .map((c) => featureWidth(c as ColumnStats));
  const total = widths.every((w) => w !== null)
    ? widths.reduce<number>((a, w) => a + (w ?? 0), 0)
    : null;
  const text = chosen.filter((n) => {
    const c = columns.find((x) => x.name === n);
    return c && featureWidth(c) === null;
  });
  const sum = split.train + split.val + split.test;

  return (
    <div className="flex flex-col gap-2.5">
      <button
        type="button"
        data-control="dataset-find-in-marketplace"
        onClick={() =>
          window.dispatchEvent(
            new CustomEvent(OPEN_MARKETPLACE, {
              detail: { qubits: downstreamQubits, task: downstreamTask },
            }),
          )
        }
        className="flex w-fit items-center gap-1 text-xxs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        <Store className="h-3 w-3" aria-hidden="true" />
        Find a dataset in the marketplace
        {downstreamQubits || downstreamTask
          ? ` (${[downstreamTask, downstreamQubits ? `fits ${downstreamQubits} qubits` : null].filter(Boolean).join(", ")})`
          : ""}
      </button>
      <label className="flex flex-col gap-1 text-xxs text-muted-foreground">
        dataset
        <select
          className={field}
          value={pinnedId || (sample ? `sample:${sample}` : "")}
          onChange={async (e) => {
            const v = e.target.value;
            if (v.startsWith("sample:")) {
              // A sample is imported into the workspace once, then pinned like any dataset.
              const key = v.slice("sample:".length);
              try {
                const d = await api.importSample(key);
                window.dispatchEvent(new CustomEvent(DATASETS_CHANGED));
                update({
                  dataset_id: d.id,
                  sample: null,
                  version: d.latest?.version ?? 1,
                  label: samples.find((x) => x.key === key)?.label ?? null,
                  features: [],
                });
              } catch (err) {
                setError((err as Error).message);
              }
              return;
            }
            const d = list?.find((x) => x.id === v);
            update({
              dataset_id: v,
              sample: null,
              version: d?.latest?.version ?? null,
              label: null,
              features: [],
            });
          }}
        >
          <option value="">
            {list === null
              ? "Loading…"
              : list.length
                ? "Pick a dataset"
                : "No datasets: upload one, or pick a sample"}
          </option>
          {sample && !pinnedId ? (
            <option value={`sample:${sample}`}>
              {samples.find((x) => x.key === sample)?.name ?? sample}
            </option>
          ) : null}
          {list?.length ? (
            <optgroup label="This workspace">
              {list.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </optgroup>
          ) : null}
          {samples.length ? (
            <optgroup label="Samples (real data, bundled with scikit-learn)">
              {samples.map((x) => (
                <option key={x.key} value={`sample:${x.key}`}>
                  {x.name}
                </option>
              ))}
            </optgroup>
          ) : null}
        </select>
      </label>

      {dsId ? (
        <>
          <div className="flex items-end gap-1.5">
            <label className="flex flex-1 flex-col gap-1 text-xxs text-muted-foreground">
              version
              <select
                className={field}
                value={version === null ? "" : String(version)}
                onChange={(e) =>
                  update({
                    version:
                      e.target.value === "latest"
                        ? "latest"
                        : e.target.value
                          ? Number(e.target.value)
                          : null,
                  })
                }
              >
                <option value="">Pick a version</option>
                {versions.map((v) => (
                  <option key={v.version} value={v.version}>
                    v{v.version} · {v.rows.toLocaleString()} rows
                  </option>
                ))}
                <option value="latest">latest (resolved at each build)</option>
              </select>
            </label>
            <button
              type="button"
              aria-label="Open the dataset's page"
              title="Open the dataset's page"
              onClick={() =>
                window.dispatchEvent(
                  new CustomEvent(OPEN_DATASET, {
                    detail: {
                      id: dsId,
                      name: list?.find((d) => d.id === dsId)?.name ?? dsId,
                    },
                  }),
                )
              }
              className="flex h-[26px] w-[26px] items-center justify-center rounded-md bg-panel-raised text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          {meta ? (
            <>
              <label className="flex flex-col gap-1 text-xxs text-muted-foreground">
                label column
                <select
                  className={field}
                  value={label ?? ""}
                  onChange={(e) => {
                    const next = e.target.value || null;
                    update({
                      label: next,
                      features: features.filter((f) => f !== next),
                      split: {
                        ...split,
                        stratify: next ? split.stratify : false,
                      },
                    });
                  }}
                >
                  <option value="">none (unlabelled)</option>
                  {columns.map((c) => (
                    <option key={c.name} value={c.name}>
                      {c.name}
                      {meta.metadata.label_candidates.includes(c.name)
                        ? ` · ${c.distinct} classes`
                        : ""}
                    </option>
                  ))}
                </select>
              </label>

              <fieldset className="flex flex-col gap-1">
                <legend className="pb-1 text-xxs text-muted-foreground">
                  features ·{" "}
                  <span
                    className={cn(
                      "font-mono",
                      total === null && "text-port-params",
                    )}
                  >
                    {total === null
                      ? `${text.length} text column${text.length === 1 ? "" : "s"} need One-hot`
                      : `${total} feature${total === 1 ? "" : "s"}`}
                  </span>
                </legend>
                <div className="custom-scroll flex max-h-32 flex-col gap-0.5 overflow-y-auto rounded-md bg-panel-raised/60 p-1">
                  {columns
                    .filter((c) => c.name !== label)
                    .map((c) => {
                      const on = chosen.includes(c.name);
                      const w = featureWidth(c);
                      return (
                        <label
                          key={c.name}
                          className="flex items-center gap-1.5 rounded px-1 py-0.5 text-[11.5px] text-foreground hover:bg-ink/[0.04]"
                        >
                          <input
                            type="checkbox"
                            checked={on}
                            onChange={() => {
                              const base = features.length ? features : chosen;
                              const next = on
                                ? base.filter((f) => f !== c.name)
                                : [...base, c.name];
                              update({
                                features:
                                  next.length ===
                                  columns.length - (label ? 1 : 0)
                                    ? []
                                    : next,
                              });
                            }}
                          />
                          <span className="min-w-0 flex-1 truncate font-mono">
                            {c.name}
                          </span>
                          <span className="font-mono text-[10px] text-faint">
                            {w === null
                              ? c.kind
                              : w === 1
                                ? c.kind
                                : `${w} values`}
                          </span>
                        </label>
                      );
                    })}
                </div>
              </fieldset>
            </>
          ) : null}

          <fieldset className="flex flex-col gap-1">
            <legend className="pb-1 text-xxs text-muted-foreground">
              split (train / val / test){" "}
              {Math.abs(sum - 1) > 1e-9 ? (
                <span className="text-[hsl(var(--danger))]">
                  adds up to {sum.toFixed(2)}, not 1
                </span>
              ) : null}
            </legend>
            <div className="grid grid-cols-3 gap-1">
              {(["train", "val", "test"] as const).map((k) => (
                <input
                  key={k}
                  aria-label={`${k} share`}
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  value={split[k]}
                  onChange={(e) =>
                    update({ split: { ...split, [k]: Number(e.target.value) } })
                  }
                  className={cn(field, "font-mono")}
                />
              ))}
            </div>
            <div className="flex items-center gap-2 pt-1 text-[11.5px] text-foreground">
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={split.stratify && !!label}
                  disabled={!label}
                  onChange={(e) =>
                    update({ split: { ...split, stratify: e.target.checked } })
                  }
                />
                stratified
              </label>
              <label className="ml-auto flex items-center gap-1 text-xxs text-muted-foreground">
                seed
                <input
                  type="number"
                  value={split.seed}
                  onChange={(e) =>
                    update({
                      split: {
                        ...split,
                        seed: Math.trunc(Number(e.target.value)),
                      },
                    })
                  }
                  className={cn(field, "w-16 font-mono")}
                />
              </label>
            </div>
          </fieldset>

          <div className="grid grid-cols-2 gap-1.5">
            <label className="flex flex-col gap-1 text-xxs text-muted-foreground">
              shuffle seed
              <input
                type="number"
                value={
                  params.shuffle_seed === null
                    ? ""
                    : Number(params.shuffle_seed ?? 0)
                }
                placeholder="file order"
                onChange={(e) =>
                  update({
                    shuffle_seed:
                      e.target.value === ""
                        ? null
                        : Math.trunc(Number(e.target.value)),
                  })
                }
                className={cn(field, "font-mono")}
              />
            </label>
            <label className="flex flex-col gap-1 text-xxs text-muted-foreground">
              subsample rows
              <input
                type="number"
                min={1}
                value={
                  (params.subsample as { rows?: number } | null)?.rows ?? ""
                }
                placeholder="all"
                onChange={(e) =>
                  update({
                    subsample: e.target.value
                      ? {
                          rows: Math.max(1, Math.trunc(Number(e.target.value))),
                          seed: 0,
                        }
                      : null,
                  })
                }
                className={cn(field, "font-mono")}
              />
            </label>
          </div>
        </>
      ) : null}
      {error ? <p className="text-xxs text-port-params">{error}</p> : null}
    </div>
  );
}
