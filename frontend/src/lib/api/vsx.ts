import { ApiError, BASE, apiFetch, request } from "@/lib/api/client";

/**
 * Typed client for the VS Code extension marketplace API (`/v1/vsx`, docs/extension-system/CONTRACTS.md
 * section C). Every call goes through the shared `request` / `apiFetch` helpers, so the session token and
 * the error wording are the same as everywhere else. Failures surface as `VsxError`.
 */

export type CompatStatus = "supported" | "partial" | "unsupported" | "unknown";

export type Compat = {
  status: CompatStatus;
  reasons: string[];
  unsupportedApis: string[];
};

export type ExtSummary = {
  id: string;
  namespace: string;
  name: string;
  displayName?: string;
  description?: string;
  version: string;
  publisher: string;
  categories: string[];
  studioCategories: string[];
  tags: string[];
  downloads: number;
  rating: number | null;
  reviewCount: number;
  timestamp?: string;
  iconUrl?: string | null;
  license?: string | null;
  engines?: Record<string, string>;
  installed: boolean;
  installedVersion?: string | null;
  enabled: boolean;
  builtin: boolean;
  compat: Compat;
  /** Recommended list only: the curator's one-line reason, and the category it was curated for. */
  why?: string;
  recommendedFor?: string;
};

export type InstalledExt = ExtSummary & {
  state: string;
  problems: string[];
};

export type SearchSort = "relevance" | "downloads" | "rating" | "updated";

export type SearchParams = {
  q?: string;
  category?: string;
  language?: string;
  sort?: SearchSort;
  offset?: number;
  size?: number;
};

export type SearchResult = {
  total: number;
  offset: number;
  items: ExtSummary[];
};

export type VersionEntry = {
  version: string;
  timestamp?: string;
  engines?: Record<string, string> | string;
};

/** A dependency or pack member: the contract lists ids; an object with an `id` is accepted too. */
export type DependencyRef = string | { id: string; version?: string };

export type ExtDetails = ExtSummary & {
  readme: string | null;
  changelog: string | null;
  versions: VersionEntry[];
  dependencies: DependencyRef[];
  extensionPack: DependencyRef[];
  repository?: string | null;
  license?: string | null;
  activationEvents: string[];
  /** Kinds this package contributes: a list of kinds, or kind -> count (or the items). */
  contributes: string[] | Record<string, number | unknown[]>;
  /** Permissions the package needs, when the server lists them. */
  permissions?: string[];
  autoUpdate?: boolean;
  pinned?: boolean;
};

export type InstallStep = { step: string; ok: boolean; detail?: string };

export type InstallRequest = {
  id: string;
  version?: string;
  granted: string[];
  allowUnsigned?: boolean;
};

export type InstallResult = {
  installed: { id: string; version: string }[];
  steps: InstallStep[];
};

export type ManageOptions = { force?: boolean };

export type SettingsPayload = {
  values: Record<string, unknown>;
  /** JSON-schema-like description of the settings, when the server sends it. */
  schema?: ConfigSchema;
};

export type ConfigProperty = {
  type?: string | string[];
  default?: unknown;
  description?: string;
  markdownDescription?: string;
  enum?: unknown[];
  enumDescriptions?: string[];
  items?: { type?: string };
  minimum?: number;
  maximum?: number;
};

export type ConfigSchema = {
  title?: string;
  properties: Record<string, ConfigProperty>;
};

export type LogsResult = { lines: string[] };

export type HostStatus = {
  state: "stopped" | "running" | "crashed";
  pid: number | null;
  restarts: number;
  memoryMb: number | null;
  loaded: string[];
  errors?: string[];
};

export type CategoryCount = {
  id?: string;
  name?: string;
  count: number;
  /** How many are installed here. */
  installed?: number;
  /** "category": the registry's own category; "keyword": a text search (approximate); "unavailable": the registry could not be asked. */
  countKind?: "category" | "keyword" | "unavailable";
};

/** GET /recommended: the curated list, every detail live from the registry. */
export type RecommendedResult = {
  category: string | null;
  total: number;
  items: ExtSummary[];
  /** Curated ids the registry does not have (reported, never shown with invented details). */
  unavailable: { id: string; reason: string }[];
  source: string;
};

/** One merged contribution item; `extension` is the id of the extension that contributed it. */
export type ContribItem = { extension: string; [key: string]: unknown };

export const CONTRIBUTION_KINDS = [
  "commands",
  "menus",
  "keybindings",
  "languages",
  "grammars",
  "themes",
  "iconThemes",
  "snippets",
  "configuration",
  "views",
  "viewContainers",
  "statusBar",
  "debuggers",
  "taskDefinitions",
  "problemMatchers",
] as const;
export type ContributionKind = (typeof CONTRIBUTION_KINDS)[number];

export type VsxContributions = Partial<Record<ContributionKind, ContribItem[]>>;

export type Position = { line: number; character: number };
export type Range = { start: Position; end: Position };

export type HostDiagnostic = {
  range: Range;
  message: string;
  severity: "error" | "warning" | "info" | "hint";
  source?: string;
  code?: string | number;
};
export type HostCompletion = {
  label: string;
  kind?: string | number;
  insertText?: string;
  detail?: string;
  documentation?: string;
};
export type HostEdit = { range: Range; newText: string };

export type LanguageDoc = { uri: string; languageId: string; text: string };

/** A failed call, with what the server said (code, message) and the 409 `dependents` list. */
export class VsxError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: string,
    readonly dependents: string[] = [],
    readonly steps: InstallStep[] = [],
    readonly fieldErrors: Record<string, string> = {},
    /** `permission_required`: the permissions the package needs that were not granted. */
    readonly missing: string[] = [],
  ) {
    super(message);
    this.name = "VsxError";
  }
  get isDependents(): boolean {
    return this.status === 409 && this.code === "dependents";
  }
}

const refId = (d: unknown): string | null => {
  if (typeof d === "string") return d;
  if (d && typeof d === "object" && "id" in d)
    return String((d as { id: unknown }).id);
  return null;
};

function fieldErrors(raw: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  if (Array.isArray(raw)) {
    for (const e of raw) {
      if (!e || typeof e !== "object") continue;
      const r = e as Record<string, unknown>;
      const key = r.key ?? r.field ?? r.loc;
      if (typeof key === "string" && typeof r.message === "string")
        out[key] = r.message;
    }
  } else if (raw && typeof raw === "object") {
    for (const [k, v] of Object.entries(raw))
      if (typeof v === "string") out[k] = v;
  }
  return out;
}

/** Build a VsxError from an ApiError's `detail` (`{code, message, dependents?, steps?, errors?}`). */
export function toVsxError(e: unknown): VsxError {
  if (e instanceof VsxError) return e;
  if (e instanceof ApiError) {
    const d =
      e.detail && typeof e.detail === "object"
        ? (e.detail as Record<string, unknown>)
        : {};
    const dependents = Array.isArray(d.dependents)
      ? d.dependents.map(refId).filter((x): x is string => x !== null)
      : [];
    const steps = Array.isArray(d.steps) ? (d.steps as InstallStep[]) : [];
    const missing = Array.isArray(d.missing)
      ? d.missing.filter((x): x is string => typeof x === "string")
      : [];
    return new VsxError(
      e.message,
      e.status,
      e.code,
      dependents,
      steps,
      fieldErrors(d.errors),
      missing,
    );
  }
  if (e instanceof Error && e.name === "AbortError") throw e;
  return new VsxError(e instanceof Error ? e.message : String(e), 0);
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  try {
    return await request<T>(path, init);
  } catch (e) {
    throw toVsxError(e);
  }
}

const P = "/v1/vsx";
const ext = (id: string) => `${P}/extensions/${encodeURIComponent(id)}`;
const body = (method: string, data: unknown, signal?: AbortSignal) => ({
  method,
  body: JSON.stringify(data),
  signal,
});

/** The query string for /search; empty values are left out. */
export function searchQuery(p: SearchParams): string {
  const q = new URLSearchParams();
  if (p.q?.trim()) q.set("q", p.q.trim());
  if (p.category) q.set("category", p.category);
  if (p.language) q.set("language", p.language);
  if (p.sort && p.sort !== "relevance") q.set("sort", p.sort);
  q.set("offset", String(Math.max(0, Math.floor(p.offset ?? 0))));
  q.set("size", String(Math.min(100, Math.max(1, Math.floor(p.size ?? 20)))));
  return q.toString();
}

/** A VSIX/blob response, or the typed error when the server refused. */
async function fetchOrThrow(path: string, init: RequestInit): Promise<Response> {
  let res: Response;
  try {
    res = await apiFetch(`${BASE}${path}`, init);
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new VsxError(
      "The Qaulium Studio server is not reachable. Start it with `uv run qstudio serve`.",
      0,
    );
  }
  if (!res.ok) {
    const b = (await res.json().catch(() => ({}))) as { detail?: unknown };
    const d =
      b.detail && typeof b.detail === "object"
        ? (b.detail as Record<string, unknown>)
        : {};
    throw new VsxError(
      typeof d.message === "string"
        ? d.message
        : typeof b.detail === "string"
          ? b.detail
          : `The request failed (HTTP ${res.status}).`,
      res.status,
      typeof d.code === "string" ? d.code : undefined,
      Array.isArray(d.dependents)
        ? d.dependents.map(refId).filter((x): x is string => x !== null)
        : [],
      Array.isArray(d.steps) ? (d.steps as InstallStep[]) : [],
      fieldErrors(d.errors),
    );
  }
  return res;
}

const lang = (kind: string, doc: LanguageDoc, extra: object, signal?: AbortSignal) =>
  call<unknown>(`${P}/language/${kind}`, body("POST", { ...doc, ...extra }, signal));

export const vsx = {
  search: (p: SearchParams, signal?: AbortSignal) =>
    call<SearchResult>(`${P}/search?${searchQuery(p)}`, { signal }),
  details: (id: string, version?: string, signal?: AbortSignal) =>
    call<ExtDetails>(
      `${ext(id)}${version ? `?version=${encodeURIComponent(version)}` : ""}`,
      { signal },
    ),
  install: (req: InstallRequest) =>
    call<InstallResult>(`${P}/install`, body("POST", req)),
  /** VSIX import: multipart `file` + `granted` (a JSON array) + `allowUnsigned`. */
  async installVsix(
    file: File | Blob,
    granted: string[],
    allowUnsigned = false,
  ): Promise<InstallResult> {
    const form = new FormData();
    form.set("file", file, file instanceof File ? file.name : "package.vsix");
    form.set("granted", JSON.stringify(granted));
    form.set("allowUnsigned", String(allowUnsigned));
    // No content-type header: the browser adds the multipart boundary.
    const res = await fetchOrThrow(`${P}/install-vsix`, {
      method: "POST",
      body: form,
    });
    return (await res.json()) as InstallResult;
  },
  enable: (id: string, o: ManageOptions = {}) =>
    call<{ ok?: boolean }>(`${ext(id)}/enable`, body("POST", o)),
  disable: (id: string, o: ManageOptions = {}) =>
    call<{ ok?: boolean }>(`${ext(id)}/disable`, body("POST", o)),
  uninstall: (id: string, o: ManageOptions = {}) =>
    call<{ ok?: boolean }>(`${ext(id)}/uninstall`, body("POST", o)),
  update: (id: string) =>
    call<InstallResult>(`${ext(id)}/update`, body("POST", {})),
  installVersion: (id: string, version: string) =>
    call<InstallResult>(`${ext(id)}/install-version`, body("POST", { version })),
  setAutoUpdate: (id: string, enabled: boolean) =>
    call<{ enabled: boolean }>(`${ext(id)}/auto-update`, body("PUT", { enabled })),
  installed: (signal?: AbortSignal) =>
    call<{ extensions: InstalledExt[] }>(`${P}/installed`, { signal }),
  logs: (id: string, tail = 200, signal?: AbortSignal) =>
    call<LogsResult | string[]>(`${ext(id)}/logs?tail=${tail}`, { signal }),
  getSettings: (id: string) => call<SettingsPayload>(`${ext(id)}/settings`),
  putSettings: (id: string, values: Record<string, unknown>) =>
    call<SettingsPayload>(`${ext(id)}/settings`, body("PUT", { values })),
  /** The installed folder packaged as a VSIX. */
  async exportVsix(id: string): Promise<Blob> {
    const res = await fetchOrThrow(`${ext(id)}/export`, { method: "POST" });
    return res.blob();
  },
  runCommand: (command: string, args: unknown[] = []) =>
    call<{ value: unknown }>(
      `${P}/commands/${encodeURIComponent(command)}/run`,
      body("POST", { args }),
    ),
  contributions: (signal?: AbortSignal) =>
    call<VsxContributions>(`${P}/contributions`, { signal }),
  recommended: (category?: string, signal?: AbortSignal) =>
    call<RecommendedResult>(
      `${P}/recommended${category ? `?category=${encodeURIComponent(category)}` : ""}`,
      { signal },
    ),
  categories: (signal?: AbortSignal) =>
    call<{ categories: CategoryCount[] } | CategoryCount[]>(`${P}/categories`, {
      signal,
    }),
  host: (signal?: AbortSignal) => call<HostStatus>(`${P}/host`, { signal }),
  language: {
    diagnostics: (doc: LanguageDoc, signal?: AbortSignal) =>
      lang("diagnostics", doc, {}, signal) as Promise<{
        diagnostics: HostDiagnostic[];
      }>,
    completions: (
      doc: LanguageDoc,
      pos: Position,
      trigger?: string,
      signal?: AbortSignal,
    ) =>
      lang("completions", doc, { ...pos, trigger }, signal) as Promise<{
        items: HostCompletion[];
      }>,
    format: (
      doc: LanguageDoc,
      options: { tabSize: number; insertSpaces: boolean },
      signal?: AbortSignal,
    ) =>
      lang("format", doc, { options }, signal) as Promise<{ edits: HostEdit[] }>,
    codeActions: (
      doc: LanguageDoc,
      range: Range,
      diagnostics: HostDiagnostic[],
      signal?: AbortSignal,
    ) =>
      lang("code-actions", doc, { range, diagnostics }, signal) as Promise<{
        actions: { title: string; kind?: string; edits?: HostEdit[] }[];
      }>,
  },
};

/** The category list whichever way the server wraps it. */
export const categoryList = (
  r: { categories: CategoryCount[] } | CategoryCount[],
): CategoryCount[] => (Array.isArray(r) ? r : r.categories);

/** The ids of a dependency list. */
export const depIds = (list: DependencyRef[] | undefined): string[] =>
  (list ?? []).map(refId).filter((x): x is string => x !== null);

/** Log lines whichever way the server wraps them. */
export const logLines = (r: LogsResult | string[]): string[] =>
  Array.isArray(r) ? r : (r.lines ?? []);
