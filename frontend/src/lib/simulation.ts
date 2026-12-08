import { responseText } from "@/lib/errors";
import { BASE } from "@/lib/api/client";
import { useSyncExternalStore } from "react";

/**
 * The Simulation window's data: a run's stored frame sets (Phase 2.0 M4
 * frame API) and the small store that opens the window from anywhere (run
 * results, artifacts, a canvas node, a notebook output).
 */

export const FIELD_REF_KIND = "qstudio.field-ref/v1";

export type FieldRef = {
  kind: typeof FIELD_REF_KIND;
  stored: boolean;
  reason?: string;
  frames?: number;
  fields?: string[];
  units?: Record<string, string | null>;
  grid?: { nx: number; ny: number; nz: number };
  module?: string;
  diverged?: Diverged | null;
};

export type Diverged = {
  step: number;
  field: string;
  /** [k, j, i] */
  cell: [number, number, number];
  message: string;
  /** The last kept frame's step (the final fields are that frame). */
  last_frame_step?: number | null;
};

export type ManifestField = {
  name: string;
  unit: string | null;
  description: string;
  display: {
    dtype: "uint8";
    scale: number;
    offset: number;
    min: number | null;
    max: number | null;
    range: string;
  };
};

export type Manifest = {
  kind: string;
  module: string | null;
  grid: {
    nx: number;
    ny: number;
    nz: number;
    dx: { value: number; unit: string };
  };
  fields: ManifestField[];
  frames: {
    count: number;
    steps: number[];
    t_physical: number[] | null;
    every_steps: number;
    raw_every: number;
    raw_indices: number[];
    steady_index: number | null;
  };
  time: {
    dt_lattice: number;
    dt_physical: { value: number; unit: string } | null;
    final_step: number;
    final_t_physical: number | null;
  };
  solver: { name?: string; version?: string; collision?: string } | null;
  scenario_sha256: string | null;
  diverged?: Diverged | null;
};

export type FrameSet = {
  node: string;
  port: string;
  stage: string;
  manifest: Manifest;
};

export type FrameList = { run_id: string; status: string; sets: FrameSet[] };

export function isFieldRef(v: unknown): v is FieldRef {
  return (
    !!v &&
    typeof v === "object" &&
    (v as { kind?: unknown }).kind === FIELD_REF_KIND
  );
}

/** Stored field references among a run's stage outputs ("node.port" keys). */
export function storedFieldRefs(record: {
  result?: { stages?: { outputs?: Record<string, unknown> }[] } | null;
}): { node: string; port: string; ref: FieldRef }[] {
  const out: { node: string; port: string; ref: FieldRef }[] = [];
  for (const stage of record.result?.stages ?? []) {
    for (const [key, value] of Object.entries(stage.outputs ?? {})) {
      if (!isFieldRef(value) || !value.stored) continue;
      const dot = key.lastIndexOf(".");
      out.push({
        node: key.slice(0, dot),
        port: key.slice(dot + 1),
        ref: value,
      });
    }
  }
  return out;
}

// -- requests ------------------------------------------------------------------------------------

export class FrameError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export function framesUrl(
  runId: string,
  path: string,
  query: Record<string, string | number | undefined | null> = {},
): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(query))
    if (v !== undefined && v !== null) q.set(k, String(v));
  const s = q.toString();
  return `${BASE}/v1/runs/${encodeURIComponent(runId)}/frames${path}${s ? `?${s}` : ""}`;
}

export async function errorMessage(res: Response): Promise<string> {
  return responseText(res);
}

export async function listFrames(
  runId: string,
  projectId?: string,
): Promise<FrameList> {
  const res = await fetch(framesUrl(runId, "", { project_id: projectId }));
  if (!res.ok) throw new FrameError(await errorMessage(res), res.status);
  return (await res.json()) as FrameList;
}

/** Download a server export (authorised fetch, then a file save). */
export async function downloadExport(
  runId: string,
  query: Record<string, string | number | undefined | null>,
): Promise<string> {
  const res = await fetch(framesUrl(runId, "/export", query));
  if (!res.ok) throw new FrameError(await errorMessage(res), res.status);
  const cd = res.headers.get("content-disposition") ?? "";
  const name =
    /filename="([^"]+)"/.exec(cd)?.[1] ?? `simulation.${query.format}`;
  saveBlob(await res.blob(), name);
  return name;
}

export function saveBlob(blob: Blob, filename: string): void {
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

// -- opening the window --------------------------------------------------------------------------

export type SimTarget = {
  runId: string;
  /** The solver node, when the run has several frame sets. */
  node?: string;
  projectId?: string;
  /** Start on this field. */
  field?: string;
  title?: string;
  /** Why it opened by itself (a finished run): said politely inside the window. */
  note?: string;
};

let current: SimTarget | null = null;
const listeners = new Set<() => void>();

export function openSimulation(target: SimTarget): void {
  current = target;
  for (const l of listeners) l();
}

export function closeSimulation(): void {
  current = null;
  for (const l of listeners) l();
}

export function useSimulationTarget(): SimTarget | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
    () => null,
  );
}

// -- numbers -------------------------------------------------------------------------------------

/** A value with a sensible number of digits and its unit (shown as written by the run, see `unitLabel`). */
export function formatQuantity(v: number, unit: string | null): string {
  if (!Number.isFinite(v)) return "not finite";
  const a = Math.abs(v);
  const text =
    a !== 0 && (a < 1e-3 || a >= 1e5)
      ? v.toExponential(3)
      : Number(v.toPrecision(5)).toString();
  return unit ? `${text} ${unitLabel(unit)}` : text;
}

/**
 * A field unit as shown: `null` is a dimensionless field ("–"), `kappa/L` a
 * velocity in units of κ/L (a thermal run without a physical viscosity).
 */
export function unitLabel(unit: string | null): string {
  if (unit === null || unit === "" || unit === "1") return "–";
  if (unit === "kappa/L") return "κ/L";
  return unit;
}

/** A field name as shown (`theta` is the dimensionless temperature θ). */
export function fieldLabel(name: string): string {
  return name === "theta" ? "θ" : name;
}
