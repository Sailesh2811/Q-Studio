import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { desktop } from "@/lib/api/app-settings";
import {
  type BisectStatus,
  type Details,
  type Listing,
  type Received,
  extensions,
} from "@/lib/api/extensions";
import { VsxMarketplace } from "@/components/extensions/vsx/marketplace";
import { BundledTab } from "@/components/extensions/bundled-extensions";
import { CatalogTab } from "@/components/extensions/catalog/catalog-tab";
import { cn } from "@/lib/cn";
import { invalidateExtensions } from "@/lib/extension-host";
import { formatBytes } from "@/lib/datasets/upload";
import { type ExtensionUpdate, updates } from "@/lib/api/updates";
import {
  type BrowseEntry,
  CONTRIBUTION_GROUPS,
  type ContributionGroup,
  DEFAULT_FILTERS,
  type RegistryFilters,
  type SortKey,
  emptyReason,
  facets,
  filterEntries,
  groupsOf,
  installState,
  permissionSummary,
} from "@/components/extensions/registry-filters";
import {
  RecommendedPrompt,
  VscodeInstalledGroup,
  VscodeInstalledPane,
  isVsxKey,
  vsxIdOf,
} from "@/components/extensions/vsx/vscode-installed";
import { useInstalled } from "@/components/extensions/vsx/use-vsx-data";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";

/**
 * Extensions: what is installed, its details, and installing from a .qext file.
 *
 * Browsing a registry and its updates come with the update service (M4/M5); with no update address
 * set the Registry tab says so. Nothing here goes over the network.
 */

export type Tab = "extensions" | "installed" | "included" | "updates" | "registry" | "marketplace";
/** The browsing views the left panel can open in the middle. */
export type ExtensionsTab = Tab;

export function ExtensionsPage({
  projectId,
  initialTab,
  selected: preselected = null,
}: {
  projectId: string | null;
  /** The view to start on (the left panel opens Included, Updates, Registry and Marketplace this way). */
  initialTab?: Tab;
  /** One extension's details only (an id, or `vsx:` + id): no tabs and no list, the left panel has them. */
  selected?: string | null;
}) {
  const [listing, setListing] = useState<Listing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(preselected);
  const detailsOnly = preselected !== null;
  const [tab, setTab] = useState<Tab>(initialTab ?? (detailsOnly ? "installed" : "extensions"));
  const vscodeInstalled = useInstalled();
  const vscodeList = vscodeInstalled.data ?? [];
  const [received, setReceived] = useState<Received | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const [extUpdates, setExtUpdates] = useState<ExtensionUpdate[]>([]);
  useEffect(() => {
    updates
      .status()
      .then((st) => setExtUpdates(st.last?.extensions ?? []))
      .catch(() => {});
  }, []);
  const fromRegistry = async (id: string, version?: string) => {
    setNotice(null);
    setBusy("fetching");
    try {
      setReceived(await updates.fetch(id, version));
    } catch (e) {
      setNotice({ tone: "error", text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const reload = useCallback(async () => {
    try {
      const l = await extensions.list();
      setListing(l);
      setError(null);
      return l;
    } catch (e) {
      setError((e as Error).message);
      return null;
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const act = async (label: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(label);
    setNotice(null);
    try {
      await fn();
      setNotice({ tone: "ok", text: ok });
      await reload();
      await invalidateExtensions();
    } catch (e) {
      setNotice({ tone: "error", text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const pick = async (f: File) => {
    setNotice(null);
    setBusy("reading");
    try {
      setReceived(await extensions.receive(f));
    } catch (e) {
      setNotice({ tone: "error", text: `${f.name}: ${(e as Error).message}` });
    } finally {
      setBusy(null);
    }
  };

  const items = listing?.extensions ?? [];
  const current = items.find((e) => e.id === selected) ?? null;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex flex-wrap items-center gap-3 border-b border-divider px-6 py-3">
        <h1 className="text-[16px] font-semibold text-foreground">Extensions</h1>
        {detailsOnly ? null : (
        <div role="tablist" className="flex items-center gap-1">
          {(["extensions", "installed", "included", "updates", "registry", "marketplace"] as const).map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              onClick={() => setTab(t)}
              className={cn(
                "h-7 rounded-md px-2.5 text-[13px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                tab === t ? "bg-tab-active text-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              {t === "extensions"
                ? "Extensions"
                : t === "installed"
                ? `Installed${items.length + vscodeList.length ? ` (${items.length + vscodeList.length})` : ""}`
                : t === "included"
                  ? "Included"
                  : t === "updates"
                  ? `Updates${extUpdates.filter((u) => u.update).length ? ` (${extUpdates.filter((u) => u.update).length})` : ""}`
                  : t === "marketplace"
                    ? "Marketplace"
                    : "Registry"}
            </button>
          ))}
        </div>
        )}
        {detailsOnly ? null : (
        <div className="ml-auto flex items-center gap-2">
          <input
            ref={file}
            type="file"
            accept=".qext"
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f) void pick(f);
            }}
          />
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => file.current?.click()}
            className="h-7 rounded-md bg-foreground px-3 text-[13px] text-background hover:bg-foreground/90 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60"
          >
            Install from file…
          </button>
        </div>
        )}
      </header>

      {listing?.safe_mode ? (
        <SafeModeBar />
      ) : null}
      {notice ? (
        <p
          role={notice.tone === "error" ? "alert" : "status"}
          className={cn("border-b border-divider px-6 py-2 text-[13px]", notice.tone === "error" ? "text-status-error" : "text-foreground")}
        >
          {notice.text}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="px-6 py-3 text-[13px] text-status-error">
          The extension list could not be read: {error}
        </p>
      ) : null}
      {listing?.recovered.length ? (
        <p className="border-b border-divider px-6 py-2 text-[12px] text-muted-foreground">
          At start, an interrupted operation was cleaned up: {listing.recovered.join("; ")}.
        </p>
      ) : null}

      {tab === "extensions" ? (
        <CatalogTab onChanged={() => void reload()} />
      ) : tab === "marketplace" ? (
        <VsxMarketplace />
      ) : tab === "included" ? (
        <BundledTab />
      ) : tab === "registry" ? (
        <RegistryTab key={items.map((e) => `${e.id}@${e.version}`).join(",")} busy={busy} onGet={(id) => void fromRegistry(id)} />
      ) : tab === "updates" ? (
        <UpdatesTab rows={extUpdates} busy={busy} onUpdate={(id, v) => void fromRegistry(id, v)} />
      ) : (
        <div className="flex min-h-0 flex-1">
          {detailsOnly ? null : (
          <ul aria-label="Installed extensions" className="w-[300px] shrink-0 overflow-y-auto border-r border-divider py-2">
            {items.length === 0 && listing ? (
              <li className="px-6 py-4 text-[13px] text-muted-foreground">
                No extensions are installed. Install one from a .qext file.
              </li>
            ) : null}
            {items.map((e) => (
              <li key={e.id}>
                <button
                  type="button"
                  aria-current={selected === e.id}
                  onClick={() => setSelected(e.id)}
                  className={cn(
                    "flex w-full flex-col items-start gap-0.5 px-4 py-2 text-left focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
                    selected === e.id ? "bg-panel" : "hover:bg-panel/60",
                  )}
                >
                  <span className="flex w-full items-center gap-2 text-[13px] text-foreground">
                    <span className="truncate">{e.displayName}</span>
                    <span className="ml-auto font-mono text-[11px] text-faint">{e.version}</span>
                  </span>
                  <span className="flex flex-wrap gap-1.5 text-[11px]">
                    <Badge state={e.state} safeMode={listing?.safe_mode ?? false} project={projectId} />
                    {!e.state.signed_by ? <span className="text-status-warn">unsigned</span> : null}
                  </span>
                </button>
              </li>
            ))}
            <VscodeInstalledGroup
              items={vscodeList}
              error={vscodeInstalled.error}
              loading={vscodeInstalled.loading}
              selected={selected}
              onSelect={setSelected}
            />
          </ul>
          )}
          <div className="min-w-0 flex-1 overflow-y-auto">
            {isVsxKey(selected) ? (
              <VscodeInstalledPane
                id={vsxIdOf(selected)}
                installed={vscodeList}
                onOpen={(id) => setSelected(`vsx:${id}`)}
                onBack={() => setSelected(null)}
                onChanged={vscodeInstalled.reload}
              />
            ) : current ? (
              <DetailsPane
                key={current.id + current.version}
                id={current.id}
                listing={listing}
                projectId={projectId}
                busy={busy}
                act={act}
              />
            ) : (
              <>
                <RecommendedPrompt installed={vscodeList} onChanged={vscodeInstalled.reload} />
                <Tools listing={listing} act={act} busy={busy} reload={reload} />
              </>
            )}
          </div>
        </div>
      )}

      <InstallDialog
        received={received}
        onClose={() => setReceived(null)}
        onInstall={async (granted, downgrade) => {
          if (!received) return;
          const r = received;
          setReceived(null);
          await act(
            "install",
            () => extensions.install(r.handle, granted, downgrade),
            `${r.package.displayName} ${r.package.version} is installed. Its menus and views are available now.`,
          );
          setSelected(r.package.id);
        }}
      />
    </div>
  );
}

const CONTRIBUTION_ICON: Record<ContributionGroup, string> = { themes: "◐", snippets: "{ }", formatters: "≡", linters: "✓", commands: "⌘" };

const chipClass = (on: boolean) =>
  cn(
    "rounded-full px-2.5 py-0.5 text-[12px] ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring",
    on ? "bg-foreground text-background" : "bg-background text-foreground hover:bg-panel-raised",
  );

export function RegistryTab({ busy, onGet }: { busy: string | null; onGet: (id: string) => void }) {
  const [filters, setFilters] = useState<RegistryFilters>(DEFAULT_FILTERS);
  const [data, setData] = useState<{ off: string | null; extensions: BrowseEntry[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const searchId = useId();
  const sortId = useId();
  // The whole index is read once; search, categories and sorting are applied here so chip counts stay right.
  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` re-runs the read on Retry
  useEffect(() => {
    let live = true;
    setError(null);
    updates
      .registry("")
      .then((d) => live && setData(d))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [attempt]);
  const entries = data?.extensions ?? [];
  const fac = useMemo(() => facets(entries, filters.query), [entries, filters.query]);
  const shown = useMemo(() => filterEntries(entries, filters), [entries, filters]);
  const set = (p: Partial<RegistryFilters>) => setFilters((f) => ({ ...f, ...p }));

  if (data?.off)
    return (
      <div className="max-w-[640px] px-6 py-6 text-[13px] text-muted-foreground">
        <p className="text-foreground">Browsing and downloading extensions is off: {data.off}.</p>
        <p className="mt-1">Qaulium Studio contacts no registry. You can still install an extension from a .qext file you have.</p>
      </div>
    );
  const cleared = filters.query.trim() === "" && filters.category === null && filters.contribution === null;
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-6 py-4 text-[13px]">
      <div className="flex flex-wrap items-center gap-3">
        <label htmlFor={searchId} className="sr-only">
          Search extensions
        </label>
        <input
          id={searchId}
          type="search"
          value={filters.query}
          onChange={(e) => set({ query: e.target.value })}
          placeholder="Search name, publisher, description, category"
          className="h-8 w-[360px] max-w-full rounded-md bg-background px-2 text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
        />
        <label htmlFor={sortId} className="text-muted-foreground">
          Sort by{" "}
        </label>
        <select
          id={sortId}
          value={filters.sort}
          onChange={(e) => set({ sort: e.target.value as SortKey })}
          className="h-8 rounded-md bg-background px-2 text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
        >
          <option value="name">Name</option>
          <option value="publisher">Publisher</option>
        </select>
      </div>
      {data ? (
        <>
          <fieldset className="m-0 flex min-w-0 flex-wrap gap-1.5 border-0 p-0">
            <legend className="sr-only">Filter by category</legend>
            <button type="button" aria-pressed={filters.category === null} onClick={() => set({ category: null })} className={chipClass(filters.category === null)}>
              All ({fac.total})
            </button>
            {fac.categories.map((c) => (
              <button
                key={c.name}
                type="button"
                aria-pressed={filters.category === c.name}
                onClick={() => set({ category: filters.category === c.name ? null : c.name })}
                className={chipClass(filters.category === c.name)}
              >
                {c.name} ({c.count})
              </button>
            ))}
          </fieldset>
          <fieldset className="m-0 flex min-w-0 flex-wrap gap-1.5 border-0 p-0">
            <legend className="sr-only">Filter by what it adds</legend>
            {fac.contributions.map((g) => (
              <button
                key={g.id}
                type="button"
                aria-pressed={filters.contribution === g.id}
                disabled={g.count === 0 && filters.contribution !== g.id}
                onClick={() => set({ contribution: filters.contribution === g.id ? null : g.id })}
                className={cn(chipClass(filters.contribution === g.id), "disabled:opacity-50")}
              >
                {g.label} ({g.count})
              </button>
            ))}
          </fieldset>
        </>
      ) : null}
      <output aria-live="polite" className="text-muted-foreground">
        {data ? `${shown.length} of ${entries.length} ${entries.length === 1 ? "extension" : "extensions"} shown` : ""}
      </output>
      {error ? (
        <div role="alert" className="text-status-error">
          <p>The registry could not be read: {error}</p>
          <button type="button" onClick={() => setAttempt((n) => n + 1)} className="mt-1 rounded-md bg-background px-3 py-1 text-foreground ring-1 ring-ink/10 hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring">
            Try again
          </button>
        </div>
      ) : null}
      {!data && !error ? <p className="text-muted-foreground">Reading the registry…</p> : null}
      {data ? (
        <ul className="divide-y divide-divider rounded-lg bg-panel">
          {shown.map((e) => {
            const state = installState(e);
            const groups = groupsOf(e);
            return (
              <li key={e.id} className="flex items-start gap-4 px-4 py-3">
                <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="text-foreground">
                    {e.displayName} <span className="font-mono text-[11px] text-faint">{e.latest?.version}</span>
                  </span>
                  <span className="text-muted-foreground">{e.description}</span>
                  <span className="text-[12px] text-faint">
                    {e.publisher} · {e.latest ? formatBytes(e.latest.size) : ""} · needs Studio {e.latest?.engines}
                  </span>
                  <span className="flex flex-wrap items-center gap-1.5 pt-0.5 text-[11px]">
                    {(e.categories ?? []).map((c) => (
                      <span key={c} className="rounded bg-background px-1.5 py-0.5 text-muted-foreground ring-1 ring-ink/10">
                        {c}
                      </span>
                    ))}
                    {groups.map((g) => (
                      <span key={g} className="rounded bg-background px-1.5 py-0.5 text-foreground ring-1 ring-ink/10">
                        <span aria-hidden="true">{CONTRIBUTION_ICON[g]} </span>
                        {CONTRIBUTION_GROUPS.find((x) => x.id === g)?.label}
                      </span>
                    ))}
                  </span>
                  <span className="text-[12px] text-faint">{permissionSummary(e)}</span>
                </div>
                {state === "installed" ? (
                  <span className="text-[12px] text-faint">Installed</span>
                ) : (
                  <button
                    type="button"
                    disabled={busy !== null || !e.latest}
                    onClick={() => onGet(e.id)}
                    aria-label={`${state === "update" ? "Update" : "Install"} ${e.displayName}`}
                    className="rounded-md bg-background px-3 py-1 text-foreground ring-1 ring-ink/10 hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring disabled:opacity-60"
                  >
                    {state === "update" ? `Update to ${e.latest?.version}` : "Install…"}
                  </button>
                )}
              </li>
            );
          })}
          {!shown.length ? (
            <li className="flex flex-col items-start gap-1 px-4 py-3 text-muted-foreground">
              <span>{emptyReason(entries.length, filters)}</span>
              {!cleared ? (
                <button type="button" onClick={() => setFilters({ ...DEFAULT_FILTERS, sort: filters.sort })} className="rounded-md bg-background px-3 py-1 text-foreground ring-1 ring-ink/10 hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring">
                  Clear filters
                </button>
              ) : null}
            </li>
          ) : null}
        </ul>
      ) : null}
    </div>
  );
}

function UpdatesTab({ rows, busy, onUpdate }: { rows: ExtensionUpdate[]; busy: string | null; onUpdate: (id: string, version: string) => void }) {
  if (!rows.length)
    return (
      <p className="px-6 py-6 text-[13px] text-muted-foreground">
        No extension updates found at the last check (Settings → Updates → Check now).
      </p>
    );
  return (
    <ul className="m-6 divide-y divide-divider rounded-lg bg-panel text-[13px]">
      {rows.map((r) => (
        <li key={r.id} className="flex items-start gap-4 px-4 py-3">
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="text-foreground">
              {r.id} <span className="font-mono text-[11px] text-faint">{r.installed}{r.update ? ` → ${r.update.version}` : ""}</span>
            </span>
            {r.incompatible_with_new_studio ? (
              <span className="text-status-warn">
                Needs an update to work with the new Qaulium Studio
                {r.update_for_new_studio ? ` (version ${r.update_for_new_studio.version} does)` : "; no compatible version is published yet"}.
              </span>
            ) : null}
            {r.update?.notes ? <span className="text-muted-foreground">{r.update.notes}</span> : null}
          </div>
          {r.update ? (
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => r.update && onUpdate(r.id, r.update.version)}
              className="rounded-md bg-background px-3 py-1 text-foreground ring-1 ring-ink/10 hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring disabled:opacity-60"
            >
              Update…
            </button>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export function Badge({ state, safeMode, project }: { state: Details["state"]; safeMode: boolean; project: string | null }) {
  if (state.status === "crashed") return <span className="text-status-error">stopped after repeated failures</span>;
  if (!state.enabled) return <span className="text-faint">disabled</span>;
  if (project && state.disabled_in.includes(project)) return <span className="text-faint">off in this project</span>;
  if (safeMode) return <span className="text-faint">off (Safe Mode)</span>;
  return <span className="text-accent">on</span>;
}

function SafeModeBar() {
  const bridge = desktop();
  return (
    <div className="flex items-center gap-3 border-b border-divider bg-panel px-6 py-2 text-[13px]">
      <output className="text-foreground">Safe Mode: every extension is off for this session. Nothing was changed.</output>
      {bridge ? (
        <button
          type="button"
          onClick={() => void bridge.restart({ safeMode: false })}
          className="ml-auto text-[13px] text-foreground underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          Restart normally
        </button>
      ) : null}
    </div>
  );
}

function Tools({
  listing,
  act,
  busy,
  reload,
}: {
  listing: Listing | null;
  act: (label: string, fn: () => Promise<unknown>, ok: string) => Promise<void>;
  busy: string | null;
  reload: () => Promise<Listing | null>;
}) {
  const bridge = desktop();
  const [bisect, setBisect] = useState<BisectStatus | null>(listing?.bisect ? { done: false, ...listing.bisect } : null);
  const [devPath, setDevPath] = useState("");
  const pathId = useId();
  return (
    <div className="flex max-w-[680px] flex-col gap-6 px-6 py-6 text-[13px]">
      <section className="flex flex-col gap-2">
        <h2 className="text-[12px] font-medium text-faint">When something goes wrong</h2>
        <p className="text-muted-foreground">
          Safe Mode starts Qaulium Studio with every extension off, without changing anything installed.
        </p>
        {bridge && !listing?.safe_mode ? (
          <button
            type="button"
            onClick={() => void bridge.restart({ safeMode: true })}
            className="self-start rounded-md bg-panel px-3 py-1.5 text-foreground hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            Restart in Safe Mode
          </button>
        ) : null}
        <p className="mt-2 text-muted-foreground">
          To find which extension causes a problem, Studio turns half of them off at a time and asks whether the problem
          is still there.
        </p>
        {bisect && !bisect.done ? (
          <div className="flex flex-col gap-2 rounded-lg bg-panel px-4 py-3">
            <output className="block text-foreground">
              Off now: {bisect.off.join(", ")}. Try what went wrong. Is the problem gone?
            </output>
            <div className="flex gap-2">
              {[true, false].map((good) => (
                <button
                  key={String(good)}
                  type="button"
                  disabled={busy !== null}
                  onClick={async () => {
                    const next = await extensions.bisect.answer(good);
                    setBisect(next);
                    await invalidateExtensions();
                    await reload();
                  }}
                  className="rounded-md bg-background px-3 py-1 text-foreground ring-1 ring-ink/10 hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring"
                >
                  {good ? "Yes, it is gone" : "No, it is still there"}
                </button>
              ))}
              <button
                type="button"
                onClick={async () => {
                  setBisect(await extensions.bisect.stop());
                  await invalidateExtensions();
                }}
                className="ml-auto text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                Stop and turn everything back on
              </button>
            </div>
          </div>
        ) : (
          <>
            {bisect?.done && "culprit" in bisect && bisect.culprit ? (
              <output className="block text-foreground">
                Found it: {bisect.culprit}. Everything is back on; you can disable or remove it.
              </output>
            ) : null}
            <button
              type="button"
              disabled={busy !== null || !listing?.extensions.length || listing.safe_mode}
              onClick={() => void act("bisect", async () => setBisect(await extensions.bisect.start()), "Half of the extensions are off now.")}
              className="self-start rounded-md bg-panel px-3 py-1.5 text-foreground hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60"
            >
              Find a problem extension
            </button>
          </>
        )}
      </section>
      <section className="flex flex-col gap-2">
        <h2 className="text-[12px] font-medium text-faint">Developer mode</h2>
        {listing?.developer_mode ? (
          <>
            <label htmlFor={pathId} className="text-muted-foreground">
              Load an extension from a folder (unsigned; it reloads when its files change):
            </label>
            <div className="flex gap-2">
              <input
                id={pathId}
                value={devPath}
                onChange={(e) => setDevPath(e.target.value)}
                placeholder="/path/to/my-extension"
                spellCheck={false}
                className="h-8 min-w-0 flex-1 rounded-md bg-background px-2 font-mono text-[12px] text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
              />
              <button
                type="button"
                disabled={!devPath.trim() || busy !== null}
                onClick={() =>
                  void act(
                    "dev",
                    async () => {
                      // Developer mode: the folder's declared permissions are granted by loading it.
                      const r = await extensions.loadUnpacked(devPath.trim(), []).catch(async (e: Error) => {
                        const m = /not granted: (.+)$/.exec(e.message);
                        if (!m) throw e;
                        return extensions.loadUnpacked(devPath.trim(), m[1].split(", "));
                      });
                      return r;
                    },
                    "Loaded from the folder. It runs under the developer-mode banner.",
                  )
                }
                className="rounded-md bg-panel px-3 text-foreground hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60"
              >
                Load
              </button>
            </div>
          </>
        ) : (
          <p className="text-muted-foreground">Off. Turn it on in Settings → Extensions to load extensions from a folder while building one.</p>
        )}
      </section>
    </div>
  );
}

function DetailsPane({
  id,
  listing,
  projectId,
  busy,
  act,
}: {
  id: string;
  listing: Listing | null;
  projectId: string | null;
  busy: string | null;
  act: (label: string, fn: () => Promise<unknown>, ok: string) => Promise<void>;
}) {
  const [d, setD] = useState<Details | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  const [section, setSection] = useState<"readme" | "changelog" | "contributions" | "permissions">("readme");
  useEffect(() => {
    extensions
      .details(id)
      .then(setD)
      .catch((e: Error) => setErr(e.message));
  }, [id]);
  if (err) return <p className="p-6 text-[13px] text-status-error">{err}</p>;
  if (!d) return <p className="p-6 text-[13px] text-muted-foreground">Reading…</p>;
  const s = d.state;
  const offHere = projectId ? s.disabled_in.includes(projectId) : false;
  const report = [
    `Extension: ${d.id} ${d.version} (${s.source}${s.signed_by ? `, signed ${s.signed_by}` : ", unsigned"})`,
    `Status: ${s.status}${s.problem ? ` — ${s.problem}` : ""}`,
    `Studio: ${d.engines?.["qaulium-studio"] ? `needs ${d.engines["qaulium-studio"]}` : ""}`,
  ].join("\n");
  const btn =
    "rounded-md bg-panel px-3 py-1.5 text-[13px] text-foreground hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60";
  return (
    <article className="flex flex-col gap-4 px-6 py-5" aria-labelledby="ext-title">
      <header className="flex flex-col gap-1">
        <h2 id="ext-title" className="text-[16px] font-semibold text-foreground">
          {d.displayName} <span className="font-mono text-[12px] font-normal text-faint">{d.version}</span>
        </h2>
        <p className="text-[13px] text-muted-foreground">
          {d.id} · {d.publisher}
          {s.source === "dev" ? ` · loaded from ${s.dev_path} (developer mode)` : ""}
        </p>
        {d.description ? <p className="text-[13px] text-foreground">{d.description}</p> : null}
        {s.status === "crashed" ? (
          <div role="alert" className="mt-1 rounded-md bg-panel px-3 py-2 text-[13px]">
            <p className="text-status-error">Stopped: {s.problem}</p>
            <div className="mt-2 flex gap-2">
              <button type="button" className={btn} onClick={() => void act("disable", () => extensions.disable(d.id), `${d.displayName} is disabled.`)}>
                Disable it
              </button>
              <button type="button" className={btn} onClick={() => void act("enable", () => extensions.enable(d.id), `${d.displayName} will be started again on its next use.`)}>
                Try again
              </button>
              <button
                type="button"
                className={btn}
                onClick={() => void navigator.clipboard?.writeText(report).catch(() => {})}
                title="Copies a short report for the extension's publisher (nothing is sent anywhere)"
              >
                Copy a report
              </button>
            </div>
          </div>
        ) : null}
      </header>
      <div className="flex flex-wrap gap-2">
        {s.enabled ? (
          <button type="button" className={btn} disabled={busy !== null} onClick={() => void act("disable", () => extensions.disable(d.id), `${d.displayName} is disabled.`)}>
            Disable
          </button>
        ) : (
          <button type="button" className={btn} disabled={busy !== null} onClick={() => void act("enable", () => extensions.enable(d.id), `${d.displayName} is enabled.`)}>
            Enable
          </button>
        )}
        {projectId && s.enabled ? (
          <button
            type="button"
            className={btn}
            disabled={busy !== null}
            onClick={() =>
              void act(
                "project",
                () => (offHere ? extensions.enable(d.id, projectId) : extensions.disable(d.id, projectId)),
                offHere ? "On in this project again." : "Off in this project; still on in the others.",
              )
            }
          >
            {offHere ? "Turn on in this project" : "Turn off in this project"}
          </button>
        ) : null}
        {s.previous ? (
          <button type="button" className={btn} disabled={busy !== null} onClick={() => void act("rollback", () => extensions.rollback(d.id), `Back to ${s.previous}.`)}>
            Roll back to {s.previous}
          </button>
        ) : null}
        <button type="button" className={btn} disabled={busy !== null} onClick={() => setRemoving(true)}>
          Remove…
        </button>
      </div>
      <dl className="grid grid-cols-[10rem_1fr] gap-x-4 gap-y-1 text-[13px]">
        <dt className="text-muted-foreground">Works with</dt>
        <dd className="text-foreground">
          Qaulium Studio {d.engines?.["qaulium-studio"]}
          {d.engines?.["qaulium-sdk"] ? `, SDK ${d.engines["qaulium-sdk"]}` : ""}
        </dd>
        <dt className="text-muted-foreground">Signature</dt>
        <dd className="text-foreground">{s.signed_by ? `signed (key ${s.signed_by})` : "unsigned (developer mode only)"}</dd>
        <dt className="text-muted-foreground">Versions kept</dt>
        <dd className="font-mono text-[12px] text-foreground">{d.versions_on_disk.join(", ") || "—"}</dd>
        <dt className="text-muted-foreground">Updates</dt>
        <dd>
          <label className="sr-only" htmlFor={`au-${d.id}`}>
            Updates for this extension
          </label>
          <select
            id={`au-${d.id}`}
            value={s.auto_update ?? ""}
            onChange={(e) => void act("auto", () => extensions.autoUpdate(d.id, (e.target.value || null) as "notify" | "install" | null), "Saved.")}
            className="h-7 rounded bg-background px-1.5 text-[13px] text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring"
          >
            <option value="">As in Settings</option>
            <option value="notify">Tell me</option>
            <option value="install">Install by themselves (no new permissions)</option>
          </select>
        </dd>
        <dt className="text-muted-foreground">Service process</dt>
        <dd className="text-foreground">{d.python ? (d.running ? "running" : "starts on first use") : "none (views only)"}</dd>
      </dl>
      <div role="tablist" className="flex gap-1 border-b border-divider">
        {(["readme", "changelog", "permissions", "contributions"] as const).map((t) => (
          <button
            key={t}
            type="button"
            role="tab"
            aria-selected={section === t}
            onClick={() => setSection(t)}
            className={cn(
              "-mb-px border-b-2 px-2 pb-1.5 text-[13px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              section === t ? "border-accent text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {{ readme: "README", changelog: "Changelog", permissions: "Permissions", contributions: "Contributions" }[t]}
          </button>
        ))}
      </div>
      <div role="tabpanel" className="text-[13px]">
        {section === "readme" || section === "changelog" ? (
          <pre className="whitespace-pre-wrap font-sans text-[13px] leading-relaxed text-foreground">
            {(section === "readme" ? d.readme : d.changelog) ?? `This extension has no ${section === "readme" ? "README" : "changelog"}.`}
          </pre>
        ) : section === "permissions" ? (
          d.permissions.length ? (
            <ul className="flex flex-col gap-1">
              {d.permissions.map((p) => (
                <li key={p.name}>
                  <span className="text-foreground">{p.meaning}</span> <code className="font-mono text-[11px] text-faint">{p.name}</code>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground">It asks for no permissions.</p>
          )
        ) : (
          <div className="flex flex-col gap-3">
            {Object.entries(d.contributes).map(([kind, ids]) => (
              <div key={kind}>
                <h3 className="text-[12px] font-medium text-muted-foreground">
                  {kind}
                  {d.kinds[kind] === "declared" ? " (declared; this version of Qaulium Studio does not use this kind yet)" : ""}
                </h3>
                <p className="font-mono text-[12px] text-foreground">{ids.filter(Boolean).join(", ")}</p>
              </div>
            ))}
            {d.rejected.length ? (
              <div>
                <h3 className="text-[12px] font-medium text-status-warn">Refused, the rest still works</h3>
                <ul>
                  {d.rejected.map((r, i) => (
                    // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list
                    <li key={i} className="text-[12px] text-muted-foreground">
                      {r.item}: {r.reason}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {d.warnings.length ? <p className="text-[12px] text-muted-foreground">Ignored: {d.warnings.join("; ")}</p> : null}
          </div>
        )}
      </div>
      <RemoveDialog
        open={removing}
        name={d.displayName}
        onClose={() => setRemoving(false)}
        onRemove={(removeData) => {
          setRemoving(false);
          void act("remove", () => extensions.remove(d.id, removeData), `${d.displayName} is removed${removeData ? " with its data" : "; its data is kept"}.`);
        }}
      />
      {listing?.safe_mode ? <p className="text-[12px] text-faint">Safe Mode: changes take effect when you restart normally.</p> : null}
    </article>
  );
}

function RemoveDialog({ open, name, onClose, onRemove }: { open: boolean; name: string; onClose: () => void; onRemove: (data: boolean) => void }) {
  const [data, setData] = useState(false);
  const id = useId();
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="h-fit w-[min(440px,92vw)] gap-3 p-5">
        <DialogTitle className="text-[15px] font-semibold">Remove {name}?</DialogTitle>
        <DialogDescription className="text-[13px] text-muted-foreground">
          Its menus, commands and views go away now. Its data (settings it saved, files it kept) stays unless you choose
          otherwise.
        </DialogDescription>
        <label htmlFor={id} className="flex items-center gap-2 text-[13px] text-foreground">
          <input id={id} type="checkbox" checked={data} onChange={(e) => setData(e.target.checked)} />
          Also remove its data
        </label>
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className="rounded-md px-3 py-1.5 text-[13px] text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring">
            Cancel
          </button>
          <button
            type="button"
            onClick={() => onRemove(data)}
            className="rounded-md bg-foreground px-3 py-1.5 text-[13px] text-background hover:bg-foreground/90 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            Remove
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function InstallDialog({
  received,
  onClose,
  onInstall,
}: {
  received: Received | null;
  onClose: () => void;
  onInstall: (granted: string[], downgrade: boolean) => void;
}) {
  const p = received?.package;
  const plan = received?.plan;
  const verb = plan?.action === "update" ? "Update" : plan?.action === "downgrade" ? "Downgrade" : "Install";
  return (
    <Dialog open={received !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="h-fit max-h-[86vh] w-[min(560px,94vw)] gap-3 overflow-y-auto p-5">
        {p && plan ? (
          <>
            <DialogTitle className="text-[15px] font-semibold">
              {verb} {p.displayName} {p.version}?
            </DialogTitle>
            <DialogDescription className="text-[13px] text-muted-foreground">
              {p.id} · {p.publisher} · {formatBytes(p.size)}
              {plan.from ? ` · now ${plan.from}` : ""}
            </DialogDescription>
            <p className={cn("text-[13px]", p.signed_by ? "text-foreground" : "text-status-warn")}>
              {p.signed_by ? `Signed by a trusted key (${p.signed_by.key_id}).` : `Not verified: ${p.signature_problem}.`}
            </p>
            {plan.blockers.length ? (
              <div role="alert" className="rounded-md bg-panel px-3 py-2 text-[13px]">
                <p className="text-status-error">It cannot be installed:</p>
                <ul className="list-disc pl-5 text-foreground">
                  {plan.blockers.map((b) => (
                    <li key={b}>{b}</li>
                  ))}
                </ul>
              </div>
            ) : null}
            <div className="flex flex-col gap-1">
              <h3 className="text-[12px] font-medium text-faint">It will be able to</h3>
              {p.permissions.length ? (
                <ul className="flex flex-col gap-0.5 text-[13px]">
                  {p.permissions.map((perm) => (
                    <li key={perm.name} className="text-foreground">
                      {perm.meaning}
                      {plan.new_permissions.includes(perm.name) && plan.from ? <span className="text-status-warn"> (new)</span> : null}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-[13px] text-muted-foreground">It asks for no permissions.</p>
              )}
              <p className="text-[12px] text-muted-foreground">
                Its code runs on this computer as you. Permissions limit what it may ask Qaulium Studio to do; they are not a
                sandbox for its own code.
              </p>
            </div>
            {p.rejected.length ? (
              <p className="text-[12px] text-status-warn">
                {p.rejected.length} of its contributions are refused (wrong or for another version); the rest works.
              </p>
            ) : null}
            {received?.readme ? (
              <details className="text-[13px]">
                <summary className="cursor-default text-muted-foreground">README</summary>
                <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap font-sans text-foreground">{received.readme}</pre>
              </details>
            ) : null}
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={onClose} className="rounded-md px-3 py-1.5 text-[13px] text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring">
                Cancel
              </button>
              <button
                type="button"
                disabled={plan.blockers.length > 0 || plan.action === "reinstall"}
                onClick={() => onInstall(plan.permissions, plan.action === "downgrade")}
                className="rounded-md bg-foreground px-3 py-1.5 text-[13px] text-background hover:bg-foreground/90 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50"
              >
                {plan.action === "reinstall" ? "Already installed" : `${verb} and allow`}
              </button>
            </div>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
