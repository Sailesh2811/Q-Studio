import { request } from "@/lib/api/client";
import type { Received } from "@/lib/api/extensions";

/** Studio updates and the extension registry (backend: qstudio_api/updates_api.py). */

export type StudioRelease = {
  version: string;
  newer: boolean;
  skipped: boolean;
  below_minimum: boolean;
  notes: string;
  released: string | null;
  artifact: { platform: string; url: string; size: number; sha256: string; name: string } | null;
  artifact_missing: string | null;
  signed_by: string;
};

export type ExtensionUpdate = {
  id: string;
  installed: string;
  update: { version: string; size: number; permissions: string[]; notes: string; engines: string } | null;
  incompatible_with_new_studio: boolean;
  update_for_new_studio?: { version: string } | null;
};

export type CheckResult = {
  checked_at: number;
  channel: string;
  studio: StudioRelease | null;
  extensions: ExtensionUpdate[];
  errors: { what: string; code: string; message: string }[];
};

export type UpdateStatus = {
  current: string;
  platform: string;
  off: string | null;
  channel: string;
  last: Partial<CheckResult>;
  progress: { version?: string; done?: number; total?: number; state?: "downloading" | "verified" | "failed"; error?: string; path?: string };
};

export type InstallResult = { installed: boolean | null; reason: string; path: string; restart?: string };

export type RegistryEntry = {
  id: string;
  displayName: string;
  description: string;
  publisher: string;
  categories: string[];
  versions: { version: string; size: number; engines: string; permissions: string[] }[];
  latest: { version: string; size: number; engines: string; permissions: string[] } | null;
  installed: string | null;
};

const post = <T>(path: string, body: unknown = {}) =>
  request<T>(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

export const updates = {
  status: () => request<UpdateStatus>("/v1/updates"),
  check: () => post<CheckResult>("/v1/updates/check"),
  skip: (version: string) => post<UpdateStatus>("/v1/updates/skip", { version }),
  download: () => post<UpdateStatus>("/v1/updates/download"),
  install: () => post<InstallResult>("/v1/updates/install"),
  registry: (q = "") => request<{ off: string | null; channel?: string; extensions: RegistryEntry[] }>(`/v1/registry?q=${encodeURIComponent(q)}`),
  fetch: (id: string, version?: string) => post<Received>("/v1/registry/fetch", { id, version: version ?? null }),
};
