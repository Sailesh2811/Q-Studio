import { useCallback, useEffect, useRef, useState } from "react";
import {
  type CategoryCount,
  type InstalledExt,
  categoryList,
  vsx,
} from "@/lib/api/vsx";
import {
  EMPTY_PAGES,
  type Filters,
  type Pages,
  type Section,
  appendPage,
  hasMore,
  sectionParams,
} from "./model";

/** A value that follows `value` after `ms` of quiet (the search box). */
export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

type Load<T> = { data: T | null; error: string | null; loading: boolean; reload: () => void };

function useLoad<T>(fn: (signal: AbortSignal) => Promise<T>, key: unknown[] = []): Load<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  // biome-ignore lint/correctness/useExhaustiveDependencies: `key` and `attempt` are the triggers
  useEffect(() => {
    const ctl = new AbortController();
    setLoading(true);
    setError(null);
    fnRef
      .current(ctl.signal)
      .then((d) => {
        setData(d);
        setLoading(false);
      })
      .catch((e: Error) => {
        if (e.name === "AbortError") return;
        setError(e.message);
        setLoading(false);
      });
    return () => ctl.abort();
  }, [attempt, ...key]);
  return { data, error, loading, reload: useCallback(() => setAttempt((a) => a + 1), []) };
}

export function useCategories(): Load<CategoryCount[]> {
  return useLoad(async (s) => categoryList(await vsx.categories(s)));
}

export function useInstalled(): Load<InstalledExt[]> {
  return useLoad(async (s) => (await vsx.installed(s)).extensions);
}

export type SearchState = {
  pages: Pages;
  loading: boolean;
  loadingMore: boolean;
  error: string | null;
  moreError: string | null;
  more: boolean;
  loadMore: () => void;
  reload: () => void;
};

/**
 * The remote list of a section: the first page replaces the list whenever the section or filters change
 * (an older request is aborted, so a slow reply cannot overwrite a newer one); `loadMore` asks for the page
 * after what the server already returned (its own offset and size).
 */
export function useSearch(enabled: boolean, section: Section, filters: Filters): SearchState {
  const [pages, setPages] = useState<Pages>(EMPTY_PAGES);
  const [loading, setLoading] = useState(enabled);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const ctl = useRef<AbortController | null>(null);
  const pagesRef = useRef(pages);
  pagesRef.current = pages;
  const key = JSON.stringify(sectionParams(section, filters, 0));

  // biome-ignore lint/correctness/useExhaustiveDependencies: `key` captures the query; `attempt` is Retry
  useEffect(() => {
    if (!enabled) return;
    ctl.current?.abort();
    const mine = new AbortController();
    ctl.current = mine;
    setLoading(true);
    setError(null);
    setMoreError(null);
    setPages(EMPTY_PAGES);
    // Recommended with nothing typed is the curated list (a single page); typing searches like every other tab.
    const curated = section === "recommended" && filters.query.trim() === "";
    const request = curated
      ? vsx
          .recommended(filters.category ?? undefined, mine.signal)
          .then((r) => ({ items: r.items, total: r.items.length, offset: 0 }))
      : vsx.search(sectionParams(section, filters, 0), mine.signal);
    request
      .then((r) => {
        setPages(appendPage(EMPTY_PAGES, r));
        setLoading(false);
      })
      .catch((e: Error) => {
        if (e.name === "AbortError") return;
        setError(e.message);
        setLoading(false);
      });
    return () => mine.abort();
  }, [enabled, key, attempt]);

  const loadMore = useCallback(() => {
    const cur = pagesRef.current;
    if (!hasMore(cur) || ctl.current === null) return;
    const mine = ctl.current;
    setLoadingMore(true);
    setMoreError(null);
    vsx
      .search(sectionParams(section, filters, cur.next), mine.signal)
      .then((r) => {
        if (mine.signal.aborted) return;
        setPages((p) => appendPage(p, r));
        setLoadingMore(false);
      })
      .catch((e: Error) => {
        if (e.name === "AbortError") return;
        setMoreError(e.message);
        setLoadingMore(false);
      });
  }, [section, filters]);

  return {
    pages,
    loading,
    loadingMore,
    error,
    moreError,
    more: hasMore(pages),
    loadMore,
    reload: () => setAttempt((a) => a + 1),
  };
}
