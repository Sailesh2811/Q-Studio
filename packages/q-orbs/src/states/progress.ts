import { TAU, cycle, ease, hash, lerp, put } from "../core/math";
import type { Dot } from "../core/types";
import { defineState } from "./define";

/** The energy landscape the optimizer descends: a broad valley with a ripple. */
const energy = (x: number) =>
  0.55 - 1.05 * Math.exp(-((x - 0.25) ** 2) / 0.2) + 0.06 * Math.sin(8 * x);

/** Where the ball is after `k` real iterations: geometric approach to the valley floor. */
const descent = (k: number) => 0.25 + (-0.82 - 0.25) * 0.8 ** k;

/**
 * optimizing — a variational loop. A dotted energy landscape and one accent
 * dot that steps down it once per real iteration: no iteration, no step.
 */
export const optimizing = defineState({
  state: "optimizing",
  label: "Optimizing parameters…",
  sizes: {
    20: { dots: 9, radius: 1.12, tempo: 1, still: 0 },
    40: { dots: 17, radius: 1.5, tempo: 1, still: 0 },
    64: { dots: 29, radius: 1.6, tempo: 1, still: 0 },
  },
  frame: (k, { progress, stepAge }, out) => {
    const land = k.dots - 1;
    for (let i = 0; i < land; i++) {
      const x = lerp(-0.85, 0.85, i / (land - 1));
      put(out, i, x, -energy(x), 0.4, 0.8);
    }
    const n = progress?.done ?? 0;
    const x = lerp(
      descent(Math.max(0, n - 1)),
      descent(n),
      n > 0 ? ease(stepAge / 0.35) : 1,
    );
    put(out, land, x, -energy(x) - 0.13, 1, 1.5, true);
  },
});

/**
 * sweeping — a parameter sweep. A dotted grid whose cells light up as real
 * points complete; the newest one pulses once.
 */
export const sweeping = defineState({
  state: "sweeping",
  label: "Sweeping parameters…",
  sizes: {
    20: { dots: 9, radius: 1.28, tempo: 1, still: 0, cols: 3 },
    40: { dots: 20, radius: 1.7, tempo: 1, still: 0, cols: 5 },
    64: { dots: 48, radius: 1.8, tempo: 1, still: 0, cols: 8 },
  },
  frame: (k, { progress, stepAge }, out) => {
    const rows = k.dots / k.cols;
    const total = progress?.total ?? 0;
    const filled =
      total > 0
        ? Math.min(k.dots, Math.floor(((progress?.done ?? 0) / total) * k.dots))
        : 0;
    const spanX = 1.5;
    const spanY = (spanX * (rows - 1)) / (k.cols - 1);
    for (let i = 0; i < k.dots; i++) {
      const c = i % k.cols;
      const r = Math.floor(i / k.cols);
      const x = -spanX / 2 + (spanX * c) / (k.cols - 1);
      const y = rows === 1 ? 0 : -spanY / 2 + (spanY * r) / (rows - 1);
      const on = i < filled;
      const newest = i === filled - 1;
      const pulse = newest ? 1 + 0.6 * (1 - ease(stepAge / 0.4)) : 1;
      put(out, i, x, y, on ? 0.95 : 0.16, (on ? 1 : 0.75) * pulse, newest);
    }
  },
});

/** Two copies of the same shape (a ring), the second offset by (dx, angle). */
function twoRings(
  n: number,
  dx: number,
  turn: number,
  out: Dot[],
  lock = 0,
): void {
  const half = n / 2;
  for (let j = 0; j < half; j++) {
    const a = (TAU * j) / half;
    put(out, j, 0.55 * Math.cos(a) - dx, 0.55 * Math.sin(a), 0.85, 1, j === 0);
    const b = a + turn;
    put(
      out,
      half + j,
      0.55 * Math.cos(b) + dx,
      0.55 * Math.sin(b),
      lerp(0.45, 0.85, lock),
      1,
    );
  }
}

/**
 * verifying — Verify and assertion checks. Two copies of a shape (what the
 * block does, what it should do) drift towards each other. On a pass they
 * lock into one; on a failure they split apart.
 */
export const verifying = defineState({
  state: "verifying",
  label: "Verifying…",
  sizes: {
    20: { dots: 12, radius: 1.12, tempo: 1, still: 0.4 },
    40: { dots: 20, radius: 1.5, tempo: 1, still: 0.4 },
    64: { dots: 32, radius: 1.6, tempo: 1, still: 0.4 },
  },
  frame: (k, { t }, out) => {
    const near = 0.5 + 0.5 * Math.cos((TAU * t) / 2.2);
    twoRings(k.dots, 0.08 + 0.2 * near, 0.5 * near, out);
  },
  settle: (k, outcome, out) => {
    if (outcome === "success") twoRings(k.dots, 0, 0, out, 1);
    else if (outcome === "failure") twoRings(k.dots, 0.36, 0.6, out);
    else return false;
    return true;
  },
});

/** A point on the outline of a rounded box (a container), by fraction of its perimeter. */
function outline(f: number): [number, number] {
  const w = 1.3;
  const h = 1.0;
  const p = 2 * (w + h);
  let d = (((f % 1) + 1) % 1) * p;
  if (d < w) return [-w / 2 + d, -h / 2];
  d -= w;
  if (d < h) return [w / 2, -h / 2 + d];
  d -= h;
  if (d < w) return [w / 2 - d, h / 2];
  d -= w;
  return [-w / 2, h / 2 - d];
}

/**
 * deploying — an instance is being built or deployed. Scattered dots
 * assemble into a container's outline, one after another. When it goes live
 * the outline pulses once and stays.
 */
export const deploying = defineState({
  state: "deploying",
  label: "Deploying…",
  sizes: {
    20: { dots: 10, radius: 1.12, tempo: 1, still: 1.9 },
    40: { dots: 20, radius: 1.5, tempo: 1, still: 1.9 },
    64: { dots: 32, radius: 1.6, tempo: 1, still: 1.9 },
  },
  frame: (k, { t }, out) => {
    const u = cycle(t, 3);
    for (let i = 0; i < k.dots; i++) {
      const [ox, oy] = outline(i / k.dots);
      const sx = 0.85 * (hash(i, 11) * 2 - 1);
      const sy = 0.85 * (hash(i, 12) * 2 - 1);
      const start = (0.45 * i) / k.dots;
      const m = ease((u - start) / 0.25) * (1 - 0.35 * ease((u - 0.85) / 0.15));
      put(
        out,
        i,
        lerp(sx, ox, m),
        lerp(sy, oy, m),
        lerp(0.3, 0.9, m),
        1,
        i === 0,
      );
    }
  },
  settle: (k, outcome, out) => {
    if (outcome !== "success") return false;
    for (let i = 0; i < k.dots; i++) {
      const [x, y] = outline(i / k.dots);
      put(out, i, x, y, 0.95, 1, i === 0);
    }
    return true;
  },
});

/**
 * waking — a sleeping instance is starting. A dim orb that brightens
 * gradually from the moment the wake began; once bright it breathes softly.
 */
export const waking = defineState({
  state: "waking",
  label: "Waking up…",
  sizes: {
    20: { dots: 8, radius: 1.2, tempo: 1, still: 1.2 },
    40: { dots: 16, radius: 1.6, tempo: 1, still: 1.2 },
    64: { dots: 28, radius: 1.7, tempo: 1, still: 1.2 },
  },
  frame: (k, { t, since }, out) => {
    const inner = Math.floor(k.dots / 4);
    for (let i = 0; i < k.dots; i++) {
      const ring = i < inner;
      const n = ring ? inner : k.dots - inner;
      const j = ring ? i : i - inner;
      const r = ring ? 0.3 : 0.7;
      const a = (TAU * j) / n + (ring ? 0.4 : 0);
      const lit = ease((since - 0.15 * (j % 4)) / 3);
      const breathe = 0.92 + 0.08 * Math.sin(t * 1.4 + j);
      put(
        out,
        i,
        r * Math.cos(a),
        r * Math.sin(a),
        lerp(0.1, 0.9, lit) * breathe,
        1,
        i === 0,
      );
    }
  },
});

/**
 * cached — served from the cache. A single quick spark: the centre flares and
 * a few sparks fly out, once; then a small dot stays.
 */
export const cached = defineState({
  state: "cached",
  label: "Served from cache",
  loops: false,
  sizes: {
    20: { dots: 5, radius: 1.2, tempo: 1, still: 2 },
    40: { dots: 7, radius: 1.6, tempo: 1, still: 2 },
    64: { dots: 9, radius: 1.7, tempo: 1, still: 2 },
  },
  frame: (k, { since }, out) => {
    const u = Math.min(1, since / 0.55);
    put(out, 0, 0, 0, lerp(1, 0.6, ease(u)), lerp(2.2, 1, ease(u)), true);
    for (let i = 1; i < k.dots; i++) {
      const a = (TAU * i) / (k.dots - 1) + 0.3;
      const r = 0.15 + 0.7 * ease(u);
      put(out, i, r * Math.cos(a), r * Math.sin(a), 1 - ease(u), 0.8);
    }
  },
});
