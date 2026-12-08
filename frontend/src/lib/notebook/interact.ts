import { nodeDefinition } from "@/data/node-catalog";
import type { Connection } from "@/lib/notebook/cells";
import type { FlowNodeData, ParamSchema } from "@/types";
import type { Node } from "@xyflow/react";

/**
 * The Code view's interactive controls ("what if?"), found from each node's
 * own manifest: bounded numbers become sliders, booleans toggles, enums
 * choices, and a circuit's free θ angles become angle sliders. Parameters
 * that set a port's width (n, num_qubits…) are left out: changing them
 * would break the node's connections. Pure, so it is unit-tested.
 */

export type Control =
  | {
      kind: "range";
      param: string;
      label: string;
      min: number;
      max: number;
      step: number;
      value: number;
      integer: boolean;
      /** A param that also accepts "auto" (Grover's iterations). */
      auto?: boolean;
    }
  | { kind: "toggle"; param: string; label: string; value: boolean }
  | {
      kind: "choice";
      param: string;
      label: string;
      options: (string | number)[];
      value: string | number;
    }
  | {
      kind: "angle";
      /** "theta[2]": the symbol element, as a sweep names it (node.theta[2]). */
      param: string;
      symbol: string;
      index: number;
      label: string;
      min: number;
      max: number;
      step: number;
      value: number;
    };

/** Settings that are bookkeeping, not physics. */
const SKIP = new Set(["label", "source", "battery_cap", "promoted"]);

/** Points an angle slider snaps to (a θ sweep computes exactly these). */
export const ANGLE_POINTS = 25;
export const ANGLE_STEP = (2 * Math.PI) / (ANGLE_POINTS - 1);

const words = (name: string) => name.replaceAll("_", " ");

function rangeFor(
  schema: ParamSchema,
  current: number,
  integer: boolean,
): { min: number; max: number; step: number } {
  const min =
    schema.minimum ?? (integer ? 0 : current - Math.max(1, Math.abs(current)));
  let max =
    schema.maximum ??
    (integer
      ? Math.max(current * 2, min + 8)
      : current + Math.max(1, Math.abs(current)));
  // A slider across 1–5000 is useless: keep a span around the current value.
  if (integer && max - min > 60)
    max = Math.max(min + 10, Math.min(max, current * 2));
  if (!integer && schema.minimum === 0 && schema.maximum === 1)
    return { min: 0, max: 1, step: 0.01 };
  const step = integer ? 1 : Number(((max - min) / 100).toPrecision(2));
  return { min, max, step };
}

export function controlsFor(node: Node, inputs: Connection[]): Control[] {
  const data = node.data as FlowNodeData;
  const def = nodeDefinition(data.definition);
  if (!def) return [];
  const params = data.params ?? {};
  const widths = new Set(
    [...def.inputs, ...def.outputs]
      .map((p) => p.arity)
      .filter((a): a is string => typeof a === "string"),
  );
  const out: Control[] = [];

  if (def.backendType === "circuit_block") {
    // Each element of a θ symbol not fed by a connection.
    const symbols = (params.symbols ?? {}) as Record<string, number>;
    const bindings = (params.bindings ?? {}) as Record<string, number[]>;
    const wired = new Set(inputs.map((c) => c.portId));
    for (const [symbol, size] of Object.entries(symbols)) {
      if (wired.has(symbol)) continue;
      for (let i = 0; i < size; i++)
        out.push({
          kind: "angle",
          param: `${symbol}[${i}]`,
          symbol,
          index: i,
          label: `${symbol}[${i}]`,
          min: -Math.PI,
          max: Math.PI,
          step: ANGLE_STEP,
          value: snapAngle(bindings[symbol]?.[i] ?? 0),
        });
    }
    return out;
  }

  const props = def.params?.properties ?? {};
  for (const [name, schema] of Object.entries(props)) {
    if (SKIP.has(name) || widths.has(name)) continue;
    const value = params[name] ?? schema.default;
    if (
      schema.enum?.length &&
      schema.enum.every((e) => typeof e === "string" || typeof e === "number")
    ) {
      out.push({
        kind: "choice",
        param: name,
        label: words(name),
        options: schema.enum as (string | number)[],
        value: (value ?? schema.enum[0]) as string | number,
      });
    } else if (schema.type === "boolean") {
      out.push({
        kind: "toggle",
        param: name,
        label: words(name),
        value: Boolean(value),
      });
    } else if (schema.type === "integer" || schema.type === "number") {
      const integer = schema.type === "integer";
      const current = typeof value === "number" ? value : (schema.minimum ?? 0);
      out.push({
        kind: "range",
        param: name,
        label: words(name),
        value: current,
        integer,
        ...rangeFor(schema, current, integer),
      });
    } else if (schema.anyOf?.some((s) => s.const === "auto")) {
      const int = schema.anyOf.find((s) => s.type === "integer");
      if (!int) continue;
      const current = typeof value === "number" ? value : 1;
      out.push({
        kind: "range",
        param: name,
        label: words(name),
        value: current,
        integer: true,
        auto: value === "auto" || value === undefined,
        min: int.minimum ?? 0,
        max: Math.max(10, current * 2),
        step: 1,
      });
    }
  }
  return out;
}

export function snapAngle(v: number): number {
  const i = Math.round((v + Math.PI) / ANGLE_STEP);
  return -Math.PI + Math.min(ANGLE_POINTS - 1, Math.max(0, i)) * ANGLE_STEP;
}

/** The node's params with the controls' values applied. */
export function applyControls(
  params: Record<string, unknown>,
  controls: Control[],
  values: Record<string, unknown>,
): Record<string, unknown> {
  const next: Record<string, unknown> = { ...params };
  const bindings: Record<string, number[]> = structuredClone(
    (params.bindings ?? {}) as Record<string, number[]>,
  );
  let angles = false;
  for (const c of controls) {
    if (!(c.param in values)) continue;
    const v = values[c.param];
    if (c.kind === "angle") {
      const size =
        ((params.symbols ?? {}) as Record<string, number>)[c.symbol] ?? 0;
      const vec = bindings[c.symbol] ?? Array.from({ length: size }, () => 0);
      vec[c.index] = Number(v);
      bindings[c.symbol] = vec;
      angles = true;
    } else next[c.param] = v;
  }
  if (angles) next.bindings = bindings;
  return next;
}

/** Whether every control still has its node's value (nothing to apply). */
export function unchanged(
  controls: Control[],
  values: Record<string, unknown>,
): boolean {
  return controls.every(
    (c) =>
      !(c.param in values) ||
      values[c.param] === c.value ||
      (c.kind === "range" && c.auto && values[c.param] === "auto"),
  );
}
