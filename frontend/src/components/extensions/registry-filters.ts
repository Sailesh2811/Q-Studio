import type { RegistryEntry } from "@/lib/api/updates";

/** A registry row as the browse view reads it: `contributes` is the list of contribution kinds (may be absent on older registries). */
export type BrowseEntry = RegistryEntry & { contributes?: string[] };

export type ContributionGroup =
  | "themes"
  | "snippets"
  | "formatters"
  | "linters"
  | "commands";
export type SortKey = "name" | "publisher";

export const CONTRIBUTION_GROUPS: {
  id: ContributionGroup;
  label: string;
  kinds: string[];
}[] = [
  { id: "themes", label: "Themes", kinds: ["themes"] },
  { id: "snippets", label: "Snippets", kinds: ["snippets"] },
  { id: "formatters", label: "Formatters", kinds: ["formatters"] },
  { id: "linters", label: "Linters", kinds: ["linters"] },
  {
    id: "commands",
    label: "Commands and views",
    kinds: ["commands", "views", "panels", "menus"],
  },
];

export type RegistryFilters = {
  query: string;
  category: string | null;
  contribution: ContributionGroup | null;
  sort: SortKey;
};

export const DEFAULT_FILTERS: RegistryFilters = {
  query: "",
  category: null,
  contribution: null,
  sort: "name",
};

export type InstallState = "install" | "update" | "installed";

export const installState = (e: BrowseEntry): InstallState => {
  if (!e.installed) return "install";
  return e.latest && e.latest.version !== e.installed ? "update" : "installed";
};

export const groupsOf = (e: BrowseEntry): ContributionGroup[] => {
  const kinds = new Set(e.contributes ?? []);
  return CONTRIBUTION_GROUPS.filter((g) =>
    g.kinds.some((k) => kinds.has(k)),
  ).map((g) => g.id);
};

export const matchesQuery = (e: BrowseEntry, query: string): boolean => {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const hay = [
    e.id,
    e.displayName,
    e.publisher,
    e.description,
    ...(e.categories ?? []),
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return q.split(/\s+/).every((w) => hay.includes(w));
};

const byText = (a: string | undefined, b: string | undefined) =>
  (a ?? "").localeCompare(b ?? "", undefined, { sensitivity: "base" });

/** Apply search, category, contribution filter and sort. */
export function filterEntries(
  entries: BrowseEntry[],
  f: RegistryFilters,
): BrowseEntry[] {
  const out = entries.filter(
    (e) =>
      matchesQuery(e, f.query) &&
      (f.category === null || (e.categories ?? []).includes(f.category)) &&
      (f.contribution === null || groupsOf(e).includes(f.contribution)),
  );
  const key = (e: BrowseEntry) =>
    f.sort === "publisher" ? e.publisher : e.displayName || e.id;
  return out.sort(
    (a, b) =>
      byText(key(a), key(b)) ||
      byText(a.displayName || a.id, b.displayName || b.id) ||
      byText(a.id, b.id),
  );
}

/** Chip counts: how many entries (matching the search) carry each category / contribution group. */
export function facets(entries: BrowseEntry[], query: string) {
  const base = entries.filter((e) => matchesQuery(e, query));
  const categories = new Map<string, number>();
  for (const e of base)
    for (const c of new Set(e.categories ?? []))
      categories.set(c, (categories.get(c) ?? 0) + 1);
  const contributions = new Map<ContributionGroup, number>();
  for (const e of base)
    for (const g of groupsOf(e))
      contributions.set(g, (contributions.get(g) ?? 0) + 1);
  return {
    total: base.length,
    categories: [...categories.entries()]
      .sort((a, b) => byText(a[0], b[0]))
      .map(([name, count]) => ({ name, count })),
    contributions: CONTRIBUTION_GROUPS.map((g) => ({
      ...g,
      count: contributions.get(g.id) ?? 0,
    })),
  };
}

/** One line for the card: what the extension asks for, or that it asks for nothing. */
export function permissionSummary(e: BrowseEntry): string {
  const p = e.latest?.permissions ?? [];
  if (!p.length) return "Asks for no permissions";
  return p.length <= 3
    ? `Asks for: ${p.join(", ")}`
    : `Asks for ${p.length} permissions: ${p.slice(0, 3).join(", ")} and ${p.length - 3} more`;
}

/** Why nothing is shown, in words. */
export function emptyReason(total: number, f: RegistryFilters): string {
  if (total === 0) return "The registry lists no extensions.";
  const parts: string[] = [];
  if (f.query.trim()) parts.push(`the search "${f.query.trim()}"`);
  if (f.category) parts.push(`the category ${f.category}`);
  if (f.contribution)
    parts.push(
      `the ${CONTRIBUTION_GROUPS.find((g) => g.id === f.contribution)?.label.toLowerCase()} filter`,
    );
  return parts.length
    ? `No extension matches ${parts.join(" with ")}. Clear a filter to see more.`
    : "No extension to show.";
}
