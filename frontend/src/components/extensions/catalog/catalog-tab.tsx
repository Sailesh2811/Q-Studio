import { field, StateBlock } from "@/components/extensions/vsx/ui";
import {
  type CatalogEntry,
  type CatalogListing,
  type CatalogQuery,
  type CatalogSection,
  type CatalogSort,
  extensions,
} from "@/lib/api/extensions";
import { cn } from "@/lib/cn";
import { useCallback, useEffect, useId, useState } from "react";
import { SECTIONS, SORTS, STATE_LABEL, explainCatalogError, sortNote, stat, stateOf } from "./format";
import { CatalogDetail } from "./catalog-detail";

/**
 * Extensions → Extensions: the marketplace for Qaulium's own extensions. Search, category and language
 * filters, sorting and the sections are answered by the backend from the real catalog; the category counts
 * are computed there from the catalog's entries, so they always match what a filter would show.
 */

const DEFAULT: CatalogQuery = { q: "", category: null, language: null, publisher: null, sort: "relevance", section: "all" };

export function CatalogTab({ onChanged }: { onChanged: () => void }) {
  const [query, setQuery] = useState<CatalogQuery>(DEFAULT);
  const [data, setData] = useState<CatalogListing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const searchId = useId();
  const sortId = useId();
  const langId = useId();
  const pubId = useId();

  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` re-runs the read on Retry and after a change
  useEffect(() => {
    let live = true;
    const t = setTimeout(
      () => {
        extensions
          .catalog(query)
          .then((d) => {
            if (live) {
              setData(d);
              setError(null);
            }
          })
          .catch((e: Error) => live && setError(explainCatalogError(e.message)));
      },
      query.q ? 150 : 0,
    );
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [query, attempt]);

  const refresh = useCallback(() => {
    setAttempt((n) => n + 1);
    onChanged();
  }, [onChanged]);
  // Retry asks the server to register, rebuild and validate the catalog again, then reads it.
  const retry = async () => {
    // A refusal is not lost: the read that follows reports the same failure. An older server has no refresh route.
    await extensions.refreshCatalog().catch(() => undefined);
    setAttempt((n) => n + 1);
  };
  const set = (p: Partial<CatalogQuery>) => setQuery((q) => ({ ...q, ...p }));

  if (selected)
    return <CatalogDetail id={selected} onBack={() => setSelected(null)} onChanged={refresh} />;

  const note = data ? sortNote(query.sort, data.downloads_available, data.ratings_available) : null;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-end gap-3 border-b border-divider px-6 py-3">
        <div className="flex min-w-[260px] flex-1 flex-col gap-1">
          <label htmlFor={searchId} className="text-[12px] text-muted-foreground">
            Search by name, publisher, category or what it does
          </label>
          <input
            id={searchId}
            type="search"
            value={query.q}
            onChange={(e) => set({ q: e.target.value })}
            placeholder="Search Qaulium extensions"
            className={field}
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={langId} className="text-[12px] text-muted-foreground">
            Language
          </label>
          <select id={langId} value={query.language ?? ""} onChange={(e) => set({ language: e.target.value || null })} className={field}>
            <option value="">Any language</option>
            {(data?.facets.languages ?? []).map((l) => (
              <option key={l.name} value={l.name}>
                {l.name} ({l.count})
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={pubId} className="text-[12px] text-muted-foreground">
            Publisher
          </label>
          <select id={pubId} value={query.publisher ?? ""} onChange={(e) => set({ publisher: e.target.value || null })} className={field}>
            <option value="">Any publisher</option>
            {(data?.facets.publishers ?? []).map((p) => (
              <option key={p.name} value={p.name}>
                {p.name} ({p.count})
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={sortId} className="text-[12px] text-muted-foreground">
            Sort by
          </label>
          <select id={sortId} value={query.sort} onChange={(e) => set({ sort: e.target.value as CatalogSort })} className={field}>
            {SORTS.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="flex min-h-0 flex-1">
        <nav aria-label="Browse" className="w-[220px] shrink-0 overflow-y-auto border-r border-divider px-3 py-3 text-[13px]">
          <ul aria-label="Sections" className="flex flex-col gap-0.5">
            {SECTIONS.map((s) => (
              <li key={s.id}>
                <SectionButton
                  label={s.label}
                  count={data ? (data.sections[s.id as keyof CatalogListing["sections"]] ?? null) : null}
                  on={query.section === s.id}
                  onClick={() => set({ section: s.id as CatalogSection })}
                />
              </li>
            ))}
          </ul>
          <h2 className="mb-1 mt-4 px-2 text-[11px] font-semibold uppercase tracking-wide text-faint">Categories</h2>
          <ul aria-label="Categories" className="flex flex-col gap-0.5">
            <li>
              <SectionButton label="All categories" count={data?.sections.all ?? null} on={query.category === null} onClick={() => set({ category: null })} />
            </li>
            {(data?.facets.categories ?? []).map((c) => (
              <li key={c.name}>
                <SectionButton
                  label={c.name}
                  count={c.count}
                  on={query.category === c.name}
                  onClick={() => set({ category: query.category === c.name ? null : c.name })}
                />
              </li>
            ))}
          </ul>
        </nav>

        <div className="min-w-0 flex-1 overflow-y-auto px-6 py-3">
          {note ? <p className="mb-2 text-[12px] text-muted-foreground">{note}</p> : null}
          {error ? (
            <StateBlock kind="error" onRetry={() => void retry()}>
              The catalog could not be read: {error}
            </StateBlock>
          ) : !data ? (
            <StateBlock kind="loading">Reading the catalog…</StateBlock>
          ) : data.entries.length === 0 ? (
            <StateBlock kind="empty">
              {data.reason ?? emptyText(query, data.total)}
              {query.q || query.category || query.language || query.publisher || query.section !== "all" ? (
                <>
                  {" "}
                  <button type="button" className="underline" onClick={() => setQuery(DEFAULT)}>
                    Clear filters
                  </button>
                </>
              ) : null}
            </StateBlock>
          ) : (
            <ul aria-label="Extensions" className="flex flex-col gap-2">
              {data.entries.map((e) => (
                <li key={e.id}>
                  <Card entry={e} onOpen={() => setSelected(e.id)} />
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}

function emptyText(q: CatalogQuery, total: number): string {
  if (total === 0) return "This Studio has no extensions to list.";
  if (q.section === "installed") return "No extension is installed yet.";
  if (q.section === "disabled") return "No installed extension is disabled.";
  return "No extension matches. Try fewer words, or another category.";
}

function SectionButton({ label, count, on, onClick }: { label: string; count: number | null; on: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "flex w-full items-center justify-between rounded-md px-2 py-1 text-left focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        on ? "bg-tab-active text-foreground" : "text-muted-foreground hover:bg-panel hover:text-foreground",
        count === 0 && !on ? "opacity-60" : "",
      )}
    >
      <span className="truncate">{label}</span>
      {count !== null ? <span className="ml-2 font-mono text-[11px] text-faint">{count}</span> : null}
    </button>
  );
}

function Card({ entry: e, onOpen }: { entry: CatalogEntry; onOpen: () => void }) {
  const st = stateOf(e);
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={`${e.name}, ${STATE_LABEL[st]}`}
      className="flex w-full items-start gap-3 rounded-lg bg-panel px-4 py-3 text-left ring-1 ring-ink/[0.06] hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring"
    >
      <span aria-hidden="true" className="flex h-12 w-12 shrink-0 items-center justify-center rounded-md bg-background font-mono text-[13px] font-semibold text-accent ring-1 ring-ink/10">
        {initials(e.name)}
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-1">
        <span className="flex flex-wrap items-baseline gap-x-2 text-[14px] text-foreground">
          <span className="font-semibold">{e.name}</span>
          <span className="font-mono text-[11px] text-faint">{e.version}</span>
          <span className="text-[12px] text-muted-foreground">{e.publisher ?? "unknown publisher"}</span>
        </span>
        <span className="text-[13px] text-muted-foreground">{e.description}</span>
        <span className="flex flex-wrap items-center gap-1.5 text-[11px]">
          {e.categories.map((c) => (
            <span key={c} className="rounded-full px-2 py-0.5 ring-1 ring-ink/10 text-muted-foreground">
              {c}
            </span>
          ))}
          <span className="text-faint">{stat(e.downloads, "downloads")}</span>
          <span className="text-faint">{e.rating === null ? "rating: not available" : `${e.rating.toFixed(1)} (${e.reviews ?? 0} reviews)`}</span>
          <span className="text-faint">{e.engines?.["qaulium-studio"] ? `works with Studio ${e.engines["qaulium-studio"]}` : ""}</span>
        </span>
      </span>
      <span
        className={cn(
          "shrink-0 rounded-full px-2 py-0.5 text-[11px] ring-1",
          st === "installed" ? "text-status-ok ring-status-ok/40" : st === "update" || st === "disabled" ? "text-status-warn ring-status-warn/40" : st === "crashed" ? "text-status-error ring-status-error/40" : "text-muted-foreground ring-ink/10",
        )}
      >
        {STATE_LABEL[st]}
      </span>
    </button>
  );
}

function initials(name: string): string {
  const words = name.replace(/^Qaulium\s+/i, "").replace(/^Quantum\s+/i, "").split(/\s+/);
  return words
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");
}

