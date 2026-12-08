import { type DragEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import type { InstalledExt } from "@/lib/api/vsx";
import { cn } from "@/lib/cn";
import { DependentsDialog, useVsxActions } from "./actions";
import { ExtensionDetails } from "./details";
import { ExtensionCard } from "./extension-card";
import { InstallDialog, type InstallSource } from "./install-dialog";
import {
  categoryKey,
  DEFAULT_FILTERS,
  type Filters,
  SECTIONS,
  SORTS,
  type Section,
  chipLabel,
  emptyMessage,
  filterInstalled,
  isRemoteSection,
  sectionCounts,
  withInstallState,
} from "./model";
import { StateBlock, Tabs, Panel, btn, field } from "./ui";
import { useCategories, useDebounced, useInstalled, useSearch } from "./use-vsx-data";

const PREFIX = "vsx-market";

/**
 * The VS Code extension marketplace: Browse / Recommended / Popular / Recently updated (live from the
 * registry through the Studio server) and Installed / Disabled / Built-in (what this Studio has), with search,
 * category chips, sort, details and the install flow. Nothing is listed that the API did not return.
 */
export function VsxMarketplace() {
  const [section, setSection] = useState<Section>("browse");
  const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS);
  const [openId, setOpenId] = useState<string | null>(null);
  const [install, setInstall] = useState<InstallSource | null>(null);
  const [dragging, setDragging] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const searchId = useId();
  const langId = useId();
  const sortId = useId();
  const file = useRef<HTMLInputElement>(null);

  const debounced = useDebounced(filters, 300);
  const remote = isRemoteSection(section);
  const search = useSearch(remote, section, debounced);
  const installed = useInstalled();
  const categories = useCategories();
  const actions = useVsxActions(installed.reload);

  const all = useMemo<InstalledExt[]>(() => installed.data ?? [], [installed.data]);
  const counts = sectionCounts(all);
  const set = (p: Partial<Filters>) => setFilters((f) => ({ ...f, ...p }));

  const rows = useMemo(
    () =>
      remote
        ? search.pages.items.map((i) => withInstallState(i, installed.data))
        : filterInstalled(all, section as "installed" | "disabled" | "builtin", debounced.query, debounced.category),
    [remote, search.pages.items, installed.data, all, section, debounced.query, debounced.category],
  );

  // Infinite scroll: the sentinel asks for the next page when it scrolls into view ("Load more" does the same).
  const sentinel = useRef<HTMLLIElement>(null);
  const { more, loadMore, loadingMore, loading } = search;
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !remote || !more || loadingMore || loading || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) loadMore();
    });
    io.observe(el);
    return () => io.disconnect();
  }, [remote, more, loadingMore, loading, loadMore]);

  const pickFile = (f: File | undefined) => {
    setImportError(null);
    if (!f) return;
    if (!/\.vsix$/i.test(f.name)) {
      setImportError(`${f.name} is not a .vsix file.`);
      return;
    }
    setInstall({ kind: "vsix", file: f });
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    pickFile(e.dataTransfer.files[0]);
  };

  if (openId !== null)
    return (
      <div className="min-h-0 flex-1 overflow-y-auto">
        <ExtensionDetails
          key={openId}
          id={openId}
          installed={all}
          onBack={() => setOpenId(null)}
          onOpen={setOpenId}
          onInstall={setInstall}
          onChanged={installed.reload}
        />
        <InstallDialog source={install} installedIds={all.map((e) => e.id)} onClose={() => setInstall(null)} onInstalled={installed.reload} />
      </div>
    );

  const total = remote ? search.pages.total : rows.length;
  const status = remote
    ? search.loading
      ? "Searching…"
      : search.error
        ? ""
        : `${total} extension${total === 1 ? "" : "s"} found, showing ${rows.length}`
    : `${rows.length} extension${rows.length === 1 ? "" : "s"}`;

  return (
    <section
      aria-label="VS Code extension marketplace"
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
      className={cn("flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-6 py-4 text-[13px]", dragging && "ring-2 ring-inset ring-accent")}
    >
      <div className="flex flex-wrap items-center gap-3">
        <label htmlFor={searchId} className="sr-only">
          Search extensions by name, publisher, category or functionality
        </label>
        <input
          id={searchId}
          type="search"
          value={filters.query}
          onChange={(e) => set({ query: e.target.value })}
          placeholder="Search name, publisher, category, functionality"
          className={cn(field, "w-[340px] max-w-full")}
        />
        <label htmlFor={langId} className="sr-only">
          Language
        </label>
        <input id={langId} type="text" value={filters.language} onChange={(e) => set({ language: e.target.value })} placeholder="Language (python, cpp…)" className={cn(field, "w-[190px]")} />
        {section === "browse" ? (
          <>
            <label htmlFor={sortId} className="text-muted-foreground">
              Sort by
            </label>
            <select id={sortId} value={filters.sort} onChange={(e) => set({ sort: e.target.value as Filters["sort"] })} className={field}>
              {SORTS.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </select>
          </>
        ) : null}
        <div className="ml-auto flex items-center gap-2">
          <input
            ref={file}
            type="file"
            accept=".vsix"
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              pickFile(f);
            }}
          />
          <button type="button" onClick={() => file.current?.click()} className={btn()}>
            Import .vsix…
          </button>
        </div>
      </div>
      {importError ? (
        <p role="alert" className="text-status-error">
          {importError}
        </p>
      ) : null}

      <fieldset aria-label="Categories" className="m-0 flex min-w-0 flex-wrap gap-1.5 border-0 p-0">
        {categories.error ? (
          <StateBlock kind="error" onRetry={categories.reload}>
            Categories could not be read: {categories.error}
          </StateBlock>
        ) : (
          (categories.data ?? []).map((c) => {
            const key = categoryKey(c);
            const on = filters.category === key;
            return (
              <button
                key={key}
                type="button"
                aria-pressed={on}
                onClick={() => set({ category: on ? null : key })}
                className={cn(
                  "rounded-full px-2.5 py-0.5 text-[12px] ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring",
                  on ? "bg-foreground text-background" : "bg-background text-foreground hover:bg-panel-raised",
                )}
              >
                {chipLabel(c)}
              </button>
            );
          })
        )}
      </fieldset>

      <Tabs
        label="Marketplace sections"
        idPrefix={PREFIX}
        value={section}
        onChange={setSection}
        tabs={SECTIONS.map((s) => ({
          id: s.id,
          label:
            s.id === "installed" || s.id === "disabled" || s.id === "builtin"
              ? `${s.label}${installed.data ? ` (${counts[s.id]})` : ""}`
              : s.label,
        }))}
        className="border-b border-divider pb-1"
      />
      <output aria-live="polite" className="block text-[12px] text-muted-foreground">
        {status}
      </output>

      {actions.notice ? (
        <output className="block text-foreground">{actions.notice}</output>
      ) : null}
      {actions.error ? (
        <p role="alert" className="text-status-error">
          {actions.error.id}: {actions.error.message}
        </p>
      ) : null}

      <Panel idPrefix={PREFIX} tab={section}>
        {remote && search.error ? (
          <StateBlock kind="error" onRetry={search.reload}>
            The marketplace could not be searched: {search.error}
          </StateBlock>
        ) : !remote && installed.error ? (
          <StateBlock kind="error" onRetry={installed.reload}>
            The installed extensions could not be read: {installed.error}
          </StateBlock>
        ) : (remote ? search.loading : installed.loading && !installed.data) ? (
          <StateBlock kind="loading">{remote ? "Searching the marketplace…" : "Reading the installed extensions…"}</StateBlock>
        ) : rows.length === 0 ? (
          <StateBlock kind="empty">{emptyMessage(section, debounced)}</StateBlock>
        ) : (
          <ul aria-label={SECTIONS.find((s) => s.id === section)?.label} className="flex flex-col">
            {rows.map((ext) => (
              <ExtensionCard
                key={ext.id}
                ext={ext}
                busy={actions.busy[ext.id]}
                onOpen={setOpenId}
                onInstall={(id) => setInstall({ kind: "openvsx", id })}
                onAction={(id, a) => void actions.run(id, a)}
              />
            ))}
            {remote && more ? <li ref={sentinel} aria-hidden="true" className="h-1" /> : null}
          </ul>
        )}
        {remote && !search.error && !search.loading && search.more ? (
          <div className="flex items-center gap-3 py-3">
            <button type="button" disabled={search.loadingMore} onClick={search.loadMore} className={btn()}>
              {search.loadingMore ? "Loading…" : "Load more"}
            </button>
            {search.moreError ? (
              <span role="alert" className="text-status-error">
                The next page could not be read: {search.moreError}
              </span>
            ) : null}
          </div>
        ) : null}
      </Panel>

      <InstallDialog source={install} installedIds={all.map((e) => e.id)} onClose={() => setInstall(null)} onInstalled={installed.reload} />
      <DependentsDialog
        conflict={actions.conflict}
        busy={actions.conflict ? actions.busy[actions.conflict.id] !== undefined : false}
        onClose={() => actions.setConflict(null)}
        onForce={() => actions.conflict && void actions.run(actions.conflict.id, actions.conflict.action, true)}
      />
    </section>
  );
}
