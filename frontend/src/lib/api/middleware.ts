import { responseText } from "@/lib/errors";
import { BASE, apiFetch, request } from "@/lib/api/client";

/**
 * The Studio Middleware's own endpoints (Phase 2.3): a workflow's scientific
 * spec, a run's provenance bundle and stale marks, and Device Profiles.
 */

export type SpecDoc = Record<string, unknown> & {
  pack: string;
  pack_version: string;
  locked?: string[];
};

export type SpecVersion = {
  spec_id: string;
  version: number;
  doc: SpecDoc;
  hash: string;
  actor: string;
  created_by: string | null;
  approved_by: string | null;
  reason: string | null;
  locked_changes: string[];
  created: number;
};

export type SpecDiff = { field: string; old: unknown; new: unknown }[];

export type Invalidation = {
  locked_changes: string[];
  changes: SpecDiff;
  runs: number;
  artifacts: number;
  tree: {
    run: string;
    status: string;
    check_report: boolean;
    artifacts: string[];
  }[];
};

export type Verification = {
  status: "verified" | "unsigned" | "failed";
  reason: string | null;
  key_id: string | null;
};

export type ProvenanceManifest = {
  format: string;
  version: number;
  run_id: string;
  created: string;
  meta: Record<string, unknown>;
  entries: Record<
    string,
    { sha256: string; bytes: number; media_type: string }
  >;
  manifest_hash: string;
  signature: { alg: string; key_id: string; signed_at: string } | null;
};

export type StaleMark = {
  id: string;
  cause: "gate_failure" | "spec_version" | "profile_drift";
  node: string | null;
  stage: string | null;
  reason: string;
  detail: Record<string, unknown> | null;
  created: number;
};

export type ProfileSummary = {
  backend: string;
  source: string;
  source_detail: string;
  calibration_date: string | null;
  fetched_at: string;
  num_qubits: number;
  content_hash: string;
  basis_gates: string[];
  unavailable: number;
  median_readout_error: number | null;
  median_two_qubit_error: number | null;
};

const post = <T>(path: string, body: unknown) =>
  request<T>(path, { method: "POST", body: JSON.stringify(body) });

export const middlewareApi = {
  draftSpec: (workflowId: string, graph: unknown) =>
    post<{ draft: SpecDoc; hash: string; lock_check: unknown[] }>(
      `/workflows/${encodeURIComponent(workflowId)}/spec/draft`,
      { graph },
    ),
  spec: (workflowId: string) =>
    /** `current` is null while the workflow has no spec (the normal state). */
    request<{ current: SpecVersion | null; history: SpecVersion[] }>(
      `/workflows/${encodeURIComponent(workflowId)}/spec`,
    ),
  saveSpec: (
    workflowId: string,
    doc: SpecDoc,
    approve_locked_changes = false,
    reason?: string,
  ) =>
    post<SpecVersion>(`/workflows/${encodeURIComponent(workflowId)}/spec`, {
      doc,
      approve_locked_changes,
      reason,
    }),
  specDiff: (workflowId: string, a: number, b: number) =>
    request<SpecDiff>(
      `/workflows/${encodeURIComponent(workflowId)}/spec/diff?a=${a}&b=${b}`,
    ),
  invalidation: (workflowId: string, doc: SpecDoc) =>
    post<Invalidation>(
      `/workflows/${encodeURIComponent(workflowId)}/spec/invalidation`,
      { doc },
    ),
  provenance: (runId: string) =>
    request<{ manifest: ProvenanceManifest; verification: Verification }>(
      `/runs/${runId}/provenance`,
    ),
  /** The bundle as a file the browser saves (an authenticated download). */
  downloadBundle: async (runId: string): Promise<void> => {
    const res = await apiFetch(`${BASE}/runs/${runId}/provenance.qsbundle`);
    if (!res.ok) throw new Error(await responseText(res));
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = `run-${runId}.qsbundle`;
    a.click();
    URL.revokeObjectURL(url);
  },
  stale: (runId: string) => request<StaleMark[]>(`/runs/${runId}/stale`),
  profiles: () =>
    request<{
      profiles: ProfileSummary[];
      recordable: string[];
      comparisons: string;
    }>("/device-profiles"),
  profile: (backend: string) =>
    request<{
      summary: ProfileSummary;
      noise_model: { from: string; omits: string[] };
    }>(`/device-profiles/${backend}`),
  profileHistory: (backend: string) =>
    request<ProfileSummary[]>(`/device-profiles/${backend}/history`),
  profileDrift: (backend: string) =>
    request<{
      drift: {
        flagged: string[];
        changes: {
          path: string;
          kind: string;
          old: unknown;
          new: unknown;
          rel: number | null;
          flagged: boolean;
        }[];
      } | null;
      reason?: string;
    }>(`/device-profiles/${backend}/drift`),
  recordProfile: (backend: string) =>
    post<{ summary: ProfileSummary; new: boolean }>(
      `/device-profiles/${backend}/record`,
      {},
    ),
};
