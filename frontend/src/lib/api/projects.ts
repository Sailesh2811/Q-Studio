import { ApiError, request } from "@/lib/api/client";

/**
 * Projects and their workflows on the platform (`/v1/projects`), with the
 * Trash, folders and per-user settings (`/v1/me/settings`).
 */

export type ProjectRow = {
  id: string;
  name: string;
  created: number;
  updated: number;
  created_by?: string | null;
  deleted_at?: number | null;
  workflows?: number;
};

export type LastRun = {
  status:
    | "queued"
    | "running"
    | "succeeded"
    | "failed"
    | "cancelled"
    | "paused";
  at: number;
};

export type TemplateProvenance = { id: string; version: string; title: string };

export type WorkflowRow = {
  id: string;
  project_id: string;
  name: string;
  folder: string | null;
  favorite: boolean;
  revision: number;
  template: TemplateProvenance | null;
  created: number;
  updated: number;
  updated_by?: string | null;
  deleted_at?: number | null;
  last_run?: LastRun | null;
};

export type WorkflowWithDoc = WorkflowRow & { doc: Record<string, unknown> };

/** A project secret as the API shows it: never its value. */
export type ProjectSecret = {
  name: string;
  notebook: boolean;
  created: number;
  updated: number;
};

export type FolderRow = { id: string; name: string; position: number };

export type NameStatus =
  | { ok: true; name: string }
  | { ok: false; reason: string; duplicate?: boolean };

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  ...(body === undefined ? {} : { body: JSON.stringify(body) }),
});

const p = (id: string) => `/v1/projects/${encodeURIComponent(id)}`;
const w = (pid: string, wid: string) =>
  `${p(pid)}/workflows/${encodeURIComponent(wid)}`;

export const projectsApi = {
  list: (trash = false) =>
    request<ProjectRow[]>(`/v1/projects${trash ? "?trash=1" : ""}`),
  nameStatus: (name: string, signal?: AbortSignal) =>
    request<NameStatus>(`/v1/projects?name=${encodeURIComponent(name)}`, {
      signal,
    }),
  create: (name: string) =>
    request<ProjectRow>("/v1/projects", json("POST", { name })),
  rename: (id: string, name: string) =>
    request<ProjectRow>(p(id), json("PATCH", { name })),
  remove: (id: string, permanent = false) =>
    request<{ deleted: string; permanent: boolean }>(
      `${p(id)}${permanent ? "?permanent=1&confirm=1" : ""}`,
      json("DELETE"),
    ),
  restore: (id: string) =>
    request<ProjectRow>(`${p(id)}/restore`, json("POST")),

  workflows: (pid: string, trash = false) =>
    request<WorkflowRow[]>(`${p(pid)}/workflows${trash ? "?trash=1" : ""}`),
  workflow: (pid: string, wid: string) => request<WorkflowWithDoc>(w(pid, wid)),
  createWorkflow: (
    pid: string,
    body: {
      doc: unknown;
      name?: string;
      id?: string;
      folder?: string | null;
      template?: TemplateProvenance;
    },
  ) => request<WorkflowWithDoc>(`${p(pid)}/workflows`, json("POST", body)),
  /** Save a document; a save based on an older revision returns the current one instead. */
  saveWorkflow: async (
    pid: string,
    wid: string,
    doc: unknown,
    baseRevision: number,
    name?: string,
  ): Promise<WorkflowRow | { conflict: true; current: WorkflowWithDoc }> => {
    try {
      return await request<WorkflowRow>(
        w(pid, wid),
        json("PUT", { doc, base_revision: baseRevision, name }),
      );
    } catch (e) {
      const detail = (e as ApiError).detail as
        | { current?: WorkflowWithDoc }
        | undefined;
      if (e instanceof ApiError && e.status === 409 && detail?.current)
        return { conflict: true, current: detail.current };
      throw e;
    }
  },
  patchWorkflow: (
    pid: string,
    wid: string,
    patch: { name?: string; folder?: string | null; favorite?: boolean },
  ) => request<WorkflowRow>(w(pid, wid), json("PATCH", patch)),
  deleteWorkflow: (pid: string, wid: string, permanent = false) =>
    request<{ deleted: string; permanent: boolean }>(
      `${w(pid, wid)}${permanent ? "?permanent=1&confirm=1" : ""}`,
      json("DELETE"),
    ),
  restoreWorkflow: (pid: string, wid: string) =>
    request<WorkflowWithDoc>(`${w(pid, wid)}/restore`, json("POST")),
  duplicateWorkflow: (pid: string, wid: string, name?: string) =>
    request<WorkflowWithDoc>(
      `${w(pid, wid)}/duplicate`,
      json("POST", name ? { name } : {}),
    ),

  folders: (pid: string) => request<FolderRow[]>(`${p(pid)}/folders`),
  createFolder: (pid: string, name: string) =>
    request<FolderRow>(`${p(pid)}/folders`, json("POST", { name })),
  renameFolder: (pid: string, fid: string, name: string) =>
    request<FolderRow>(
      `${p(pid)}/folders/${encodeURIComponent(fid)}`,
      json("PATCH", { name }),
    ),
  deleteFolder: (pid: string, fid: string) =>
    request<{ deleted: string; moved_to_top: number }>(
      `${p(pid)}/folders/${encodeURIComponent(fid)}`,
      json("DELETE"),
    ),

  secrets: (pid: string) => request<ProjectSecret[]>(`${p(pid)}/secrets`),
  putSecret: (pid: string, name: string, value: string, notebook: boolean) =>
    request<{ name: string; notebook: boolean }>(
      `${p(pid)}/secrets/${encodeURIComponent(name)}`,
      json("PUT", { value, notebook }),
    ),
  toggleSecret: (pid: string, name: string, notebook: boolean) =>
    request<{ name: string; notebook: boolean }>(
      `${p(pid)}/secrets/${encodeURIComponent(name)}`,
      json("PATCH", { notebook }),
    ),
  deleteSecret: (pid: string, name: string) =>
    request<{ deleted: string }>(
      `${p(pid)}/secrets/${encodeURIComponent(name)}`,
      json("DELETE"),
    ),

  getSetting: async <T>(key: string): Promise<T | null> =>
    (await request<{ value: T | null }>(`/v1/me/settings/${key}`)).value,
  putSetting: <T>(key: string, value: T) =>
    request<{ value: T }>(`/v1/me/settings/${key}`, json("PUT", { value })),
};
