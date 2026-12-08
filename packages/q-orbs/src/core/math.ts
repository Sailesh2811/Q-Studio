import type { Dot } from "./types";

export const TAU = Math.PI * 2;

/** Deterministic value in [0, 1) for dot i (and a salt): frames never use Math.random. */
export function hash(i: number, salt = 0): number {
  let h = (i + 1) * 374761393 + (salt + 7) * 668265263;
  h = (h ^ (h >>> 13)) * 1274126177;
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

export const clamp = (v: number, lo = 0, hi = 1) =>
  v < lo ? lo : v > hi ? hi : v;

export const lerp = (a: number, b: number, u: number) => a + (b - a) * u;

/** Smooth start and end. */
export const ease = (u: number) => {
  const v = clamp(u);
  return v * v * (3 - 2 * v);
};

/** Fraction through a repeating cycle of `period` seconds. */
export const cycle = (t: number, period: number) =>
  (((t / period) % 1) + 1) % 1;

/** Points spread evenly over a unit sphere (golden-angle spiral). */
export function spherePoint(i: number, n: number): [number, number, number] {
  const y = 1 - (2 * (i + 0.5)) / n;
  const r = Math.sqrt(Math.max(0, 1 - y * y));
  const phi = i * 2.399963229728653;
  return [Math.cos(phi) * r, y, Math.sin(phi) * r];
}

/** Write one dot in place (frames reuse their arrays: no allocation per frame). */
export function put(
  out: Dot[],
  i: number,
  x: number,
  y: number,
  a: number,
  s = 1,
  accent = false,
): void {
  const d = out[i];
  if (d) {
    d.x = x;
    d.y = y;
    d.a = a;
    d.s = s;
    d.accent = accent;
  } else {
    out[i] = { x, y, a, s, accent };
  }
}
