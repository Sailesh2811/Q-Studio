/**
 * Ordered (Bayer) dither thresholds, static in screen space (PLAN.md §14, [R1], [R2]).
 *
 * The recursive construction: M1 = [0], and M(2n) is built from four copies of
 * 4·M(n) offset by 0, 2, 3 and 1 (top-left, top-right, bottom-left,
 * bottom-right). `bayerAt` gives the same value from the bits of (x, y), which
 * is what the WebGL shader computes; `bayer-matrix` tests that both agree.
 */

export const BAYER_SIZES = [2, 4, 8] as const;
export type BayerSize = (typeof BAYER_SIZES)[number];

/** The n x n Bayer matrix by recursion, row-major (`m[y * n + x]`), values 0..n²-1. */
export function bayerMatrix(n: number): Uint8Array {
  if (n < 1 || (n & (n - 1)) !== 0 || n > 16)
    throw new Error(`Bayer size must be a power of two from 1 to 16, not ${n}`);
  let m = new Uint8Array([0]);
  let size = 1;
  while (size < n) {
    const next = new Uint8Array(4 * size * size);
    const s2 = size * 2;
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const v = 4 * m[y * size + x];
        next[y * s2 + x] = v;
        next[y * s2 + x + size] = v + 2;
        next[(y + size) * s2 + x] = v + 3;
        next[(y + size) * s2 + x + size] = v + 1;
      }
    }
    m = next;
    size = s2;
  }
  return m;
}

/** M(x, y) for an n = 2^k matrix from the bits of x XOR y and y (no table). */
export function bayerAt(x: number, y: number, n: number): number {
  let k = 0;
  while (1 << k < n) k++;
  const xi = x & (n - 1);
  const yi = y & (n - 1);
  const xy = xi ^ yi;
  let v = 0;
  for (let b = 0; b < k; b++) {
    const shift = 2 * (k - 1 - b);
    v |= ((xy >> b) & 1) << (shift + 1);
    v |= ((yi >> b) & 1) << shift;
  }
  return v;
}

/**
 * Ink or paper for a level 0..255 at screen pixel (x, y): ink when
 * level / 255 > (M + 1/2) / n², compared in integers so every renderer agrees
 * exactly. Higher values give denser ink; 0 is always paper and 255 always ink.
 */
export function ditherInk(
  level: number,
  x: number,
  y: number,
  n: number,
  m: Uint8Array,
): boolean {
  const t = m[(y & (n - 1)) * n + (x & (n - 1))];
  return 2 * level * n * n > (2 * t + 1) * 255;
}

/** The fraction of ink a constant level produces over one n x n tile. */
export function inkCoverage(level: number, n: number): number {
  const m = bayerMatrix(n);
  let ink = 0;
  for (let y = 0; y < n; y++)
    for (let x = 0; x < n; x++) if (ditherInk(level, x, y, n, m)) ink++;
  return ink / (n * n);
}
