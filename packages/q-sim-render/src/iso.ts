/**
 * The fixed isometric projection (2:1 tiles, 90° rotation steps), in integers.
 *
 * Display coordinates (a, b) are the rotated grid: a runs to the lower right,
 * b to the lower left, and (0, 0) is the back corner. A ground point (a, b)
 * lands on screen at
 *
 *   sx = ox + (a − b) · s,   sy = oy + (a + b) · s / 2,
 *
 * with s = num / den pixels per half tile width. Every renderer inverts it at
 * pixel centres with integer arithmetic only, so the WebGL and CPU paths pick
 * the same cell for every pixel: with A = 2(px − ox) + 1 and B = 2(py − oy) + 1,
 *
 *   a = floor((A + 2B) · den / (4 num)),   b = floor((2B − A) · den / (4 num)).
 *
 * A point at height z pixels moves up z pixels, so the ray through a pixel
 * meets height z at B + 2z.
 */

import type { View } from "./types";

export type Layout = {
  /** Internal size. */
  width: number;
  height: number;
  /** Displayed grid (rotated). */
  NX: number;
  NY: number;
  nx: number;
  ny: number;
  rotation: 0 | 1 | 2 | 3;
  /** s = num / den pixels. */
  num: number;
  den: number;
  /** Block height in pixels (0 when blocks are too small to extrude). */
  h: number;
  ox: number;
  oy: number;
};

/** Margin kept free around the fitted grid (internal pixels). */
const MARGIN = 4;
/** Tallest block, in pixels (the shader's loop bound). */
export const MAX_BLOCK_HEIGHT = 48;

/** Fit the grid into width x height (largest whole scale, or the smallest whole reduction), then apply the view. */
export function layout(
  nx: number,
  ny: number,
  width: number,
  height: number,
  view: View,
): Layout {
  if (!(Number.isInteger(view.zoom) && view.zoom >= 1))
    throw new Error("zoom must be a whole number >= 1");
  if (!view.pan.every(Number.isInteger))
    throw new Error("pan must be whole pixels");
  const r = view.rotation;
  const NX = r % 2 === 0 ? nx : ny;
  const NY = r % 2 === 0 ? ny : nx;
  const span = NX + NY;
  const fits = (num: number, den: number) => {
    const h = blockHeight(num, den);
    return (
      (span * num) / den <= width - 2 * MARGIN &&
      (span * num) / (2 * den) + h <= height - 2 * MARGIN
    );
  };
  let num = 1;
  let den = 1;
  if (fits(1, 1)) {
    while (fits(num + 1, 1)) num++;
  } else {
    while (!fits(1, den) && den < 64) den++;
  }
  num *= view.zoom;
  // Reduce so that s >= 1 always has den = 1 (the integer maths is the same either way).
  const g = gcd(num, den);
  num /= g;
  den /= g;
  const h = blockHeight(num, den);
  const ox =
    Math.floor(width / 2 - ((NX - NY) * num) / (2 * den)) + view.pan[0];
  const oy =
    Math.floor((height - (span * num) / (2 * den) + h) / 2) + view.pan[1];
  return { width, height, NX, NY, nx, ny, rotation: r, num, den, h, ox, oy };
}

function gcd(a: number, b: number): number {
  return b === 0 ? a : gcd(b, a % b);
}

/** A block is as tall as a tile is high (s pixels), at least 1 and at most MAX_BLOCK_HEIGHT; none below one pixel per cell. */
export function blockHeight(num: number, den: number): number {
  if (num < den) return 0;
  return Math.min(MAX_BLOCK_HEIGHT, Math.max(1, Math.floor(num / den)));
}

/** Display cell (a, b) to data cell (i, j) for a rotation. */
export function displayToData(
  a: number,
  b: number,
  L: Pick<Layout, "rotation" | "nx" | "ny">,
): [number, number] {
  switch (L.rotation) {
    case 0:
      return [a, L.ny - 1 - b];
    case 1:
      return [L.nx - 1 - b, L.ny - 1 - a];
    case 2:
      return [L.nx - 1 - a, b];
    default:
      return [b, a];
  }
}

/** A continuous data point (x, y) in cell units (cell i spans [i, i + 1)) to display coordinates. */
export function dataToDisplay(
  x: number,
  y: number,
  L: Pick<Layout, "rotation" | "nx" | "ny">,
): [number, number] {
  switch (L.rotation) {
    case 0:
      return [x, L.ny - y];
    case 1:
      return [L.ny - y, L.nx - x];
    case 2:
      return [L.nx - x, y];
    default:
      return [y, x];
  }
}

/** The screen point of a ground (z = 0) display point. */
export function project(a: number, b: number, L: Layout): [number, number] {
  const s = L.num / L.den;
  return [L.ox + (a - b) * s, L.oy + ((a + b) * s) / 2];
}

/** The internal pixel a continuous data point falls in. */
export function dataToPixel(x: number, y: number, L: Layout): [number, number] {
  const [a, b] = dataToDisplay(x, y, L);
  const [sx, sy] = project(a, b, L);
  return [Math.floor(sx), Math.floor(sy)];
}

/** floor(n · den / (4 num)) for n >= 0, else -1 (off the grid's near side). */
export function cellIndex(n: number, L: Pick<Layout, "num" | "den">): number {
  if (n < 0) return -1;
  return Math.floor((n * L.den) / (4 * L.num));
}
