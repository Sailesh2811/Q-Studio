/**
 * Opening the scenario builder as a window (mounted once at the app root,
 * like the Simulation window): a canvas node's "Edit scenario…" opens it
 * with the node's scenario and gets the record back on "Apply to node".
 */

import { useSyncExternalStore } from "react";
import type { Module, ScenarioRecord } from "./model";

export type BuilderTarget = {
  title: string;
  module: Module;
  value: ScenarioRecord | null;
  onApply: (record: ScenarioRecord) => void;
};

let current: BuilderTarget | null = null;
const listeners = new Set<() => void>();

export function openScenarioBuilder(target: BuilderTarget): void {
  current = target;
  for (const l of listeners) l();
}

export function closeScenarioBuilder(): void {
  current = null;
  for (const l of listeners) l();
}

export function useScenarioBuilderTarget(): BuilderTarget | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
    () => null,
  );
}

/** The module of a solver node type, or null for other nodes. */
export function moduleOfNode(type: string): Module | null {
  if (type === "lbm_flow") return "flow";
  if (type === "lbm_thermal_flow") return "thermal_flow";
  if (type === "lbm_species") return "species";
  return null;
}
