import { request } from "@/lib/api/client";

/**
 * The Dataset Marketplace (`/v1/marketplace`): listings readable by their
 * visibility, with statistics computed when they were published. Counts
 * (downloads, uses, adds) are real and start at 0.
 */

export type Spark =
  | { kind: "classes"; values: number[] }
  | { kind: "histogram"; values: number[]; column: string };

export type Listing = {
  id: string;
  title: string;
  publisher: string;
  visibility: "private" | "org" | "public";
  status: "published" | "suspended" | "draft" | "checking";
  summary: string;
  intended_use: string;
  limitations: string;
  biases: string | null;
  provenance: string;
  citation_bibtex: string | null;
  license_spdx: string;
  task: string;
  domain: string | null;
  label: string | null;
  source_url: string | null;
  format: string | null;
  bytes: number | null;
  rows: number | null;
  columns: number | null;
  features: number | null;
  downloads: number;
  uses: number;
  adds: number;
  created: number;
  updated: number;
  /** Null for a link-out listing (its data stays at the source). */
  dataset_id: string | null;
  verified: boolean;
  verified_at: number | null;
  verified_by: string | null;
  curated: boolean;
  version: number | null;
  spark?: Spark;
  /** hosted: the data is here; link_out: only the card is, import from the source. */
  kind?: "hosted" | "link_out";
  /** Qubits the data needs, computed from it (n_qubits, else one per numeric feature). */
  qubits?: number | null;
  license_url?: string | null;
  link_out?: LinkOut;
};

export type LinkOut = {
  source_url: string | null;
  license_url: string | null;
  license_checked: { url: string; date: string; statement: string } | null;
  size_note: string | null;
  authors: string[] | null;
  /** True when the card declares one file a user may import (size-capped, checksum-verified). */
  importable: boolean;
  fetch_subset: {
    url: string;
    filename: string;
    bytes: number;
    sha256: string;
    description?: string;
  } | null;
  max_bytes: number | null;
};

export type ImportStatus = {
  id: string;
  listing_id: string;
  url: string;
  status: "queued" | "running" | "done" | "failed";
  max_bytes: number;
  expected_sha256: string | null;
  sha256: string | null;
  bytes: number | null;
  dataset_id: string | null;
  dataset_version: number | null;
  error: string | null;
};

export type ColumnStat = {
  name: string;
  type: string;
  kind: string;
  missing?: number;
  distinct?: number;
  min?: number;
  max?: number;
  mean?: number;
  std?: number;
  histogram?: { counts: number[]; edges: number[] };
  top?: { value: unknown; count: number }[];
};

export type Compatibility = {
  features: number;
  text_columns: string[];
  missing_columns: string[];
  angle_qubits: number;
  zz_qubits: number;
  amplitude_qubits: number;
  fits_with_pca: boolean;
  already_split: boolean;
  suggestions: string[];
};

export type ListingStats = {
  rows: number;
  columns: ColumnStat[];
  class_balance: { value: unknown; count: number; share: number }[] | null;
  correlations: {
    columns: string[];
    matrix: number[][];
    rows_used: number;
    of_columns: number;
  } | null;
  preview: { columns: string[]; rows: Record<string, unknown>[] };
  compatibility: Compatibility;
};

export type ListingDetail = Listing & {
  mine: boolean;
  versions: {
    version: number;
    sha256: string;
    changelog: string | null;
    created: number;
    dataset_version: number;
  }[];
  stats: ListingStats | null;
  card_markdown: string | null;
};

export type Collection = {
  title: string;
  description: string;
  items: Listing[];
};

export type MarketMeta = {
  tasks: string[];
  public_licenses: string[];
  suggested_licenses: string[];
  max_publish_mb: number;
  featured: Collection[];
  admin: boolean;
};

export type SearchParams = {
  q?: string;
  task?: string;
  license?: string;
  format?: string;
  publisher?: string;
  verified?: boolean;
  fits_qubits?: number;
  with_pca?: boolean;
  sort?: "relevance" | "newest" | "downloads" | "uses";
  limit?: number;
  offset?: number;
};

export type PublishCheck = {
  check: string;
  status: "passed" | "warning" | "error";
  message: string;
  findings?: PiiFinding[];
};

export type PiiFinding = {
  column: string;
  kind: string;
  reason: string;
  examples?: string[];
};

export type Card = {
  title: string;
  summary: string;
  intended_use: string;
  limitations: string;
  biases?: string;
  provenance: string;
  citation_bibtex?: string;
  license_spdx: string;
  task: string;
  domain?: string;
  source_url?: string;
  label?: string;
};

export type Report = {
  id: string;
  listing_id: string;
  title: string;
  listing_status: string;
  reason: string;
  status: string;
  created: number;
  reporter: string | null;
};

const post = <T>(path: string, body: unknown, signal?: AbortSignal) =>
  request<T>(path, { method: "POST", body: JSON.stringify(body), signal });

function query(p: SearchParams): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(p)) {
    if (v === undefined || v === "" || v === null) continue;
    qs.set(k, String(v));
  }
  const s = qs.toString();
  return s ? `?${s}` : "";
}

export const market = {
  search: (p: SearchParams, signal?: AbortSignal) =>
    request<{ total: number; items: Listing[]; took_ms: number }>(
      `/v1/marketplace${query(p)}`,
      { signal },
    ),
  meta: () => request<MarketMeta>("/v1/marketplace/meta"),
  recommended: (qubits: number | null, task: string | null) =>
    request<Listing[]>(
      `/v1/marketplace/recommended${query({ ...(qubits ? { qubits } : {}), ...(task ? { task } : {}) } as SearchParams)}`,
    ),
  get: (id: string) => request<ListingDetail>(`/v1/marketplace/${id}`),
  rows: (id: string, version: number | null, offset: number, limit: number) =>
    request<{
      columns: string[];
      rows: Record<string, unknown>[];
      total?: number;
    }>(
      `/v1/marketplace/${id}/rows?offset=${offset}&limit=${limit}${version ? `&version=${version}` : ""}`,
    ),
  usage: (id: string) =>
    request<{
      downloads: number;
      uses: number;
      adds: number;
      your_workflows: { id: string; name: string; project_id: string }[];
    }>(`/v1/marketplace/${id}/usage`),
  add: (id: string, use = false, version?: number) =>
    post<{
      dataset: { id: string; name: string };
      version: number;
      copied: boolean;
      deduplicated?: boolean;
    }>(`/v1/marketplace/${id}/add`, { use, ...(version ? { version } : {}) }),
  download: (id: string, version?: number) =>
    post<{
      url: string;
      expires: number;
      sha256: string;
      bytes: number;
      filename: string;
      license: string;
    }>(`/v1/marketplace/${id}/download`, version ? { version } : {}),
  /** Start importing a link-out listing's declared subset into your workspace. */
  importFromSource: (id: string) =>
    post<ImportStatus>(`/v1/marketplace/${id}/import`, {}),
  importStatus: (fetchId: string) =>
    request<ImportStatus>(`/v1/marketplace/imports/${fetchId}`),
  report: (id: string, reason: string) =>
    post<{ id: string }>(`/v1/marketplace/${id}/report`, { reason }),
  setVisibility: (id: string, visibility: Listing["visibility"]) =>
    request<ListingDetail>(`/v1/marketplace/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ visibility }),
    }),
  checks: (datasetId: string, version: number | "latest") =>
    post<{ items: PublishCheck[]; ok: boolean; pii: PiiFinding[] }>(
      "/v1/marketplace/checks",
      { dataset_id: datasetId, version },
    ),
  publish: (
    body: Card & {
      dataset_id: string;
      version: number | "latest";
      visibility: Listing["visibility"];
      pii_reviewed?: boolean;
      listing_id?: string;
      changelog?: string;
    },
  ) => post<ListingDetail>("/v1/marketplace", body),
  reports: (status = "open") =>
    request<Report[]>(`/v1/marketplace/admin/reports?status=${status}`),
  resolve: (
    reportId: string,
    action: "dismiss" | "takedown" | "restore",
    notes = "",
  ) =>
    post<{ action: string }>(`/v1/marketplace/admin/reports/${reportId}`, {
      action,
      notes,
    }),
};
