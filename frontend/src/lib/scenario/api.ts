/**
 * The multiphysics scenario endpoints (backend `qstudio_api/multiphysics.py`):
 * catalog (palette, inspector units, limits, capability matrix), templates,
 * validate (units with pint and every guard) and estimate.
 */

import { request } from "@/lib/api/client";
import type { BlockType, Module, ScenarioRecord } from "./model";

export type ParamSpec = {
  name: string;
  kind: string;
  unit?: string;
  units?: string[];
  options?: string[];
  default?: unknown;
  min?: number;
  max?: number;
  help?: string;
  modules?: string[];
};

export type Catalog = {
  modules: Module[];
  node_of: Record<Module, string>;
  block_types: Record<Module, BlockType[]>;
  block_properties: Record<BlockType, ParamSpec[]>;
  parameters: Record<Module, ParamSpec[]>;
  limits: {
    max_grid_cells: number;
    max_steps: number;
    max_frames: number;
    grid: { min: number; max: number };
    /** The plan whose perks set some of these caps (the rest are the server's), or null. */
    plan?: { name: string; caps: string[] } | null;
  };
  capabilities: {
    supported: Record<string, unknown>;
    not_supported: { feature: string; reason: string }[];
  };
};

export type Template = {
  id: string;
  title: string;
  statement: string;
  module: Module;
  status: string;
  scenario: ScenarioRecord;
};

export type Issue = {
  code: string;
  path: string;
  message: string;
  fix?: string | null;
  cells?: [number, number][];
  guard?: string;
  source?: string;
};

export type Guard = {
  name: string;
  level: "ok" | "warn" | "refuse";
  value: number | null;
  limit: string;
  source: string;
  reason: string;
  fix: string;
};

export type Validation = {
  valid: boolean;
  module: string | null;
  errors: Issue[];
  warnings: Issue[];
  guards: Guard[];
  mapping: {
    rows?: {
      symbol: string;
      value: number | null;
      unit: string | null;
      relation: string;
      source: string;
    }[];
  } | null;
  fields: { name: string; unit: string | null }[];
  sha256: string | null;
  node: string | null;
  summary?: {
    nx: number;
    ny: number;
    cells: number;
    fluid_cells: number;
    blocks: number;
    max_steps: number;
  };
};

export type Estimate = {
  kind: "estimate";
  valid: boolean;
  cpu_seconds?: number;
  batteries?: number | null;
  steps?: number;
  cells?: number;
  steps_note?: string;
  basis?: { seconds_per_cell_step: number; measured_on: string };
};

export const scenarioApi = {
  catalog: (signal?: AbortSignal) =>
    request<Catalog>("/v1/multiphysics/catalog", { signal }),
  templates: (signal?: AbortSignal) =>
    request<{ templates: Template[] }>("/v1/multiphysics/templates", {
      signal,
    }),
  validate: (scenario: ScenarioRecord, signal?: AbortSignal) =>
    request<Validation>("/v1/multiphysics/validate", {
      method: "POST",
      body: JSON.stringify({ scenario }),
      signal,
    }),
  estimate: (scenario: ScenarioRecord, signal?: AbortSignal) =>
    request<Estimate>("/v1/multiphysics/estimate", {
      method: "POST",
      body: JSON.stringify({ scenario }),
      signal,
    }),
};
