import { useNotice } from "@/components/ui/notices";
import {
  type ColumnStats,
  type DatasetVersion,
  type RowFilter,
  type RowFilterOp,
  api,
} from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  ArrowDown,
  ArrowUp,
  BarChart3,
  ClipboardCopy,
  Filter,
  Maximize2,
  Minimize2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

const PAGE = 200;
const ROW_H = 26;

export const FILTER_OPS: { op: RowFilterOp; label: string; value: boolean }[] =
  [
    { op: "eq", label: "=", value: true },
    { op: "ne", label: "≠", value: true },
    { op: "lt", label: "<", value: true },
    { op: "le", label: "≤", value: true },
    { op: "gt", label: ">", value: true },
    { op: "ge", label: "≥", value: true },
    { op: "contains", label: "contains", value: true },
    { op: "missing", label: "is missing", value: false },
    { op: "present", label: "is present", value: false },
  ];

type Sort = { column: string; order: "asc" | "desc" } | null;

/**
 * A dataset version's rows, all of them: virtualized, sorted and filtered on
 * the server over every row, paged as you scroll. Column statistics and the
 * histogram come from the version's stored metadata (computed over every row
 * at upload); a scatter plot uses the rows loaded so far and says how many.
 */
export function DataViewer({
  datasetId,
  version,
  title,
  fullscreen,
  onFullscreen,
}: {
  datasetId: string;
  version: number | "latest";
  title?: string;
  fullscreen?: boolean;
  onFullscreen?: (on: boolean) => void;
}) {
  const notice = useNotice();
  const [meta, setMeta] = useState<DatasetVersion | null>(null);
  const [metaError, setMetaError] = useState<string | null>(null);
  const [sort, setSort] = useState<Sort>(null);
  const [filters, setFilters] = useState<RowFilter[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [unfiltered, setUnfiltered] = useState<number | null>(null);
  const [columns, setColumns] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const pages = useRef(new Map<number, Record<string, unknown>[]>());
  const loadingPages = useRef(new Set<number>());
  const [tick, setTick] = useState(0);
  const [statsFor, setStatsFor] = useState<string | null>(null);
  const [plot, setPlot] = useState<{ x: string; y?: string } | null>(null);
  const generation = useRef(0);

  useEffect(() => {
    let live = true;
    api
      .datasetVersion(datasetId, version)
      .then((v) => live && setMeta(v))
      .catch((e: Error) => live && setMetaError(e.message));
    return () => {
      live = false;
    };
  }, [datasetId, version]);

  const loadPage = useCallback(
    (page: number) => {
      if (pages.current.has(page) || loadingPages.current.has(page)) return;
      loadingPages.current.add(page);
      const gen = generation.current;
      api
        .datasetRows(datasetId, version, page * PAGE, PAGE, {
          sort: sort?.column,
          order: sort?.order,
          filters,
        })
        .then((r) => {
          if (gen !== generation.current) return;
          pages.current.set(page, r.rows);
          setTotal(r.total);
          setUnfiltered(r.unfiltered ?? r.total);
          setColumns(r.columns);
          setError(null);
          setTick((t) => t + 1);
        })
        .catch((e: Error) => {
          if (gen === generation.current) setError(e.message);
        })
        .finally(() => loadingPages.current.delete(page));
    },
    [datasetId, version, sort, filters],
  );

  // A new sort or filter starts over from the first page.
  useEffect(() => {
    generation.current += 1;
    pages.current.clear();
    loadingPages.current.clear();
    setTotal(null);
    loadPage(0);
  }, [loadPage]);

  const scroller = useRef<HTMLDivElement>(null);
  const virtual = useVirtualizer({
    count: total ?? 0,
    getScrollElement: () => scroller.current,
    estimateSize: () => ROW_H,
    overscan: 12,
  });
  const items = virtual.getVirtualItems();
  useEffect(() => {
    for (const it of items) loadPage(Math.floor(it.index / PAGE));
  }, [items, loadPage]);

  const rowAt = (i: number) =>
    pages.current.get(Math.floor(i / PAGE))?.[i % PAGE];
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read as pages arrive (tick)
  const loadedRows = useMemo(() => {
    const out: Record<string, unknown>[] = [];
    const keys = [...pages.current.keys()].sort((a, b) => a - b);
    for (const k of keys) out.push(...(pages.current.get(k) ?? []));
    return out;
  }, [tick, total]);

  const stats = (name: string) =>
    meta?.metadata.columns.find((c) => c.name === name);

  const toggleSort = (column: string) =>
    setSort((s) =>
      s?.column !== column
        ? { column, order: "asc" }
        : s.order === "asc"
          ? { column, order: "desc" }
          : null,
    );

  const copyTsv = async () => {
    const rows = loadedRows.slice(0, 5000);
    const text = [
      columns.join("\t"),
      ...rows.map((r) => columns.map((c) => cellText(r[c])).join("\t")),
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      notice({
        message: `Copied ${rows.length.toLocaleString()} row${rows.length === 1 ? "" : "s"} (as loaded, in this order) as TSV.`,
      });
    } catch (e) {
      notice({
        tone: "error",
        message: `Could not copy: ${(e as Error).message}`,
      });
    }
  };

  if (metaError)
    return (
      <p role="alert" className="p-3 text-body-sm text-muted-foreground">
        Could not open this dataset: {metaError}
      </p>
    );

  const numeric = (meta?.metadata.columns ?? []).filter(
    (c) => c.kind === "number",
  );

  return (
    <section
      className="flex h-full min-h-0 flex-col gap-2"
      data-viewer="data"
      aria-label={title ? `Data: ${title}` : "Data"}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-caption text-muted-foreground" aria-live="polite">
          {total == null
            ? "Loading rows…"
            : filters.length
              ? `${total.toLocaleString()} of ${(unfiltered ?? total).toLocaleString()} rows`
              : `${total.toLocaleString()} rows`}
        </span>
        <span className="ml-auto" />
        <AddFilter
          columns={columns}
          onAdd={(f) => setFilters((fs) => [...fs, f])}
        />
        <button
          type="button"
          data-control="data.plot"
          disabled={!numeric.length}
          onClick={() =>
            setPlot((p) => (p ? null : { x: numeric[0]?.name ?? "" }))
          }
          aria-pressed={!!plot}
          className={TOOL}
          title="Quick plot of a real column"
        >
          <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />
          Plot
        </button>
        <button
          type="button"
          data-control="data.copy"
          disabled={!loadedRows.length}
          onClick={() => void copyTsv()}
          className={TOOL}
          title="Copy the loaded rows as tab-separated text"
        >
          <ClipboardCopy className="h-3.5 w-3.5" aria-hidden="true" />
          Copy
        </button>
        {onFullscreen ? (
          <button
            type="button"
            data-control="data.fullscreen"
            onClick={() => onFullscreen(!fullscreen)}
            className={TOOL}
            aria-label={fullscreen ? "Exit full screen" : "Full screen"}
          >
            {fullscreen ? (
              <Minimize2 className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
            )}
          </button>
        ) : null}
      </div>

      {filters.length ? (
        <ul className="flex flex-wrap gap-1" aria-label="Filters">
          {filters.map((f, i) => (
            <li
              key={`${f.column}-${f.op}-${String(f.value)}-${i}`}
              className="flex items-center gap-1 rounded bg-panel px-1.5 py-0.5 text-caption text-foreground"
            >
              <span className="font-mono">{f.column}</span>
              {FILTER_OPS.find((o) => o.op === f.op)?.label}
              {f.value !== undefined ? (
                <span className="font-mono">{String(f.value)}</span>
              ) : null}
              <button
                type="button"
                data-control="data.filter.remove"
                aria-label={`Remove filter on ${f.column}`}
                onClick={() => setFilters((fs) => fs.filter((_, j) => j !== i))}
                className="rounded text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="h-3 w-3" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      {error ? (
        <p role="alert" className="text-caption text-foreground">
          <span className="font-medium text-status-error">Error:</span> {error}
        </p>
      ) : null}

      {plot && meta ? (
        <QuickPlot
          meta={meta}
          rows={loadedRows}
          plot={plot}
          onChange={setPlot}
        />
      ) : null}

      <div
        ref={scroller}
        // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrolling region must take keyboard focus to scroll
        tabIndex={0}
        className="custom-scroll relative min-h-0 flex-1 overflow-auto rounded-md ring-1 ring-divider focus-visible:outline-none focus-visible:ring-ring"
      >
        <table
          className="block min-w-max border-collapse"
          aria-rowcount={total ?? undefined}
        >
          <thead className="sticky top-0 z-10 block bg-panel">
            <tr className="flex min-w-max" style={{ height: ROW_H }}>
              <th
                scope="col"
                className="w-14 shrink-0 px-2 text-right font-mono text-[11px] font-normal leading-[26px] text-faint"
              >
                #
              </th>
              {columns.map((c) => {
                const active = sort?.column === c;
                return (
                  <th
                    key={c}
                    scope="col"
                    aria-sort={
                      active
                        ? sort?.order === "asc"
                          ? "ascending"
                          : "descending"
                        : "none"
                    }
                    className="flex w-36 shrink-0 items-center"
                  >
                    <button
                      type="button"
                      data-control="data.sort"
                      onClick={() => toggleSort(c)}
                      className="flex min-w-0 flex-1 items-center gap-1 px-2 text-left text-[11.5px] font-medium text-foreground hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                      style={{ height: ROW_H }}
                      title={`Sort by ${c}`}
                    >
                      <span className="truncate">{c}</span>
                      {active ? (
                        sort?.order === "asc" ? (
                          <ArrowUp
                            className="h-3 w-3 shrink-0"
                            aria-hidden="true"
                          />
                        ) : (
                          <ArrowDown
                            className="h-3 w-3 shrink-0"
                            aria-hidden="true"
                          />
                        )
                      ) : null}
                    </button>
                    <button
                      type="button"
                      data-control="data.stats"
                      onClick={() => setStatsFor((s) => (s === c ? null : c))}
                      aria-pressed={statsFor === c}
                      aria-label={`Statistics of ${c}`}
                      className="px-1 text-[10.5px] text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                      style={{ height: ROW_H }}
                    >
                      Σ
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody
            className="block"
            style={{ height: virtual.getTotalSize(), position: "relative" }}
          >
            {items.map((it) => {
              const row = rowAt(it.index);
              return (
                <tr
                  key={it.key}
                  aria-rowindex={it.index + 1}
                  className={cn(
                    "absolute left-0 flex min-w-max",
                    it.index % 2 ? "bg-ink/[0.02]" : "",
                  )}
                  style={{ top: it.start, height: ROW_H }}
                >
                  <td className="w-14 shrink-0 px-2 text-right font-mono text-[11px] leading-[26px] text-faint">
                    {it.index + 1}
                  </td>
                  {columns.map((c) => (
                    <td
                      key={c}
                      className="w-36 shrink-0 truncate px-2 font-mono text-[11.5px] leading-[26px] text-foreground"
                      title={row ? cellText(row[c]) : undefined}
                    >
                      {row ? (
                        cellText(row[c])
                      ) : (
                        <span className="inline-block h-2.5 w-16 rounded bg-panel-raised align-middle" />
                      )}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
        {total === 0 ? (
          <p className="p-3 text-caption text-muted-foreground">
            No rows match these filters.
          </p>
        ) : null}
      </div>

      {statsFor && stats(statsFor) ? (
        <ColumnStatsCard
          stats={stats(statsFor) as ColumnStats}
          rows={meta?.metadata.rows ?? 0}
          onClose={() => setStatsFor(null)}
        />
      ) : null}
    </section>
  );
}

const TOOL =
  "flex h-7 items-center gap-1 rounded-md px-2 text-[12px] text-muted-foreground hover:bg-panel hover:text-foreground disabled:opacity-40 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

export function cellText(v: unknown): string {
  if (v == null) return "";
  if (typeof v === "number")
    return Number.isInteger(v) ? String(v) : String(Number(v.toPrecision(6)));
  if (typeof v === "object") {
    const o = v as { array?: unknown[]; length?: number };
    if (Array.isArray(o.array))
      return `[${o.array.join(", ")}${(o.length ?? 0) > o.array.length ? ", …" : ""}]`;
    return JSON.stringify(v);
  }
  return String(v);
}

function AddFilter({
  columns,
  onAdd,
}: {
  columns: string[];
  onAdd: (f: RowFilter) => void;
}) {
  const [open, setOpen] = useState(false);
  const [column, setColumn] = useState("");
  const [op, setOp] = useState<RowFilterOp>("eq");
  const [value, setValue] = useState("");
  const needsValue = FILTER_OPS.find((o) => o.op === op)?.value ?? true;
  if (!open)
    return (
      <button
        type="button"
        data-control="data.filter"
        disabled={!columns.length}
        onClick={() => {
          setColumn(columns[0] ?? "");
          setOpen(true);
        }}
        className={TOOL}
      >
        <Filter className="h-3.5 w-3.5" aria-hidden="true" />
        Filter
      </button>
    );
  return (
    <form
      className="flex items-center gap-1"
      onSubmit={(e) => {
        e.preventDefault();
        if (!column || (needsValue && value === "")) return;
        onAdd({ column, op, ...(needsValue ? { value } : {}) });
        setValue("");
        setOpen(false);
      }}
    >
      <select
        aria-label="Column"
        value={column}
        onChange={(e) => setColumn(e.target.value)}
        className="h-7 rounded bg-panel px-1 text-caption text-foreground"
      >
        {columns.map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
      <select
        aria-label="Condition"
        value={op}
        onChange={(e) => setOp(e.target.value as RowFilterOp)}
        className="h-7 rounded bg-panel px-1 text-caption text-foreground"
      >
        {FILTER_OPS.map((o) => (
          <option key={o.op} value={o.op}>
            {o.label}
          </option>
        ))}
      </select>
      {needsValue ? (
        <input
          aria-label="Value"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          className="h-7 w-24 rounded bg-panel px-1.5 text-caption text-foreground"
        />
      ) : null}
      <button
        type="submit"
        data-control="data.filter.add"
        className="h-7 rounded bg-foreground px-2 text-caption font-medium text-background"
      >
        Add
      </button>
      <button
        type="button"
        onClick={() => setOpen(false)}
        aria-label="Cancel"
        className="h-7 rounded px-1 text-faint hover:text-foreground"
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </form>
  );
}

/** One column's statistics, from the version's metadata (every row). */
function ColumnStatsCard({
  stats,
  rows,
  onClose,
}: {
  stats: ColumnStats;
  rows: number;
  onClose: () => void;
}) {
  const fmt = (v: unknown) =>
    typeof v === "number" ? String(Number(v.toPrecision(5))) : String(v ?? "—");
  const facts: [string, string][] = [
    ["type", stats.type],
    [
      "missing",
      `${stats.missing.toLocaleString()} (${rows ? ((stats.missing / rows) * 100).toFixed(1) : "0"}%)`,
    ],
    ...(stats.distinct != null
      ? ([["distinct", stats.distinct.toLocaleString()]] as [string, string][])
      : []),
    ...(stats.kind === "number"
      ? ([
          ["min", fmt(stats.min)],
          ["mean", fmt(stats.mean)],
          ["median", fmt(stats.median)],
          ["max", fmt(stats.max)],
          ["std", fmt(stats.std)],
        ] as [string, string][])
      : []),
  ];
  return (
    <section
      aria-label={`Statistics of ${stats.name}`}
      className="rounded-md bg-panel p-2 ring-1 ring-divider"
    >
      <div className="mb-1 flex items-center justify-between">
        <h4 className="font-mono text-caption font-medium text-foreground">
          {stats.name}
        </h4>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close statistics"
          className="rounded text-faint hover:text-foreground"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 text-caption">
        {facts.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-faint">{k}</dt>
            <dd className="font-mono text-foreground">{v}</dd>
          </div>
        ))}
      </dl>
      {stats.histogram ? (
        <Histogram hist={stats.histogram} label={stats.name} />
      ) : stats.top?.length ? (
        <ul className="mt-1 flex flex-col gap-0.5 text-caption">
          {stats.top.slice(0, 6).map((t) => (
            <li key={String(t.value)} className="flex justify-between gap-2">
              <span className="truncate font-mono">{String(t.value)}</span>
              <span className="text-faint">{t.count.toLocaleString()}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

/** A histogram of one column over every row (the metadata's bins). */
export function Histogram({
  hist,
  label,
  height = 64,
}: {
  hist: { edges: number[]; counts: number[] };
  label: string;
  height?: number;
}) {
  const max = Math.max(1, ...hist.counts);
  const w = 240;
  const bw = w / Math.max(1, hist.counts.length);
  const total = hist.counts.reduce((a, b) => a + b, 0);
  return (
    <figure className="mt-2">
      <svg
        width="100%"
        viewBox={`0 0 ${w} ${height}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={`Histogram of ${label}: ${total.toLocaleString()} values in ${hist.counts.length} bins from ${hist.edges[0]} to ${hist.edges.at(-1)}`}
      >
        {hist.counts.map((c, i) => (
          <rect
            // biome-ignore lint/suspicious/noArrayIndexKey: bins are positional
            key={i}
            x={i * bw + 1}
            y={height - (c / max) * (height - 2)}
            width={Math.max(1, bw - 2)}
            height={(c / max) * (height - 2)}
            rx={1}
            className="fill-[hsl(var(--port-qubits))]"
          >
            <title>{`${Number(hist.edges[i].toPrecision(4))} – ${Number(hist.edges[i + 1].toPrecision(4))}: ${c}`}</title>
          </rect>
        ))}
      </svg>
      <figcaption className="flex justify-between font-mono text-[10.5px] text-faint">
        <span>{Number(hist.edges[0].toPrecision(4))}</span>
        <span>{Number((hist.edges.at(-1) ?? 0).toPrecision(4))}</span>
      </figcaption>
    </figure>
  );
}

function QuickPlot({
  meta,
  rows,
  plot,
  onChange,
}: {
  meta: DatasetVersion;
  rows: Record<string, unknown>[];
  plot: { x: string; y?: string };
  onChange: (p: { x: string; y?: string }) => void;
}) {
  const numeric = meta.metadata.columns.filter((c) => c.kind === "number");
  const xs = numeric.find((c) => c.name === plot.x);
  const pts = plot.y
    ? rows
        .map((r) => [Number(r[plot.x]), Number(r[plot.y as string])] as const)
        .filter(([a, b]) => Number.isFinite(a) && Number.isFinite(b))
    : [];
  return (
    <section
      aria-label="Quick plot"
      className="rounded-md bg-panel p-2 ring-1 ring-divider"
    >
      <div className="flex flex-wrap items-center gap-1.5 text-caption">
        <label className="flex items-center gap-1">
          x
          <select
            data-control="data.plot.x"
            value={plot.x}
            onChange={(e) => onChange({ ...plot, x: e.target.value })}
            className="h-6 rounded bg-background px-1 text-foreground"
          >
            {numeric.map((c) => (
              <option key={c.name}>{c.name}</option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-1">
          y
          <select
            data-control="data.plot.y"
            value={plot.y ?? ""}
            onChange={(e) =>
              onChange({ ...plot, y: e.target.value || undefined })
            }
            className="h-6 rounded bg-background px-1 text-foreground"
          >
            <option value="">(histogram)</option>
            {numeric.map((c) => (
              <option key={c.name}>{c.name}</option>
            ))}
          </select>
        </label>
        <span className="text-faint">
          {plot.y
            ? `${pts.length.toLocaleString()} loaded rows (scroll to load more)`
            : `all ${meta.metadata.rows.toLocaleString()} rows`}
        </span>
      </div>
      {!plot.y && xs?.histogram ? (
        <Histogram hist={xs.histogram} label={xs.name} height={90} />
      ) : plot.y ? (
        <Scatter pts={pts} x={plot.x} y={plot.y} />
      ) : (
        <p className="text-caption text-muted-foreground">
          No histogram stored for this column.
        </p>
      )}
    </section>
  );
}

function Scatter({
  pts,
  x,
  y,
}: {
  pts: readonly (readonly [number, number])[];
  x: string;
  y: string;
}) {
  const w = 260;
  const h = 140;
  if (!pts.length)
    return <p className="text-caption text-muted-foreground">No points yet.</p>;
  const xmin = Math.min(...pts.map((p) => p[0]));
  const xmax = Math.max(...pts.map((p) => p[0]));
  const ymin = Math.min(...pts.map((p) => p[1]));
  const ymax = Math.max(...pts.map((p) => p[1]));
  const sx = (v: number) => 6 + ((v - xmin) / (xmax - xmin || 1)) * (w - 12);
  const sy = (v: number) =>
    h - 6 - ((v - ymin) / (ymax - ymin || 1)) * (h - 12);
  return (
    <svg
      width="100%"
      viewBox={`0 0 ${w} ${h}`}
      role="img"
      aria-label={`${y} against ${x}, ${pts.length} points`}
      className="mt-1"
    >
      {pts.slice(0, 5000).map(([a, b], i) => (
        <circle
          // biome-ignore lint/suspicious/noArrayIndexKey: points are positional
          key={i}
          cx={sx(a)}
          cy={sy(b)}
          r={2}
          className="fill-[hsl(var(--port-qubits)/0.7)]"
        />
      ))}
    </svg>
  );
}
