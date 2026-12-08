import { AdminQueue } from "@/components/marketplace/admin-queue";
import { ListingDetail } from "@/components/marketplace/listing-detail";
import { PublishDialog } from "@/components/marketplace/publish-dialog";
import { Sparkline } from "@/components/marketplace/sparkline";
import { cn } from "@/lib/cn";
import {
  type Listing,
  type ListingDetail as ListingDetailData,
  type MarketMeta,
  type SearchParams,
  market,
} from "@/lib/api/marketplace";
import { formatBytes } from "@/lib/datasets/upload";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  BadgeCheck,
  LayoutGrid,
  List,
  Search,
  ShieldAlert,
  Store,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

/** Where "Use in workflow" puts the dataset: the shell adds a pinned Dataset node. */
export type UseDataset = (d: {
  datasetId: string;
  version: number;
  name: string;
}) => void;

type View =
  | { kind: "browse" }
  | { kind: "listing"; id: string }
  | { kind: "admin" };

const PAGE = 60;
const CARD_MIN_W = 250;
const CARD_H = 196;
const ROW_H = 64;

/**
 * The Dataset Marketplace: search and filter on the server, featured
 * collections (editorial, from config), recently added, and "Recommended for
 * this node" when opened from a Dataset node. Every number shown is real:
 * counts start at 0 and thumbnails are each dataset's own distribution.
 */
export function MarketplacePage({
  onUse,
  onOpenDataset,
  context,
}: {
  onUse: UseDataset;
  onOpenDataset: (id: string, name: string) => void;
  /** Opened from a Dataset node: its downstream qubits and task, for recommendations. */
  context?: { qubits: number | null; task: string | null } | null;
}) {
  const [view, setView] = useState<View>({ kind: "browse" });
  const [meta, setMeta] = useState<MarketMeta | null>(null);
  const [publishing, setPublishing] = useState(false);
  // A new version of one of your listings (null: a new listing).
  const [updating, setUpdating] = useState<ListingDetailData | null>(null);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    void refresh;
    let live = true;
    market
      .meta()
      .then((m) => live && setMeta(m))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [refresh]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PublishDialog
        open={publishing}
        onOpenChange={(o) => {
          setPublishing(o);
          if (!o) setUpdating(null);
        }}
        meta={meta}
        update={updating}
        onPublished={(id) => {
          setPublishing(false);
          setUpdating(null);
          setRefresh((n) => n + 1);
          setView({ kind: "listing", id });
        }}
      />
      {view.kind === "listing" ? (
        <ListingDetail
          key={view.id}
          id={view.id}
          meta={meta}
          onBack={() => setView({ kind: "browse" })}
          onUse={onUse}
          onOpenDataset={onOpenDataset}
          onNewVersion={(l) => {
            setUpdating(l);
            setPublishing(true);
          }}
        />
      ) : view.kind === "admin" ? (
        <AdminQueue
          onBack={() => setView({ kind: "browse" })}
          onOpen={(id) => setView({ kind: "listing", id })}
        />
      ) : (
        <Browse
          meta={meta}
          context={context ?? null}
          refresh={refresh}
          onOpen={(id) => setView({ kind: "listing", id })}
          onPublish={() => setPublishing(true)}
          onAdmin={() => setView({ kind: "admin" })}
        />
      )}
    </div>
  );
}

type Filters = {
  task: string;
  license: string;
  verified: boolean;
  fits: string;
  pca: boolean;
  sort: NonNullable<SearchParams["sort"]>;
};

const NO_FILTERS: Filters = {
  task: "",
  license: "",
  verified: false,
  fits: "",
  pca: false,
  sort: "relevance",
};

function Browse({
  meta,
  context,
  refresh,
  onOpen,
  onPublish,
  onAdmin,
}: {
  meta: MarketMeta | null;
  context: { qubits: number | null; task: string | null } | null;
  refresh: number;
  onOpen: (id: string) => void;
  onPublish: () => void;
  onAdmin: () => void;
}) {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [f, setF] = useState<Filters>(NO_FILTERS);
  const [layout, setLayout] = useState<"grid" | "list">("grid");
  const [items, setItems] = useState<Listing[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [recent, setRecent] = useState<Listing[] | null>(null);
  const [recommended, setRecommended] = useState<Listing[] | null>(null);
  const [attempt, setAttempt] = useState(0);

  // Typing settles for 200 ms before it searches; each search aborts the last.
  useEffect(() => {
    const t = setTimeout(() => setQuery(q.trim()), 200);
    return () => clearTimeout(t);
  }, [q]);

  const params = useMemo<SearchParams>(
    () => ({
      q: query || undefined,
      task: f.task || undefined,
      license: f.license || undefined,
      verified: f.verified || undefined,
      fits_qubits: f.fits ? Number(f.fits) : undefined,
      with_pca: f.fits && f.pca ? true : undefined,
      sort: f.sort,
    }),
    [query, f],
  );
  const filtered =
    !!query ||
    JSON.stringify({ ...f, sort: "relevance" }) !== JSON.stringify(NO_FILTERS);

  useEffect(() => {
    void refresh;
    void attempt;
    const ctrl = new AbortController();
    setError(null);
    market
      .search({ ...params, limit: PAGE }, ctrl.signal)
      .then((r) => {
        setItems(r.items);
        setTotal(r.total);
      })
      .catch((e: Error) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => ctrl.abort();
  }, [params, refresh, attempt]);

  useEffect(() => {
    void refresh;
    market
      .search({ sort: "newest", limit: 8 })
      .then((r) => setRecent(r.items))
      .catch(() => setRecent([]));
  }, [refresh]);

  useEffect(() => {
    if (!context?.qubits && !context?.task) return;
    market
      .recommended(context.qubits, context.task)
      .then(setRecommended)
      .catch(() => setRecommended([]));
  }, [context?.qubits, context?.task]);

  const loadMore = useCallback(() => {
    if (!items || loadingMore || items.length >= total) return;
    setLoadingMore(true);
    market
      .search({ ...params, limit: PAGE, offset: items.length })
      .then((r) => setItems((prev) => [...(prev ?? []), ...r.items]))
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoadingMore(false));
  }, [items, loadingMore, total, params]);

  const set = <K extends keyof Filters>(k: K, v: Filters[K]) =>
    setF((prev) => ({ ...prev, [k]: v }));

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex flex-wrap items-center gap-2 px-5 pb-2 pt-4">
        <Store className="h-4 w-4 text-faint" aria-hidden="true" />
        <h1 className="text-heading-3 text-foreground">Dataset Marketplace</h1>
        <div className="ml-auto flex items-center gap-1.5">
          {meta?.admin ? (
            <button
              type="button"
              onClick={onAdmin}
              data-control="market-admin"
              className="flex h-8 items-center gap-1.5 rounded-md px-2.5 text-body-sm text-muted-foreground ring-1 ring-divider transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-ring"
            >
              <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
              Review reports
            </button>
          ) : null}
          <button
            type="button"
            onClick={onPublish}
            data-control="market-publish"
            className="flex h-8 items-center gap-1.5 rounded-md bg-foreground/90 px-3 text-body-sm font-medium text-background transition-colors hover:bg-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            <Upload className="h-3.5 w-3.5" aria-hidden="true" />
            Publish a dataset
          </button>
        </div>
      </header>

      {/* The filter bar stays while the results scroll. */}
      <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b border-divider bg-background px-5 pb-2.5">
        <label className="flex h-8 min-w-[11rem] flex-1 items-center gap-2 rounded-md bg-panel-raised px-2 focus-within:ring-1 focus-within:ring-ring">
          <Search className="h-3.5 w-3.5 text-faint" aria-hidden="true" />
          <input
            aria-label="Search datasets"
            placeholder="Search by name, column, task or licence"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            className="min-w-0 flex-1 bg-transparent text-body-sm text-foreground placeholder:text-faint focus:outline-none"
          />
        </label>
        <Select
          label="Task"
          value={f.task}
          onChange={(v) => set("task", v)}
          options={[
            ["", "Any task"],
            ...(meta?.tasks ?? []).map((t) => [t, t] as [string, string]),
          ]}
        />
        <Select
          label="Licence"
          value={f.license}
          onChange={(v) => set("license", v)}
          options={[
            ["", "Any licence"],
            ...(meta?.public_licenses ?? []).map(
              (l) => [l, l] as [string, string],
            ),
          ]}
        />
        <label className="flex h-8 items-center gap-1.5 rounded-md px-2 text-body-sm text-muted-foreground ring-1 ring-divider">
          Fits
          <input
            type="number"
            min={1}
            max={64}
            inputMode="numeric"
            aria-label="Fits this many qubits"
            placeholder="any"
            value={f.fits}
            onChange={(e) => set("fits", e.target.value.replace(/\D/g, ""))}
            className="w-10 bg-transparent text-foreground placeholder:text-faint focus:outline-none"
          />
          qubits
        </label>
        <label
          className={cn(
            "flex h-8 items-center gap-1.5 text-body-sm",
            f.fits ? "text-muted-foreground" : "text-faint",
          )}
        >
          <input
            type="checkbox"
            checked={f.pca}
            disabled={!f.fits}
            title={
              f.fits
                ? undefined
                : "Only for datasets that fit the qubit count: turn on “fits” first"
            }
            onChange={(e) => set("pca", e.target.checked)}
          />
          with PCA
        </label>
        <label className="flex h-8 items-center gap-1.5 text-body-sm text-muted-foreground">
          <input
            type="checkbox"
            checked={f.verified}
            onChange={(e) => set("verified", e.target.checked)}
          />
          Verified
        </label>
        <Select
          label="Sort"
          value={f.sort}
          onChange={(v) => set("sort", v as Filters["sort"])}
          options={[
            ["relevance", "Relevance"],
            ["newest", "Newest"],
            ["downloads", "Most downloaded"],
            ["uses", "Most used"],
          ]}
        />
        <fieldset
          className="flex items-center rounded-md ring-1 ring-divider"
          aria-label="Layout"
        >
          {(
            [
              ["grid", LayoutGrid, "Grid"],
              ["list", List, "List"],
            ] as const
          ).map(([id, Icon, label]) => (
            <button
              key={id}
              type="button"
              aria-label={label}
              aria-pressed={layout === id}
              onClick={() => setLayout(id)}
              className={cn(
                "flex h-8 w-8 items-center justify-center rounded-md focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                layout === id
                  ? "bg-panel-raised text-foreground"
                  : "text-faint hover:text-foreground",
              )}
            >
              <Icon className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          ))}
        </fieldset>
        {filtered ? (
          <button
            type="button"
            onClick={() => {
              setQ("");
              setF(NO_FILTERS);
            }}
            className="h-8 rounded-md px-2 text-body-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            Clear
          </button>
        ) : null}
      </div>

      <Results
        items={items}
        total={total}
        error={error}
        layout={layout}
        onOpen={onOpen}
        onRetry={() => setAttempt((n) => n + 1)}
        onEnd={loadMore}
        before={
          filtered ? null : (
            <div className="flex flex-col gap-6 pb-2">
              {recommended && context ? (
                <Shelf
                  title="Recommended for this node"
                  description={[
                    context.task ? `Task: ${context.task}` : null,
                    context.qubits
                      ? `fits ${context.qubits} qubits without reducing`
                      : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                  items={recommended}
                  empty="Nothing in the catalog matches this node's task and qubits yet."
                  onOpen={onOpen}
                />
              ) : null}
              {(meta?.featured ?? [])
                .filter((c) => c.items.length)
                .map((c) => (
                  <Shelf
                    key={c.title}
                    title={c.title}
                    description={c.description}
                    items={c.items}
                    onOpen={onOpen}
                  />
                ))}
              {recent?.length ? (
                <Shelf title="Recently added" items={recent} onOpen={onOpen} />
              ) : null}
              <h2 className="text-body-sm font-medium text-foreground">
                All datasets
              </h2>
            </div>
          )
        }
      />
    </div>
  );
}

function Select({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: [string, string][];
}) {
  return (
    <select
      aria-label={label}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="h-8 rounded-md bg-background px-2 text-body-sm text-foreground ring-1 ring-divider focus:outline-none focus-visible:ring-ring"
    >
      {options.map(([v, l]) => (
        <option key={v} value={v}>
          {l}
        </option>
      ))}
    </select>
  );
}

function Shelf({
  title,
  description,
  items,
  empty,
  onOpen,
}: {
  title: string;
  description?: string;
  items: Listing[];
  empty?: string;
  onOpen: (id: string) => void;
}) {
  return (
    <section aria-label={title} className="flex flex-col gap-2">
      <div>
        <h2 className="text-body-sm font-medium text-foreground">{title}</h2>
        {description ? (
          <p className="text-caption text-muted-foreground">{description}</p>
        ) : null}
      </div>
      {items.length === 0 ? (
        <p className="text-caption text-faint">{empty}</p>
      ) : (
        <ul className="flex gap-3 overflow-x-auto pb-1">
          {items.map((l) => (
            <li key={l.id} className="w-[250px] shrink-0">
              <Card listing={l} onOpen={onOpen} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Results({
  items,
  total,
  error,
  layout,
  before,
  onOpen,
  onRetry,
  onEnd,
}: {
  items: Listing[] | null;
  total: number;
  error: string | null;
  layout: "grid" | "list";
  before: React.ReactNode;
  onOpen: (id: string) => void;
  onRetry: () => void;
  onEnd: () => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const listTop = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  const [margin, setMargin] = useState(0);
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(e.contentRect.width - 40));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const cols =
    layout === "grid"
      ? Math.max(1, Math.floor((width + 12) / (CARD_MIN_W + 12)))
      : 1;
  const list = items ?? [];
  const rowCount = Math.ceil(list.length / cols);
  const virtual = useVirtualizer({
    count: rowCount,
    getScrollElement: () => scroller.current,
    estimateSize: () => (layout === "grid" ? CARD_H + 12 : ROW_H + 4),
    overscan: 4,
    // The shelves above the list scroll with it.
    scrollMargin: margin,
  });
  useEffect(() => {
    setMargin(listTop.current?.offsetTop ?? 0);
  });
  useEffect(() => {
    void layout;
    void cols;
    virtual.measure();
  }, [layout, cols, virtual]);
  const vItems = virtual.getVirtualItems();
  useEffect(() => {
    const last = vItems.at(-1);
    if (last && last.index >= rowCount - 2) onEnd();
  }, [vItems, rowCount, onEnd]);

  // Arrow keys move between cards (a grid of buttons).
  const onKeyDown = (e: React.KeyboardEvent) => {
    const el = document.activeElement as HTMLElement | null;
    const i = Number(el?.dataset.cardIndex ?? Number.NaN);
    if (Number.isNaN(i)) return;
    const step = {
      ArrowRight: 1,
      ArrowLeft: -1,
      ArrowDown: cols,
      ArrowUp: -cols,
    }[e.key];
    if (!step) return;
    e.preventDefault();
    const next = Math.max(0, Math.min(list.length - 1, i + step));
    virtual.scrollToIndex(Math.floor(next / cols));
    requestAnimationFrame(() =>
      scroller.current
        ?.querySelector<HTMLElement>(`[data-card-index="${next}"]`)
        ?.focus(),
    );
  };

  return (
    <div
      ref={scroller}
      className="relative min-h-0 flex-1 overflow-y-auto px-5 pt-4"
      onKeyDown={onKeyDown}
    >
      {before}
      {error ? (
        <div
          role="alert"
          className="flex items-center gap-3 rounded-lg px-3 py-6 text-body-sm text-muted-foreground"
        >
          <span>Could not load the marketplace: {error}</span>
          <button
            type="button"
            onClick={onRetry}
            className="rounded-md px-2 py-1 text-foreground ring-1 ring-divider hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring"
          >
            Retry
          </button>
        </div>
      ) : items === null ? (
        <ul
          aria-label="Loading datasets"
          className="grid gap-3"
          style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}
        >
          {Array.from({ length: cols * 2 }, (_, i) => `skeleton-${i}`).map(
            (k) => (
              <li
                key={k}
                className="animate-pulse rounded-lg bg-panel-raised"
                style={{ height: layout === "grid" ? CARD_H : ROW_H }}
              />
            ),
          )}
        </ul>
      ) : list.length === 0 ? (
        <p className="py-8 text-center text-body-sm text-muted-foreground">
          No dataset matches these filters.
        </p>
      ) : (
        <>
          <p className="pb-2 text-caption text-faint" aria-live="polite">
            {total.toLocaleString()} dataset{total === 1 ? "" : "s"}
          </p>
          <div
            ref={listTop}
            style={{ height: virtual.getTotalSize(), position: "relative" }}
          >
            {vItems.map((row) => (
              <div
                key={row.key}
                className="absolute left-0 right-0 grid gap-3"
                style={{
                  transform: `translateY(${row.start - virtual.options.scrollMargin}px)`,
                  gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))`,
                }}
              >
                {list
                  .slice(row.index * cols, row.index * cols + cols)
                  .map((l, j) =>
                    layout === "grid" ? (
                      <Card
                        key={l.id}
                        listing={l}
                        onOpen={onOpen}
                        index={row.index * cols + j}
                      />
                    ) : (
                      <Row
                        key={l.id}
                        listing={l}
                        onOpen={onOpen}
                        index={row.index * cols + j}
                      />
                    ),
                  )}
              </div>
            ))}
          </div>
          <div className="h-6" />
        </>
      )}
    </div>
  );
}

function Verified({ listing }: { listing: Listing }) {
  if (!listing.verified) return null;
  return (
    <span
      className="inline-flex items-center gap-0.5 text-[11px] text-status-ok"
      title={`Verified by ${listing.verified_by ?? "the publishing checks"}`}
    >
      <BadgeCheck className="h-3 w-3" aria-hidden="true" />
      Verified
    </span>
  );
}

function facts(l: Listing): string {
  if (l.kind === "link_out") {
    // Not hosted here: say so, with what the source holds.
    return ["Link-out: import from the source", l.link_out?.size_note ?? null]
      .filter(Boolean)
      .join(" · ");
  }
  return [
    l.rows != null ? `${l.rows.toLocaleString()} rows` : null,
    l.features != null
      ? `${l.features} feature${l.features === 1 ? "" : "s"}`
      : null,
    l.bytes != null ? formatBytes(l.bytes) : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

function Card({
  listing: l,
  onOpen,
  index,
}: { listing: Listing; onOpen: (id: string) => void; index?: number }) {
  return (
    <button
      type="button"
      data-card-index={index}
      aria-label={`${l.title}, ${l.publisher}${l.verified ? ", verified" : ""}: ${facts(l)}`}
      onClick={() => onOpen(l.id)}
      className="flex w-full flex-col gap-2 rounded-lg bg-panel p-3 text-left ring-1 ring-divider transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring"
      style={{ height: CARD_H }}
    >
      <div className="flex min-w-0 items-start justify-between gap-2">
        <span className="line-clamp-2 text-body-sm font-medium text-foreground">
          {l.title}
        </span>
        <Verified listing={l} />
      </div>
      <span className="truncate text-caption text-muted-foreground">
        {l.publisher}
      </span>
      <Sparkline spark={l.spark} />
      <span className="truncate font-mono text-[11px] text-faint">
        {facts(l)}
      </span>
      <span className="mt-auto flex items-center justify-between gap-2 text-[11px] text-faint">
        <span className="truncate">
          {l.task} · {l.license_spdx}
        </span>
        <span title="Real counts: downloads and uses in workflows">
          {l.downloads.toLocaleString()} ↓ · {l.uses.toLocaleString()} used
        </span>
      </span>
    </button>
  );
}

function Row({
  listing: l,
  onOpen,
  index,
}: { listing: Listing; onOpen: (id: string) => void; index?: number }) {
  return (
    <button
      type="button"
      data-card-index={index}
      aria-label={`${l.title}, ${l.publisher}${l.verified ? ", verified" : ""}: ${facts(l)}`}
      onClick={() => onOpen(l.id)}
      className="flex w-full items-center gap-4 rounded-lg px-3 text-left transition-colors hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      style={{ height: ROW_H }}
    >
      <div className="w-28 shrink-0">
        <Sparkline spark={l.spark} height={28} />
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <span className="flex items-center gap-2 truncate text-body-sm text-foreground">
          {l.title} <Verified listing={l} />
        </span>
        <span className="truncate text-caption text-muted-foreground">
          {l.publisher} · {l.task} · {l.license_spdx}
        </span>
      </div>
      <span className="hidden shrink-0 font-mono text-[11px] text-faint md:block">
        {facts(l)}
      </span>
      <span className="shrink-0 text-[11px] text-faint">
        {l.downloads.toLocaleString()} ↓ · {l.uses.toLocaleString()} used
      </span>
    </button>
  );
}
