import { request } from "@/lib/api/client";

/** The extension platform's API (backend: qstudio_api/extensions_api.py). */

export type Permission = { name: string; meaning: string };

export type ExtensionSummary = {
  id: string;
  version: string;
  displayName: string;
  description?: string;
  publisher?: string;
  categories?: string[];
  engines?: Record<string, string>;
  permissions: Permission[];
  activationEvents?: string[];
  dependencies?: Record<string, string>;
  python?: boolean;
  contributes: Record<string, (string | null)[]>;
  /** "used": this Studio acts on the kind; "declared": accepted, not used by this Studio yet. */
  kinds: Record<string, "used" | "declared">;
  warnings: string[];
  rejected: { kind: string; item: string; reason: string }[];
};

export type ExtensionState = {
  version: string;
  previous: string | null;
  enabled: boolean;
  disabled_in: string[];
  granted: string[];
  status: "ok" | "crashed" | string;
  problem: string | null;
  source: "file" | "registry" | "dev" | string;
  signed_by: string | null;
  installed_at: number;
  updated_at: number;
  auto_update?: string | null;
  dev_path?: string;
};

export type Listing = {
  safe_mode: boolean;
  developer_mode: boolean;
  extensions: (ExtensionSummary & { state: ExtensionState; running: boolean })[];
  recovered: string[];
  bisect: { candidates: string[]; off: string[]; steps: number } | null;
};

export type Details = ExtensionSummary & {
  state: ExtensionState;
  readme: string | null;
  changelog: string | null;
  license: string | null;
  versions_on_disk: string[];
  running: boolean;
};

export type Plan = {
  action: "install" | "update" | "downgrade" | "reinstall";
  from: string | null;
  blockers: string[];
  new_permissions: string[];
  permissions: string[];
};

export type Received = {
  handle: string;
  package: ExtensionSummary & {
    size: number;
    sha256: string;
    files: number;
    signed_by: { key_id: string; publisher: string } | null;
    signature_problem: string | null;
  };
  plan: Plan;
  readme: string | null;
  changelog: string | null;
};

export type Contribution = {
  kind: string;
  extension: string;
  version: string;
  id?: string;
  command?: string;
  title?: string;
  category?: string;
  place?: string;
  key?: string;
  entry?: string;
  text?: string;
  tooltip?: string;
  input?: "none" | "workflow";
  /** themes: "light" or "dark" base, and the colours it sets (token name → "#rgb" / "#rrggbb"). */
  uiTheme?: "light" | "dark";
  colors?: Record<string, string>;
  /** snippets, formatters, linters: the editor language they apply to. */
  language?: "python" | "qasm" | "markdown";
  /** snippets: what the person types, and the CodeMirror snippet template it expands to. */
  prefix?: string;
  body?: string;
  description?: string;
  run?: { kind: "openView"; view: string } | { kind: "service"; function: string; showIn: "output" | "view"; view?: string };
};

export type Contributions = {
  revision: string;
  unchanged?: boolean;
  safe_mode?: boolean;
  items?: Contribution[];
  conflicts?: string[];
  problems?: { extension: string; reason: string }[];
  active?: string[];
  unsigned?: string[];
};

export type CommandResult = {
  value: unknown;
  logs: { t: number; level: "info" | "warn" | "error"; text: string }[];
  ms: number;
  command: string;
  showIn: "output" | "view";
  view?: string;
};

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify(body),
});

export const extensions = {
  list: () => request<Listing>("/v1/extensions"),
  details: (id: string) => request<Details>(`/v1/extensions/${encodeURIComponent(id)}`),
  contributions: (project: string | null, since?: string) => {
    const q = new URLSearchParams();
    if (project) q.set("project", project);
    if (since) q.set("since", since);
    return request<Contributions>(`/v1/extensions/contributions?${q}`);
  },
  receive: (file: Blob) =>
    request<Received>("/v1/extensions/packages", {
      method: "POST",
      headers: { "content-type": "application/octet-stream" },
      body: file,
    }),
  install: (handle: string, granted: string[], allowDowngrade = false) =>
    request<{ id: string; state: ExtensionState }>(
      `/v1/extensions/packages/${handle}/install`,
      json({ granted, allow_downgrade: allowDowngrade }),
    ),
  enable: (id: string, project?: string) =>
    request<ExtensionState>(`/v1/extensions/${encodeURIComponent(id)}/enable`, json({ project: project ?? null })),
  disable: (id: string, project?: string) =>
    request<ExtensionState>(`/v1/extensions/${encodeURIComponent(id)}/disable`, json({ project: project ?? null })),
  autoUpdate: (id: string, mode: "notify" | "install" | null) =>
    request<ExtensionState>(`/v1/extensions/${encodeURIComponent(id)}/auto-update`, json({ mode })),
  rollback: (id: string) =>
    request<ExtensionState>(`/v1/extensions/${encodeURIComponent(id)}/rollback`, json({})),
  remove: (id: string, removeData: boolean) =>
    request<{ removed: string }>(`/v1/extensions/${encodeURIComponent(id)}?remove_data=${removeData}`, { method: "DELETE" }),
  run: (id: string, command: string, payload: unknown, project: string | null) =>
    request<CommandResult>(
      `/v1/extensions/${encodeURIComponent(id)}/commands/${encodeURIComponent(command)}${project ? `?project=${encodeURIComponent(project)}` : ""}`,
      json({ payload }),
    ),
  loadUnpacked: (path: string, granted: string[]) =>
    request<{ state: ExtensionState }>("/v1/extensions/dev/load", json({ path, granted })),
  catalog: (f: CatalogQuery) => {
    const q = new URLSearchParams();
    if (f.q) q.set("q", f.q);
    if (f.category) q.set("category", f.category);
    if (f.language) q.set("language", f.language);
    if (f.publisher) q.set("publisher", f.publisher);
    q.set("sort", f.sort);
    q.set("section", f.section);
    return request<CatalogListing>(`/v1/extensions/catalog?${q}`);
  },
  refreshCatalog: () => request<CatalogStatus & { extensions: number }>("/v1/extensions/catalog/refresh", json({})),
  catalogEntry: (id: string) => request<CatalogDetails>(`/v1/extensions/catalog/${encodeURIComponent(id)}`),
  catalogPlan: (ids: string[]) => request<InstallPlan>(`/v1/extensions/catalog/plan?ids=${encodeURIComponent(ids.join(","))}`),
  reinstall: (id: string) =>
    request<{ id: string; state: ExtensionState }>(`/v1/extensions/${encodeURIComponent(id)}/reinstall`, json({})),
  logs: (id: string) => request<{ id: string; lines: LogLine[]; note: string }>(`/v1/extensions/${encodeURIComponent(id)}/logs`),
  bundled: () => request<BundledListing>("/v1/extensions/bundled"),
  installBundled: (id: string, granted: string[]) =>
    request<{ id: string; state: ExtensionState }>(`/v1/extensions/bundled/${encodeURIComponent(id)}/install`, json({ granted })),
  firstRunDone: () => request<{ first_run_done: true }>("/v1/extensions/bundled/first-run-done", json({})),
  bisect: {
    start: () => request<BisectStatus>("/v1/extensions/bisect/start", json({})),
    answer: (good: boolean) => request<BisectStatus>("/v1/extensions/bisect/answer", json({ good })),
    stop: () => request<BisectStatus>("/v1/extensions/bisect/stop", json({})),
  },
};

/** An extension that ships inside this installation (first-run Extensions step, Extensions → Included). */
export type BundledEntry = {
  id: string;
  version: string;
  displayName: string;
  description: string;
  permissions: Permission[];
  adds: string[];
  size: number;
  sha256: string;
  preselected: boolean;
  present: boolean;
  installed: string | null;
};

export type BundledListing = { extensions: BundledEntry[]; reason: string | null; first_run_done: boolean };

export type BisectStatus =
  | { done: false; candidates: string[]; off: string[]; steps: number }
  | { done: true; culprit: string | null; steps?: number };

/** The URL of a view's entry file (served under its own content policy). */
export const viewUrl = (ext: string, entry: string) =>
  `/api/v1/extensions/${encodeURIComponent(ext)}/files/${entry.split("/").map(encodeURIComponent).join("/")}`;

export type LogLine = { t: number; level: "info" | "warn" | "error"; text: string };

export type CatalogSort = "relevance" | "downloads" | "rating" | "updated" | "name";
export type CatalogSection = "all" | "recommended" | "popular" | "recent" | "installed" | "disabled" | "builtin";
export type CatalogQuery = { q: string; category: string | null; language: string | null; publisher: string | null; sort: CatalogSort; section: CatalogSection };

/** One extension of the marketplace catalog (backend: qstudio_ext/catalog.py). */
export type CatalogEntry = {
  id: string;
  name: string;
  version: string;
  description: string;
  publisher: string | null;
  categories: string[];
  keywords: string[];
  languages: string[];
  functionality: string[];
  permissions: Permission[];
  dependencies: Record<string, string>;
  engines: Record<string, string> | null;
  commands: { id: string; title: string }[];
  updated: string | null;
  size: number | null;
  source: string;
  builtin: boolean;
  preselected: boolean;
  /** Only present when a real source reports them; this catalog has none, so null. */
  downloads: number | null;
  rating: number | null;
  reviews: number | null;
  problem?: string;
  installed: { version: string; enabled: boolean; status: string | null; problem: string | null; update_available: boolean } | null;
};

export type CatalogListing = {
  entries: CatalogEntry[];
  total: number;
  reason: string | null;
  source: string | null;
  facets: { categories: { name: string; count: number }[]; languages: { name: string; count: number }[]; publishers: { name: string; count: number }[] };
  sections: Record<"all" | "recommended" | "installed" | "disabled" | "builtin", number>;
  catalog?: CatalogStatus;
  downloads_available: boolean;
  ratings_available: boolean;
};

/** The default catalog's lifecycle (backend: qstudio_ext/catalogs.py): register → discover → validate → load. */
export type CatalogStatus = {
  id: string;
  registered: boolean;
  loaded: boolean;
  revision: string | null;
  catalogVersion: number;
  steps: { step: string; ok: boolean; detail: string }[];
};

export type CatalogDetails = CatalogEntry & {
  features: { title: string; body: string }[];
  specs: [string, string][];
  previews: { title: string; description: string }[];
  interop: string[];
  limitations: string[];
  readme: string | null;
  changelog: { version: string; date: string | null; notes: string }[];
  dependents: string[];
  running: boolean;
};

export type InstallPlan = {
  order: string[];
  blockers: { code: string; id: string; message: string }[];
  steps: { id: string; name: string; version: string; permissions: string[] }[];
};
