import {
  type CategoryCount,
  type CompatStatus,
  type ContribItem,
  type ExtDetails,
  type ExtSummary,
  type HostStatus,
  type InstalledExt,
  type SearchParams,
  type SearchSort,
  type VsxContributions,
  depIds,
} from "@/lib/api/vsx";

/** Pure logic of the Marketplace: sections, filtering, pagination, consent, compatibility, diagnostics. */

export type Section =
  | "browse"
  | "recommended"
  | "popular"
  | "recent"
  | "installed"
  | "disabled"
  | "builtin";

export const SECTIONS: { id: Section; label: string }[] = [
  { id: "browse", label: "Browse" },
  { id: "recommended", label: "Recommended" },
  { id: "popular", label: "Popular" },
  { id: "recent", label: "Recently updated" },
  { id: "installed", label: "Installed" },
  { id: "disabled", label: "Disabled" },
  { id: "builtin", label: "Built-in" },
];

export const SORTS: { id: SearchSort; label: string }[] = [
  { id: "relevance", label: "Relevance" },
  { id: "downloads", label: "Most popular" },
  { id: "updated", label: "Recently updated" },
  { id: "rating", label: "Rating" },
];

export const PAGE_SIZE = 20;

export const isRemoteSection = (s: Section) =>
  s === "browse" || s === "recommended" || s === "popular" || s === "recent";

export type Filters = {
  query: string;
  category: string | null;
  language: string;
  sort: SearchSort;
};

export const DEFAULT_FILTERS: Filters = {
  query: "",
  category: null,
  language: "",
  sort: "relevance",
};

/**
 * The /search parameters of a remote section. Browse uses the person's filters and sort; Recommended is the
 * server's relevance order (rating when nothing is typed is not assumed); Popular and Recently updated fix the sort.
 */
export function sectionParams(
  section: Section,
  f: Filters,
  offset: number,
  size = PAGE_SIZE,
): SearchParams {
  const sort: SearchSort =
    section === "popular"
      ? "downloads"
      : section === "recent"
        ? "updated"
        : section === "recommended"
          ? "rating"
          : f.sort;
  return {
    q: f.query,
    category: f.category ?? undefined,
    language: f.language.trim() || undefined,
    sort,
    offset,
    size,
  };
}

export type Pages = {
  items: ExtSummary[];
  total: number;
  /** The offset the next request asks for (the server's offset plus what it returned). */
  next: number;
};

export const EMPTY_PAGES: Pages = { items: [], total: 0, next: 0 };

/** Append a page; ids already shown are skipped (the index can shift between requests). */
export function appendPage(
  pages: Pages,
  page: { total: number; offset: number; items: ExtSummary[] },
): Pages {
  const seen = new Set(pages.items.map((i) => i.id.toLowerCase()));
  const fresh = page.items.filter((i) => !seen.has(i.id.toLowerCase()));
  return {
    items: [...pages.items, ...fresh],
    total: page.total,
    next: page.offset + page.items.length,
  };
}

export const hasMore = (p: Pages) => p.next < p.total && p.items.length > 0;

/** Installed-tab filtering: done in the browser over /installed. */
export function filterInstalled(
  all: InstalledExt[],
  section: "installed" | "disabled" | "builtin",
  query: string,
  category: string | null,
): InstalledExt[] {
  const q = query.trim().toLowerCase();
  return all
    .filter((e) =>
      section === "builtin"
        ? e.builtin
        : section === "disabled"
          ? !e.builtin && !e.enabled
          : !e.builtin,
    )
    .filter((e) => (category ? e.studioCategories?.includes(category) : true))
    .filter(
      (e) =>
        !q ||
        [e.id, e.displayName, e.description, e.publisher, ...(e.tags ?? [])]
          .filter(Boolean)
          .some((s) => (s as string).toLowerCase().includes(q)),
    );
}

export function sectionCounts(all: InstalledExt[]) {
  return {
    installed: all.filter((e) => !e.builtin).length,
    disabled: all.filter((e) => !e.builtin && !e.enabled).length,
    builtin: all.filter((e) => e.builtin).length,
  };
}

/** Why a list is empty, in words (never a bare "nothing"). */
export function emptyMessage(section: Section, f: Filters): string {
  const filtered = f.query.trim() || f.category || f.language.trim();
  if (section === "installed")
    return filtered
      ? "No installed extension matches these filters. Clear them to see everything installed."
      : "No extensions are installed yet. Open Browse to find one, or import a .vsix file.";
  if (section === "disabled") return "No extension is disabled.";
  if (section === "builtin") return "No built-in extensions.";
  return filtered
    ? "No extension matches these filters. Try a shorter search or clear the category."
    : "The marketplace returned no extensions.";
}

export function compatLabel(s: CompatStatus): string {
  return {
    supported: "Compatible",
    partial: "Partly compatible",
    unsupported: "Not supported",
    unknown: "Compatibility unknown",
  }[s];
}

/** Compact counts: 1250 -> "1.3K", 2_400_000 -> "2.4M". */
export function formatCount(n: number): string {
  if (!Number.isFinite(n) || n < 0) return "0";
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(n >= 1e4 ? 0 : 1)}K`;
  return String(Math.floor(n));
}

/** Compare versions "1.2.3[-pre]": negative, 0 or positive. Numeric parts first, then a release beats a pre-release. */
export function compareVersions(a: string, b: string): number {
  const split = (v: string) => {
    const [core, pre] = v.replace(/^v/, "").split("-", 2);
    return { nums: core.split(".").map((x) => Number.parseInt(x, 10) || 0), pre };
  };
  const x = split(a);
  const y = split(b);
  for (let i = 0; i < Math.max(x.nums.length, y.nums.length); i++) {
    const d = (x.nums[i] ?? 0) - (y.nums[i] ?? 0);
    if (d !== 0) return d;
  }
  if (x.pre === y.pre) return 0;
  if (!x.pre) return 1;
  if (!y.pre) return -1;
  return x.pre < y.pre ? -1 : 1;
}

export type InstallState =
  | "available"
  | "installed"
  | "disabled"
  | "update"
  | "builtin";

export function installState(e: ExtSummary): InstallState {
  if (e.builtin) return "builtin";
  if (!e.installed) return "available";
  if (!e.enabled) return "disabled";
  if (e.installedVersion && compareVersions(e.version, e.installedVersion) > 0)
    return "update";
  return "installed";
}

// ---- consent ----

export type PermissionInfo = { id: string; title: string; meaning: string };

const PERMISSIONS: Record<string, PermissionInfo> = {
  network: {
    id: "network",
    title: "Network access",
    meaning:
      "It can connect to servers on the internet, so it can send data from your machine, for example your code, to others.",
  },
  process: {
    id: "process",
    title: "Run programs",
    meaning:
      "It can start other programs on your computer (compilers, language servers, scripts) with the same rights as Qaulium Studio.",
  },
  "workspace.write": {
    id: "workspace.write",
    title: "Change files in the workspace",
    meaning:
      "It can create, edit and delete files in the open project folder, not only read them.",
  },
  "workspace.read": {
    id: "workspace.read",
    title: "Read files in the workspace",
    meaning: "It can read every file in the open project folder.",
  },
};

/** What a package gets when the server does not list its permissions: all of them, so nothing is hidden. */
/** What identifies a category chip: the server's `id`, else its `name` (the reply has always carried the name). */
export const categoryKey = (c: { id?: string; name?: string }): string => c.id ?? c.name ?? "";

export const ALL_PERMISSIONS = [
  "workspace.write",
  "network",
  "process",
];

export function describePermission(id: string): PermissionInfo {
  return (
    PERMISSIONS[id] ?? {
      id,
      title: id,
      meaning: "A permission this version of Studio has no description for. Grant it only if you trust the publisher.",
    }
  );
}

/** The permissions to ask the person to grant: the server's list, else every one (see ALL_PERMISSIONS). */
export function requiredPermissions(d: Pick<ExtDetails, "permissions">): {
  permissions: string[];
  listedByServer: boolean;
} {
  return Array.isArray(d.permissions)
    ? { permissions: [...new Set(d.permissions)], listedByServer: true }
    : { permissions: ALL_PERMISSIONS, listedByServer: false };
}

export type ConsentWarning = { id: string; text: string };

/**
 * Warnings shown before an install. The "unsigned third-party package" one always applies: Studio does not
 * verify a publisher signature on Open VSX or .vsix packages.
 */
export function consentWarnings(
  d: { compat?: ExtDetails["compat"] },
  permissions: string[],
): ConsentWarning[] {
  const w: ConsentWarning[] = [
    {
      id: "unsigned",
      text: "Unsigned third-party package: Qaulium Studio cannot verify who made it, and it runs code on this computer. Install only what you trust.",
    },
  ];
  if (d.compat?.status === "unsupported")
    w.push({
      id: "unsupported",
      text: "This extension is marked as not supported by this Studio version; most of it will not work.",
    });
  else if (d.compat?.status === "partial")
    w.push({
      id: "partial",
      text: "This extension is only partly supported by this Studio version; some features will not work.",
    });
  if (permissions.includes("network") && permissions.includes("process"))
    w.push({
      id: "exfil",
      text: "With network access and the right to run programs together, a malicious extension could send your files out.",
    });
  return w;
}

export type DependencyPlan = {
  alsoInstall: string[];
  alreadyInstalled: string[];
  fromPack: string[];
};

/** What an install adds besides the extension itself: dependencies and pack members not installed yet. */
export function dependencyPlan(
  d: Pick<ExtDetails, "dependencies" | "extensionPack">,
  installedIds: Iterable<string>,
): DependencyPlan {
  const have = new Set([...installedIds].map((i) => i.toLowerCase()));
  const deps = depIds(d.dependencies);
  const pack = depIds(d.extensionPack);
  const seen = new Set<string>();
  const all = [...deps, ...pack].filter((i) => {
    const k = i.toLowerCase();
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
  return {
    alsoInstall: all.filter((i) => !have.has(i.toLowerCase())),
    alreadyInstalled: all.filter((i) => have.has(i.toLowerCase())),
    fromPack: pack,
  };
}

// ---- compatibility: what Studio can show ----

/** Contribution kinds this Studio acts on (bridges in lib/vsx-bridge.ts). */
export const DISPLAYED_KINDS: ReadonlySet<string> = new Set([
  "commands",
  "keybindings",
  "statusBar",
  "themes",
  "snippets",
  "configuration",
]);

export const KIND_LABEL: Record<string, string> = {
  commands: "Commands (command palette)",
  menus: "Menus",
  keybindings: "Keybindings",
  languages: "Language definitions",
  grammars: "Syntax grammars",
  themes: "Colour themes",
  iconThemes: "Icon themes",
  snippets: "Snippets",
  configuration: "Settings",
  views: "Views",
  viewContainers: "View containers (sidebar panels)",
  statusBar: "Status bar items",
  debuggers: "Debuggers",
  taskDefinitions: "Task definitions",
  problemMatchers: "Problem matchers",
  customEditors: "Custom editors",
  webviews: "Webviews",
  walkthroughs: "Walkthroughs",
};

export type KindCount = { kind: string; count: number; displayed: boolean };

/** Kinds -> counts from ExtDetails.contributes (a list of kinds, or kind -> count / items). */
export function contributionCounts(
  contributes: ExtDetails["contributes"] | undefined,
): KindCount[] {
  const out: KindCount[] = [];
  if (Array.isArray(contributes)) {
    for (const k of new Set(contributes))
      out.push({ kind: k, count: 1, displayed: DISPLAYED_KINDS.has(k) });
  } else if (contributes && typeof contributes === "object") {
    for (const [kind, v] of Object.entries(contributes)) {
      const count = Array.isArray(v) ? v.length : typeof v === "number" ? v : 1;
      if (count > 0) out.push({ kind, count, displayed: DISPLAYED_KINDS.has(kind) });
    }
  }
  return out.sort((a, b) => a.kind.localeCompare(b.kind));
}

/**
 * Counts for one installed extension from /contributions (live, merged from enabled extensions). Kinds the
 * bridges act on are "displayed"; everything else is "contributed but not displayed by this Studio version".
 */
export function liveContributionCounts(
  c: VsxContributions | null,
  extId: string,
): KindCount[] {
  if (!c) return [];
  const id = extId.toLowerCase();
  const out: KindCount[] = [];
  for (const [kind, items] of Object.entries(c)) {
    const n = ((items ?? []) as ContribItem[]).filter(
      (i) => String(i.extension ?? "").toLowerCase() === id,
    ).length;
    if (n > 0) out.push({ kind, count: n, displayed: DISPLAYED_KINDS.has(kind) });
  }
  return out.sort((a, b) => a.kind.localeCompare(b.kind));
}

export const notDisplayed = (counts: KindCount[]) =>
  counts.filter((c) => !c.displayed);
export const notDisplayedTotal = (counts: KindCount[]) =>
  notDisplayed(counts).reduce((n, c) => n + c.count, 0);

// ---- runtime diagnostics ----

/** The text "Report error" copies: id, version, host state, last log lines. */
export function diagnosticBundle(
  ext: { id: string; version: string; state?: string; problems?: string[] },
  host: HostStatus | null,
  logs: string[],
  lastLines = 30,
): string {
  const lines = [
    `Extension: ${ext.id}@${ext.version}`,
    `Extension state: ${ext.state ?? "unknown"}`,
    `Host state: ${host ? host.state : "unknown"}${host ? ` (pid ${host.pid ?? "none"}, restarts ${host.restarts}, memory ${host.memoryMb ?? "?"} MB)` : ""}`,
    `Loaded in host: ${host ? (host.loaded.includes(ext.id) ? "yes" : "no") : "unknown"}`,
  ];
  if (ext.problems?.length) lines.push(`Problems: ${ext.problems.join("; ")}`);
  lines.push("", `Last ${Math.min(lastLines, logs.length)} log lines:`);
  lines.push(...logs.slice(-lastLines));
  return lines.join("\n");
}

/** A category chip's label with its count. */
export const chipLabel = (c: CategoryCount) =>
  `${c.name ?? c.id} (${c.count})`;

/** Hash-free id comparison. */
export const sameId = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

/**
 * A search result with its install state taken from /installed (the fresher source: it is refetched after
 * every change, while the search page that holds the card is not).
 */
export function withInstallState(item: ExtSummary, installed: InstalledExt[] | null): ExtSummary {
  if (!installed) return item;
  const hit = installed.find((e) => sameId(e.id, item.id));
  if (!hit)
    return item.installed
      ? { ...item, installed: false, installedVersion: null, enabled: false }
      : item;
  return {
    ...item,
    installed: true,
    installedVersion: hit.installedVersion ?? hit.version,
    enabled: hit.enabled,
    builtin: hit.builtin,
  };
}
