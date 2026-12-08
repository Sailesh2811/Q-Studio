/**
 * The legend (PLAN.md §14, accuracy safeguards): density steps mapped to the
 * value ranges they stand for, with units, and a theme swap gate.
 */

import { bayerMatrix, ditherInk } from "./bayer";
import type { ScaleSpec } from "./types";

export type LegendStep = {
  /** Levels [from, to] (0..255) shown by this step. */
  levels: [number, number];
  /** Values [from, to] in the field's unit. */
  values: [number, number];
  /** The level the swatch is drawn with (the step's middle). */
  level: number;
  /** Fraction of ink in the swatch. */
  coverage: number;
};

/** `steps` equal level bands of the range, lowest first. */
export function legendSteps(
  scale: ScaleSpec,
  steps = 5,
  bayerN = 8,
): LegendStep[] {
  const m = bayerMatrix(bayerN);
  const out: LegendStep[] = [];
  for (let s = 0; s < steps; s++) {
    const lo = Math.round((255 * s) / steps);
    const hi = s === steps - 1 ? 255 : Math.round((255 * (s + 1)) / steps) - 1;
    const level = Math.round((lo + hi) / 2);
    let ink = 0;
    for (let y = 0; y < bayerN; y++)
      for (let x = 0; x < bayerN; x++)
        if (ditherInk(level, x, y, bayerN, m)) ink++;
    out.push({
      levels: [lo, hi],
      values: [
        scale.offset + lo * scale.scale,
        scale.offset + hi * scale.scale,
      ],
      level,
      coverage: ink / (bayerN * bayerN),
    });
  }
  return out;
}

/** Tones of a w x h swatch of one level (static screen-space thresholds, as on the canvas). */
export function swatchTones(
  level: number,
  w: number,
  h: number,
  bayerN = 8,
): Uint8Array {
  const m = bayerMatrix(bayerN);
  const out = new Uint8Array(w * h);
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++)
      out[y * w + x] = ditherInk(level, x, y, bayerN, m) ? 255 : 0;
  return out;
}

/** The smallest time (ms) between two Day/Night swaps: at most two swaps a second, under WCAG 2.3.1's three flashes (PLAN.md §14). */
export const SWAP_MIN_MS = 500;

/** Allows a palette swap at most once per `minMs`; a refused request changes nothing. */
export class SwapGate {
  private last = Number.NEGATIVE_INFINITY;

  constructor(
    private readonly minMs = SWAP_MIN_MS,
    private readonly now: () => number = () => performance.now(),
  ) {}

  request(): boolean {
    const t = this.now();
    if (t - this.last < this.minMs) return false;
    this.last = t;
    return true;
  }
}

/** Swap ink and paper (Night): one step, no crossfade. */
export function swapTheme<T extends { ink: string; paper: string }>(t: T): T {
  return { ...t, ink: t.paper, paper: t.ink };
}
