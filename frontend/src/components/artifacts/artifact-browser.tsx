import { useNotice } from "@/components/ui/notices";
import { type StoredArtifact, type StorageUse, api } from "@/lib/api/client";
import { projectsApi } from "@/lib/api/projects";
import { cn } from "@/lib/cn";
import { formatBytes } from "@/lib/progress";
import { exactTime, timeLabel } from "@/lib/time-label";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  Archive,
  Download,
  GitCompare,
  LayoutGrid,
  List,
  Pin,
  Search,
  Star,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

/** Dragging an artifact onto the canvas creates a node that references it. */
export const ARTIFACT_DRAG_MIME = "application/qaulium-artifact";

export const KIND_LABEL: Record<string, string> = {
  counts: "Counts",
  probabilities: "Probabilities",
  expectation: "Expectation",
  params: "Parameters",
  model: "Model",
  values: "Values",
  table: "Table",
  sweep_table: "Sweep table",
  plot: "Plot",
  plot_data: "Plot data",
  code: "Code",
  ir: "IR",
  report: "Report",
  checkpoint: "Checkpoint",
  saved: "Saved",
  fields: "Fields",
  frames: "Frames",
};

export type GroupBy = "run" | "node" | "type" | "date";
type Section = "all" | "pinned" | "starred";

export type Filters = {
  q: string;
  kind: string;
  tag: string;
  section: Section;
  groupBy: GroupBy;
};

type SavedFilter = { name: string; filters: Filters };

const PAGE = 300;
const ROW_H = 44;
const CARD_H = 156;

const label = (a: StoredArtifact) => a.display_name || a.name;

/** The day an artifact was made, for "group by date". */
const day = (t: number) =>
  new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(
    new Date(t * 1000),
  );

function groupKey(a: StoredArtifact, by: GroupBy): string {
  if (by === "run") return a.run_id ? `run ${a.run_id.slice(0, 8)}` : "no run";
  if (by === "node") return a.node ?? "the run as a whole";
  if (by === "type") return KIND_LABEL[a.kind] ?? a.kind;
  return day(a.created);
}

/**
 * Every artifact, fast with thousands: virtualized grid or list, grouped by
 * run, node, type or date; search by name, tag, type or run; pinned and
 * starred sections; saved filters (kept in your settings); multi-select with
 * Shift/Ctrl (download as one zip, compare two); keyboard: ↑/↓ move, Enter
 * opens, Space selects. Thumbnails are drawn from the artifact's real
 * content. Drag one onto the canvas to use it in a workflow.
 */
export function ArtifactBrowser({
  workflowId,
  runId,
  node,
  selectedId,
  onOpen,
  onCompare,
  onClearScope,
  compact,
  version = 0,
}: {
  workflowId?: string;
  runId?: string;
  node?: string;
  selectedId?: string | null;
  onOpen: (a: StoredArtifact) => void;
  onCompare: (a: string, b: string) => void;
  onClearScope?: (what: "run" | "node") => void;
  /** The drawer: a narrower list by default. */
  compact?: boolean;
  /** Bumped by the parent to re-read (after a rename, delete…). */
  version?: number;
}) {
  const notice = useNotice();
  const [filters, setFilters] = useState<Filters>({
    q: "",
    kind: "",
    tag: "",
    section: "all",
    groupBy: "run",
  });
  const [layout, setLayout] = useState<"grid" | "list">(
    compact ? "list" : "grid",
  );
  const [items, setItems] = useState<StoredArtifact[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const anchor = useRef<number | null>(null);
  const [focus, setFocus] = useState(0);
  const [saved, setSaved] = useState<SavedFilter[]>([]);
  const [storage, setStorage] = useState<StorageUse | null>(null);
  const loading = useRef(false);

  const set = (patch: Partial<Filters>) =>
    setFilters((f) => ({ ...f, ...patch }));

  const query = useCallback(
    (offset: number, signal?: AbortSignal) =>
      api.artifacts(
        {
          workflow_id: workflowId,
          run_id: runId,
          node,
          kind: filters.kind || undefined,
          tag: filters.tag || undefined,
          q: filters.q || undefined,
          starred: filters.section === "starred" ? true : undefined,
          pinned: filters.section === "pinned" ? true : undefined,
          limit: PAGE,
          offset,
        },
        signal,
      ),
    [workflowId, runId, node, filters],
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: version re-reads
  useEffect(() => {
    const ctrl = new AbortController();
    const t = window.setTimeout(
      () => {
        query(0, ctrl.signal)
          .then((r) => {
            setItems(r.items);
            setTotal(r.total);
            setError(null);
          })
          .catch((e: Error) => {
            if (e.name !== "AbortError") setError(e.message);
          });
      },
      filters.q ? 200 : 0,
    );
    return () => {
      ctrl.abort();
      window.clearTimeout(t);
    };
  }, [query, version]);

  useEffect(() => {
    projectsApi
      .getSetting<SavedFilter[]>("artifact_filters")
      .then((v) => setSaved(Array.isArray(v) ? v : []))
      .catch(() => {});
    api
      .storage()
      .then(setStorage)
      .catch(() => {});
  }, []);

  const loadMore = useCallback(() => {
    if (!items || loading.current || items.length >= total) return;
    loading.current = true;
    query(items.length)
      .then((r) =>
        setItems((cur) => {
          const have = new Set((cur ?? []).map((a) => a.id));
          return [...(cur ?? []), ...r.items.filter((a) => !have.has(a.id))];
        }),
      )
      .catch((e: Error) => setError(e.message))
      .finally(() => {
        loading.current = false;
      });
  }, [items, total, query]);

  // Pinned and starred first within each group; groups in first-seen (newest) order.
  const flat = useMemo(() => {
    const groups = new Map<string, StoredArtifact[]>();
    for (const a of items ?? []) {
      const k = groupKey(a, filters.groupBy);
      groups.set(k, [...(groups.get(k) ?? []), a]);
    }
    const out: StoredArtifact[] = [];
    const heads: { label: string; at: number; count: number }[] = [];
    for (const [k, list] of groups) {
      list.sort(
        (a, b) =>
          Number(!!b.pinned) - Number(!!a.pinned) ||
          Number(!!b.starred) - Number(!!a.starred) ||
          b.created - a.created,
      );
      heads.push({ label: k, at: out.length, count: list.length });
      out.push(...list);
    }
    return { items: out, heads };
  }, [items, filters.groupBy]);

  const scroller = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const cols = layout === "grid" ? Math.max(1, Math.floor(width / 176)) : 1;

  // Rows: a header per group, then its items (one per row in a list, `cols` per row in a grid).
  const rows = useMemo(() => {
    const out: (
      | { kind: "head"; label: string; count: number }
      | { kind: "items"; from: number; to: number }
    )[] = [];
    flat.heads.forEach((h, gi) => {
      out.push({ kind: "head", label: h.label, count: h.count });
      const end = flat.heads[gi + 1]?.at ?? flat.items.length;
      for (let i = h.at; i < end; i += cols)
        out.push({ kind: "items", from: i, to: Math.min(end, i + cols) });
    });
    return out;
  }, [flat, cols]);

  const virtual = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller.current,
    estimateSize: (i) =>
      rows[i]?.kind === "head" ? 28 : layout === "grid" ? CARD_H : ROW_H,
    overscan: 8,
  });
  const vItems = virtual.getVirtualItems();
  useEffect(() => {
    const last = vItems.at(-1);
    if (last && last.index >= rows.length - 4) loadMore();
  }, [vItems, rows.length, loadMore]);
  // A new layout (grid/list, columns) changes every row's height.
  // biome-ignore lint/correctness/useExhaustiveDependencies: layout and cols are the triggers
  useEffect(() => virtual.measure(), [layout, cols, virtual]);

  const select = (
    i: number,
    e: { shiftKey: boolean; metaKey: boolean; ctrlKey: boolean },
  ) => {
    const a = flat.items[i];
    if (!a) return;
    setFocus(i);
    if (e.shiftKey && anchor.current !== null) {
      const [lo, hi] = [
        Math.min(anchor.current, i),
        Math.max(anchor.current, i),
      ];
      setPicked(new Set(flat.items.slice(lo, hi + 1).map((x) => x.id)));
      return;
    }
    if (e.metaKey || e.ctrlKey) {
      anchor.current = i;
      setPicked((p) => {
        const n = new Set(p);
        if (n.has(a.id)) n.delete(a.id);
        else n.add(a.id);
        return n;
      });
      return;
    }
    anchor.current = i;
    onOpen(a);
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (!flat.items.length) return;
    const step =
      e.key === "ArrowDown"
        ? cols
        : e.key === "ArrowUp"
          ? -cols
          : e.key === "ArrowRight" && layout === "grid"
            ? 1
            : e.key === "ArrowLeft" && layout === "grid"
              ? -1
              : 0;
    if (step) {
      e.preventDefault();
      const next = Math.max(0, Math.min(flat.items.length - 1, focus + step));
      setFocus(next);
      if (e.shiftKey)
        select(next, { shiftKey: true, metaKey: false, ctrlKey: false });
      const row = rows.findIndex(
        (r) => r.kind === "items" && next >= r.from && next < r.to,
      );
      if (row >= 0) virtual.scrollToIndex(row, { align: "auto" });
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      const a = flat.items[focus];
      if (a) onOpen(a);
    } else if (e.key === " ") {
      e.preventDefault();
      select(focus, { shiftKey: false, metaKey: true, ctrlKey: true });
    } else if (e.key === "Escape") setPicked(new Set());
  };

  const zip = async () => {
    try {
      const { blob, name } = await api.artifactsZip([...picked]);
      const href = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = href;
      link.download = name;
      link.click();
      URL.revokeObjectURL(href);
      notice({
        message: `Downloaded ${picked.size} artifact${picked.size === 1 ? "" : "s"} as ${name} (with manifest.json).`,
      });
    } catch (e) {
      notice({
        tone: "error",
        message: `Download failed: ${(e as Error).message}`,
      });
    }
  };

  const saveFilter = async () => {
    const name = window.prompt("Name this filter");
    if (!name?.trim()) return;
    const next = [
      ...saved.filter((s) => s.name !== name.trim()),
      { name: name.trim(), filters },
    ];
    setSaved(next);
    await projectsApi
      .putSetting("artifact_filters", next)
      .catch((e: Error) => notice({ tone: "error", message: e.message }));
  };

  return (
    <div className="flex h-full min-h-0 flex-col" data-artifacts="browser">
      <div className="flex flex-col gap-1.5 p-2">
        <label className="flex items-center gap-1.5 rounded-md bg-panel-raised px-2 py-1 text-[12.5px] focus-within:ring-1 focus-within:ring-ring">
          <Search
            className="h-3.5 w-3.5 shrink-0 text-faint"
            aria-hidden="true"
          />
          <input
            data-control="artifacts.search"
            value={filters.q}
            onChange={(e) => set({ q: e.target.value })}
            placeholder="Search name, tag, type or run"
            aria-label="Search artifacts"
            className="min-w-0 flex-1 bg-transparent text-foreground placeholder:text-faint focus:outline-none"
          />
        </label>
        <div className="flex flex-wrap items-center gap-1">
          <Seg
            value={filters.section}
            options={[
              ["all", "All"],
              ["pinned", "Pinned"],
              ["starred", "Starred"],
            ]}
            onChange={(v) => set({ section: v as Section })}
            control="artifacts.section"
          />
          <select
            data-control="artifacts.kind"
            aria-label="Type"
            value={filters.kind}
            onChange={(e) => set({ kind: e.target.value })}
            className={SELECT}
          >
            <option value="">All types</option>
            {Object.entries(KIND_LABEL).map(([k, l]) => (
              <option key={k} value={k}>
                {l}
              </option>
            ))}
          </select>
          <select
            data-control="artifacts.group"
            aria-label="Group by"
            value={filters.groupBy}
            onChange={(e) => set({ groupBy: e.target.value as GroupBy })}
            className={SELECT}
          >
            <option value="run">By run</option>
            <option value="node">By node</option>
            <option value="type">By type</option>
            <option value="date">By date</option>
          </select>
          <span className="ml-auto flex">
            <IconToggle
              on={layout === "grid"}
              label="Grid"
              control="artifacts.grid"
              onClick={() => setLayout("grid")}
            >
              <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />
            </IconToggle>
            <IconToggle
              on={layout === "list"}
              label="List"
              control="artifacts.list"
              onClick={() => setLayout("list")}
            >
              <List className="h-3.5 w-3.5" aria-hidden="true" />
            </IconToggle>
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1 text-[11.5px] text-muted-foreground">
          {runId ? (
            <Chip onClear={() => onClearScope?.("run")}>
              run {runId.slice(0, 8)}
            </Chip>
          ) : null}
          {node ? (
            <Chip onClear={() => onClearScope?.("node")}>node {node}</Chip>
          ) : null}
          {filters.tag ? (
            <Chip onClear={() => set({ tag: "" })}>#{filters.tag}</Chip>
          ) : null}
          <select
            data-control="artifacts.saved"
            aria-label="Saved filters"
            value=""
            onChange={(e) => {
              const f = saved.find((s) => s.name === e.target.value);
              if (f) setFilters(f.filters);
              else if (e.target.value === "__save") void saveFilter();
            }}
            className={SELECT}
          >
            <option value="">Saved filters…</option>
            {saved.map((s) => (
              <option key={s.name} value={s.name}>
                {s.name}
              </option>
            ))}
            <option value="__save">Save the current filter…</option>
          </select>
          <span className="text-faint">
            {items
              ? `${total.toLocaleString()} artifact${total === 1 ? "" : "s"}`
              : ""}
          </span>
        </div>
        {picked.size ? (
          <div className="flex items-center gap-1 rounded-md bg-panel px-2 py-1 text-caption">
            <span className="text-foreground">{picked.size} selected</span>
            <button
              type="button"
              data-control="artifacts.zip"
              onClick={() => void zip()}
              className={ACTION}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" /> Download
              zip
            </button>
            {picked.size === 2 ? (
              <button
                type="button"
                data-control="artifacts.compare"
                onClick={() => {
                  const [a, b] = [...picked];
                  onCompare(a, b);
                }}
                className={ACTION}
              >
                <GitCompare className="h-3.5 w-3.5" aria-hidden="true" />{" "}
                Compare
              </button>
            ) : null}
            <button
              type="button"
              data-control="artifacts.clear-selection"
              onClick={() => setPicked(new Set())}
              className={cn(ACTION, "ml-auto")}
              aria-label="Clear the selection"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        ) : null}
      </div>

      <section
        ref={scroller}
        // biome-ignore lint/a11y/noNoninteractiveTabindex: the list is navigated with the arrow keys
        tabIndex={0}
        onKeyDown={onKey}
        aria-label="Artifacts"
        className="custom-scroll relative min-h-0 flex-1 overflow-y-auto px-2 pb-2 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        {error ? (
          <p role="alert" className="px-1 text-caption">
            <span className="font-medium text-status-error">Error:</span>{" "}
            {error}
          </p>
        ) : items === null ? (
          <ul
            aria-label="Loading artifacts"
            className="flex flex-col gap-1.5 pt-1"
          >
            {[0, 1, 2, 3, 4].map((i) => (
              <li key={i} className="h-10 animate-pulse rounded-md bg-panel" />
            ))}
          </ul>
        ) : items.length === 0 ? (
          <div className="flex flex-col items-center gap-2 px-4 py-10 text-center">
            <Archive className="h-5 w-5 text-faint" aria-hidden="true" />
            <p className="text-caption text-muted-foreground">
              {filters.q ||
              filters.kind ||
              filters.tag ||
              filters.section !== "all" ||
              runId ||
              node
                ? "No artifact matches these filters."
                : "No artifacts yet: run a workflow. Every run saves its results, plots, code and a report here automatically."}
            </p>
          </div>
        ) : (
          <div style={{ height: virtual.getTotalSize(), position: "relative" }}>
            {vItems.map((v) => {
              const r = rows[v.index];
              return (
                <div
                  key={v.key}
                  data-index={v.index}
                  ref={virtual.measureElement}
                  className="absolute left-0 w-full"
                  style={{ top: v.start }}
                >
                  {r.kind === "head" ? (
                    <h3 className="flex items-baseline gap-2 px-1 pb-1 pt-2 text-[11px] text-faint">
                      <span className="font-mono">{r.label}</span>
                      <span>{r.count}</span>
                    </h3>
                  ) : (
                    <ul
                      className={cn(
                        layout === "grid" ? "grid gap-2 pb-2" : "flex flex-col",
                      )}
                      style={
                        layout === "grid"
                          ? {
                              gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))`,
                            }
                          : undefined
                      }
                    >
                      {flat.items.slice(r.from, r.to).map((a, j) => {
                        const i = r.from + j;
                        return (
                          <Item
                            key={a.id}
                            a={a}
                            layout={layout}
                            active={selectedId === a.id}
                            focused={focus === i}
                            picked={picked.has(a.id)}
                            onClick={(e) => select(i, e)}
                            onToggle={() =>
                              select(i, {
                                shiftKey: false,
                                metaKey: true,
                                ctrlKey: true,
                              })
                            }
                          />
                        );
                      })}
                    </ul>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>
      {storage ? <StorageLine s={storage} /> : null}
    </div>
  );
}

const SELECT =
  "h-6 rounded bg-panel-raised px-1 text-[11.5px] text-foreground focus:outline-none focus-visible:ring-1 focus-visible:ring-ring";
const ACTION =
  "flex items-center gap-1 rounded px-1.5 py-0.5 text-muted-foreground hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

function Item({
  a,
  layout,
  active,
  focused,
  picked,
  onClick,
  onToggle,
}: {
  a: StoredArtifact;
  layout: "grid" | "list";
  active: boolean;
  focused: boolean;
  picked: boolean;
  onClick: (e: React.MouseEvent) => void;
  onToggle: () => void;
}) {
  const drag = (e: React.DragEvent) => {
    e.dataTransfer.setData(
      ARTIFACT_DRAG_MIME,
      JSON.stringify({
        id: a.id,
        kind: a.kind,
        name: label(a),
        sha256: a.sha256,
      }),
    );
    e.dataTransfer.effectAllowed = "copy";
  };
  const meta = `${KIND_LABEL[a.kind] ?? a.kind} · ${formatBytes(a.bytes)}`;
  return (
    <li
      draggable
      onDragStart={drag}
      data-artifact={a.id}
      aria-selected={picked}
      className={cn(
        "group relative rounded-md",
        active ? "bg-panel-raised" : "hover:bg-panel",
        picked && "ring-1 ring-ring",
        focused && "outline outline-1 outline-ring/50",
      )}
    >
      <input
        type="checkbox"
        aria-label={`Select ${label(a)}`}
        checked={picked}
        onChange={onToggle}
        className={cn(
          "absolute z-10",
          layout === "grid"
            ? "left-1.5 top-1.5"
            : "left-1.5 top-1/2 -translate-y-1/2",
          !picked && "opacity-0 focus:opacity-100 group-hover:opacity-100",
        )}
        tabIndex={-1}
      />
      <button
        type="button"
        data-control="artifacts.open"
        onClick={onClick}
        title={`${label(a)}\n${meta}\n${exactTime(a.created * 1000)}`}
        tabIndex={-1}
        className={cn(
          "flex w-full text-left focus-visible:outline-none",
          layout === "grid"
            ? "flex-col gap-1 p-2"
            : "items-center gap-2 py-1 pl-6 pr-1.5",
        )}
      >
        {layout === "grid" ? (
          <Thumb a={a} className="h-20 w-full" />
        ) : (
          <Thumb a={a} className="h-8 w-12 shrink-0" />
        )}
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="flex min-w-0 items-center gap-1 text-[12.5px] text-foreground">
            {a.pinned ? (
              <Pin
                className="h-3 w-3 shrink-0 text-faint"
                aria-label="pinned"
              />
            ) : null}
            {a.starred ? (
              <Star
                className="h-3 w-3 shrink-0 fill-current text-status-warn"
                aria-label="starred"
              />
            ) : null}
            <span className="truncate">{label(a)}</span>
          </span>
          <span className="truncate font-mono text-[10.5px] text-faint">
            {meta} · {timeLabel(a.created * 1000)}
            {!a.complete ? " · incomplete" : ""}
            {a.cached_from ? " · from cache" : ""}
          </span>
        </span>
      </button>
    </li>
  );
}

/** A thumbnail from the artifact's real content: its plot, its counts, its series; else its type. */
export function Thumb({
  a,
  className,
}: { a: StoredArtifact; className?: string }) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    if (a.media_type !== "image/svg+xml" || a.bytes > 400_000) return;
    let url: string | null = null;
    let live = true;
    api
      .artifactContent(a.id)
      .then((blob) => {
        if (!live) return;
        url = URL.createObjectURL(blob);
        setSrc(url);
      })
      .catch(() => {});
    return () => {
      live = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [a.id, a.media_type, a.bytes]);
  const p = a.preview as { top?: [string, number][]; spark?: number[] };
  return (
    <span
      className={cn(
        "flex items-center justify-center overflow-hidden rounded bg-background",
        className,
      )}
      aria-hidden="true"
    >
      {src ? (
        <img
          src={src}
          alt=""
          className="h-full w-full bg-white object-contain"
          loading="lazy"
        />
      ) : p.top?.length ? (
        <Bars values={p.top.map(([, v]) => Number(v))} />
      ) : p.spark?.length ? (
        <Spark values={p.spark} />
      ) : (
        <span className="font-mono text-[10px] uppercase text-faint">
          {a.format}
        </span>
      )}
    </span>
  );
}

function Bars({ values }: { values: number[] }) {
  const max = Math.max(1e-12, ...values);
  const w = 100 / Math.max(values.length, 1);
  return (
    <svg
      viewBox="0 0 100 40"
      preserveAspectRatio="none"
      className="h-full w-full"
      aria-hidden="true"
    >
      {values.map((v, i) => (
        <rect
          // biome-ignore lint/suspicious/noArrayIndexKey: bars are positional
          key={i}
          x={i * w + w * 0.15}
          width={w * 0.7}
          y={40 - (v / max) * 36}
          height={(v / max) * 36}
          rx={1}
          className="fill-[hsl(var(--port-qubits))]"
        />
      ))}
    </svg>
  );
}

function Spark({ values }: { values: number[] }) {
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const pts = values
    .map(
      (v, i) =>
        `${(i / Math.max(values.length - 1, 1)) * 100},${36 - ((v - lo) / (hi - lo || 1)) * 32}`,
    )
    .join(" ");
  return (
    <svg
      viewBox="0 0 100 40"
      preserveAspectRatio="none"
      className="h-full w-full"
      aria-hidden="true"
    >
      <polyline
        points={pts}
        fill="none"
        strokeWidth={1.5}
        vectorEffect="non-scaling-stroke"
        className="stroke-foreground"
      />
    </svg>
  );
}

function StorageLine({ s }: { s: StorageUse }) {
  const pct = s.storage_limit
    ? Math.min(100, (s.stored / s.storage_limit) * 100)
    : null;
  return (
    <section
      aria-label="Storage"
      className="flex flex-col gap-1 border-t border-divider px-3 py-2 text-[11px]"
    >
      <div className="flex justify-between">
        <span className="text-muted-foreground">
          Artifacts {formatBytes(s.artifacts)} · all storage{" "}
          {formatBytes(s.stored)}
        </span>
        {s.storage_limit ? (
          <span className="font-mono text-faint">
            of {formatBytes(s.storage_limit)}
          </span>
        ) : null}
      </div>
      {pct != null ? (
        <div className="h-1 overflow-hidden rounded-full bg-panel-raised">
          <div
            className={cn(
              "h-full",
              pct > 90 ? "bg-status-warn" : "bg-[hsl(var(--port-qubits))]",
            )}
            style={{ width: `${pct}%` }}
          />
        </div>
      ) : null}
      {s.metered && s.free_quota != null ? (
        <span className="text-faint">
          Storage over {formatBytes(s.free_quota)} drains batteries.
        </span>
      ) : null}
    </section>
  );
}

function Seg({
  value,
  options,
  onChange,
  control,
}: {
  value: string;
  options: [string, string][];
  onChange: (v: string) => void;
  control: string;
}) {
  return (
    <span className="flex rounded bg-panel-raised p-0.5">
      {options.map(([v, l]) => (
        <button
          key={v}
          type="button"
          aria-pressed={value === v}
          data-control={`${control}.${v}`}
          onClick={() => onChange(v)}
          className={cn(
            "rounded px-1.5 text-[11.5px]",
            value === v
              ? "bg-tab-active text-foreground"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {l}
        </button>
      ))}
    </span>
  );
}

function IconToggle({
  on,
  label: l,
  control,
  onClick,
  children,
}: {
  on: boolean;
  label: string;
  control: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      aria-label={l}
      title={l}
      data-control={control}
      onClick={onClick}
      className={cn(
        "flex h-6 w-6 items-center justify-center rounded",
        on
          ? "bg-tab-active text-foreground"
          : "text-faint hover:text-foreground",
      )}
    >
      {children}
    </button>
  );
}

function Chip({
  children,
  onClear,
}: { children: React.ReactNode; onClear: () => void }) {
  return (
    <span className="flex items-center gap-1 rounded bg-panel-raised px-1.5 py-0.5 font-mono">
      {children}
      <button
        type="button"
        onClick={onClear}
        aria-label="Clear"
        className="text-faint hover:text-foreground"
      >
        <X className="h-3 w-3" aria-hidden="true" />
      </button>
    </span>
  );
}
