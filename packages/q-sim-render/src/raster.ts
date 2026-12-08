/**
 * The per-pixel rules every renderer follows (the CPU reference runs them in
 * TypeScript; `webgl.ts` runs the same rules in GLSL, integer for integer).
 *
 * A pixel's **tone** is 0..255: 0 is paper, 255 ink. In `dither` mode only 0
 * and 255 occur (exactly two colours, no grey, no anti-aliasing); in
 * `precision` mode the floor carries the field's level as a grey, mapped by
 * `toneLut` in perceptual lightness (CIE L*).
 *
 * Surfaces: the field on the floor (dithered against the static Bayer map),
 * blocks as extruded tiles with original procedural patterns (a sparse
 * diagonal hatch on top, solid ink on the right face, vertical stripes on the
 * left face, a one-pixel outline where a top meets fluid) and a one-pixel rim
 * around the grid. Overlays (tracers, probes, the compare divider) invert the
 * pixel under them, so they show on any tone without a third colour.
 */

import { ditherInk } from "./bayer";
import { cellIndex, type Layout, dataToPixel, displayToData } from "./iso";
import type { FieldFrame, Probe, ScaleSpec } from "./types";

export const SURFACE = {
  background: 0,
  floor: 1,
  top: 2,
  right: 3,
  left: 4,
} as const;

export type Hit = {
  surface: number;
  a: number;
  b: number;
  outline: boolean;
  rim: boolean;
};

/** Per-cell display level 0..255 of a frame under a range (non-finite values give 0). */
export function levels(frame: FieldFrame, scale: ScaleSpec): Uint8Array {
  const encoding = frame.encoding;
  const n = frame.nx * frame.ny * frame.nz;
  const out = new Uint8Array(n);
  const v = frame.values;
  if (v.length !== n)
    throw new Error(`frame has ${v.length} values; the grid needs ${n}`);
  if (
    v instanceof Uint8Array &&
    encoding &&
    encoding.scale === scale.scale &&
    encoding.offset === scale.offset
  ) {
    out.set(v);
    return out;
  }
  if (!(scale.scale > 0)) return out;
  for (let c = 0; c < n; c++) {
    const value =
      v instanceof Uint8Array
        ? encoding
          ? encoding.offset + v[c] * encoding.scale
          : v[c]
        : v[c];
    if (!Number.isFinite(value)) continue;
    const q = Math.round((value - scale.offset) / scale.scale);
    out[c] = q < 0 ? 0 : q > 255 ? 255 : q;
  }
  return out;
}

/** Is display cell (a, b) inside the grid and a block? */
export type BlockTest = (a: number, b: number) => boolean;

export function blockTest(cells: Uint8Array, L: Layout): BlockTest {
  return (a, b) => {
    if (a < 0 || b < 0 || a >= L.NX || b >= L.NY) return false;
    const [i, j] = displayToData(a, b, L);
    return cells[j * L.nx + i] !== 0;
  };
}

/** What the ray through pixel (px, py) meets. */
export function classify(
  px: number,
  py: number,
  L: Layout,
  isBlock: BlockTest,
): Hit {
  const A = 2 * (px - L.ox) + 1;
  const B0 = 2 * (py - L.oy) + 1;
  const inGrid = (a: number, b: number) =>
    a >= 0 && b >= 0 && a < L.NX && b < L.NY;
  if (L.h > 0) {
    let pa = Number.NaN;
    for (let z = L.h; z >= 0; z--) {
      const B = B0 + 2 * z;
      const n = A + 2 * B;
      const m = 2 * B - A;
      const a = cellIndex(n, L);
      const b = cellIndex(m, L);
      if (isBlock(a, b)) {
        if (z === L.h)
          return {
            surface: SURFACE.top,
            a,
            b,
            outline: topOutline(n, m, a, b, L, isBlock),
            rim: false,
          };
        return {
          surface: pa > a ? SURFACE.right : SURFACE.left,
          a,
          b,
          outline: false,
          rim: false,
        };
      }
      pa = a;
    }
  }
  const n = A + 2 * B0;
  const m = 2 * B0 - A;
  const a = cellIndex(n, L);
  const b = cellIndex(m, L);
  if (!inGrid(a, b))
    return { surface: SURFACE.background, a, b, outline: false, rim: false };
  if (isBlock(a, b))
    return { surface: SURFACE.top, a, b, outline: false, rim: false };
  const top = 4 * L.num;
  const rim =
    n < 4 ||
    m < 4 ||
    n * L.den >= top * L.NX - 4 * L.den ||
    m * L.den >= top * L.NY - 4 * L.den;
  return { surface: SURFACE.floor, a, b, outline: false, rim };
}

function topOutline(
  n: number,
  m: number,
  a: number,
  b: number,
  L: Layout,
  isBlock: BlockTest,
): boolean {
  if (L.num < 2 * L.den) return false;
  const q = 4 * L.num;
  const band = 4 * L.den;
  const rn = (n * L.den) % q;
  const rm = (m * L.den) % q;
  return (
    (rn < band && !isBlock(a - 1, b)) ||
    (rn >= q - band && !isBlock(a + 1, b)) ||
    (rm < band && !isBlock(a, b - 1)) ||
    (rm >= q - band && !isBlock(a, b + 1))
  );
}

export type RasterInput = {
  L: Layout;
  cells: Uint8Array;
  /** Per-cell levels (data order), or null for an empty floor. */
  levelsA: Uint8Array | null;
  /** Compare mode: levels right of the divider. */
  levelsB: Uint8Array | null;
  divider: number;
  mode: "dither" | "precision";
  bayerN: number;
  bayer: Uint8Array;
  /** Overlay per pixel (`MASK`): invert (probes, divider), or a tracer's ink core or paper halo. */
  mask: Uint8Array | null;
};

/** The tone of one pixel (0 paper .. 255 ink) before the overlay mask. */
export function tone(
  px: number,
  py: number,
  hit: Hit,
  inp: RasterInput,
): number {
  switch (hit.surface) {
    case SURFACE.background:
      return 0;
    case SURFACE.floor: {
      if (hit.rim) return 255;
      const lv = inp.levelsB && px >= inp.divider ? inp.levelsB : inp.levelsA;
      if (!lv) return 0;
      const [i, j] = displayToData(hit.a, hit.b, inp.L);
      const level = lv[j * inp.L.nx + i];
      if (inp.mode === "precision") return level;
      return ditherInk(level, px, py, inp.bayerN, inp.bayer) ? 255 : 0;
    }
    case SURFACE.top:
      return hit.outline || (px + 2 * py) % 6 === 0 ? 255 : 0;
    case SURFACE.right:
      return 255;
    default:
      return px % 2 === 0 ? 255 : 0;
  }
}

/** Inverting a tone: ink <-> paper, and a grey to whichever end contrasts with it. */
export function invert(t: number): number {
  return t < 128 ? 255 : 0;
}

/**
 * Overlay mask values. A higher value wins where overlays meet.
 *
 * Tracers are drawn as a sprite, not by inverting single pixels: one inverted
 * pixel inside an ordered dither looks like the dither itself, so tracers on a
 * field drawn at about one pixel per cell were invisible (M5). A tracer is an
 * ink core with a paper halo, which no Bayer level produces, so it shows on
 * any density, in both themes and in the Precision view.
 */
export const MASK = { none: 0, invert: 1, halo: 2, core: 3 } as const;

/** The tone of a pixel after its overlay mask value. */
export function overlayTone(t: number, m: number): number {
  if (m === MASK.core) return 255;
  if (m === MASK.halo) return 0;
  if (m === MASK.invert) return invert(t);
  return t;
}

/**
 * A tracer sprite at its pixel (px, py): a 2 x 2 ink core and the 12-pixel paper
 * ring around it. The 8 x 8 Bayer dither never makes this pattern (a 2 x 2 ink
 * block needs a density at which some ring pixel is ink), so a tracer cannot be
 * mistaken for the field, even where the field is sparse.
 */
export const TRACER_CORE: readonly [number, number][] = [
  [0, 0],
  [1, 0],
  [0, 1],
  [1, 1],
];
export const TRACER_HALO: readonly [number, number][] = [
  [-1, -1],
  [0, -1],
  [1, -1],
  [2, -1],
  [-1, 0],
  [2, 0],
  [-1, 1],
  [2, 1],
  [-1, 2],
  [0, 2],
  [1, 2],
  [2, 2],
];

/** Rasterise the whole internal image: tones, row-major, width x height. */
export function rasterize(inp: RasterInput): Uint8Array {
  const { L } = inp;
  const out = new Uint8Array(L.width * L.height);
  const isBlock = blockTest(inp.cells, L);
  for (let py = 0; py < L.height; py++) {
    for (let px = 0; px < L.width; px++) {
      const p = py * L.width + px;
      const t = tone(px, py, classify(px, py, L, isBlock), inp);
      out[p] = inp.mask ? overlayTone(t, inp.mask[p]) : t;
    }
  }
  return out;
}

/** The overlay mask (`MASK`): tracer sprites, probe crosses and the compare divider. */
export function overlayMask(
  L: Layout,
  tracers: Float32Array | null,
  probes: Probe[],
  divider: number | null,
): Uint8Array {
  const mask = new Uint8Array(L.width * L.height);
  const set = (x: number, y: number, v: number = MASK.invert) => {
    if (x >= 0 && y >= 0 && x < L.width && y < L.height) {
      const p = y * L.width + x;
      if (v > mask[p]) mask[p] = v;
    }
  };
  if (tracers) {
    for (let t = 0; t + 1 < tracers.length; t += 2) {
      const x = tracers[t];
      const y = tracers[t + 1];
      if (!(Number.isFinite(x) && Number.isFinite(y))) continue;
      const [px, py] = dataToPixel(x, y, L);
      for (const [dx, dy] of TRACER_HALO) set(px + dx, py + dy, MASK.halo);
      for (const [dx, dy] of TRACER_CORE) set(px + dx, py + dy, MASK.core);
    }
  }
  for (const p of probes) {
    const [px, py] = dataToPixel(p.i + 0.5, p.j + 0.5, L);
    for (const [dx, dy] of [
      [0, 0],
      [-2, 0],
      [2, 0],
      [0, -2],
      [0, 2],
      [-1, 0],
      [1, 0],
      [0, -1],
      [0, 1],
    ])
      set(px + dx, py + dy);
  }
  if (divider !== null && divider >= 0 && divider < L.width) {
    for (let y = 0; y < L.height; y++) set(divider, y);
  }
  return mask;
}

// -- colour ------------------------------------------------------------------------------------

export type Rgb = [number, number, number];

/** "#rgb", "#rrggbb" or "rgb(r, g, b)" / "rgb(r g b)" to [r, g, b]. */
export function parseColor(c: string): Rgb {
  const s = c.trim();
  let m = /^#([0-9a-f]{3})$/i.exec(s);
  if (m)
    return [0, 1, 2].map(
      (k) => Number.parseInt(m?.[1][k] ?? "0", 16) * 17,
    ) as Rgb;
  m = /^#([0-9a-f]{6})$/i.exec(s);
  if (m) {
    const hex = m[1];
    return [0, 2, 4].map((k) =>
      Number.parseInt(hex.slice(k, k + 2), 16),
    ) as Rgb;
  }
  m = /^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/i.exec(s);
  if (m) return [Number(m[1]), Number(m[2]), Number(m[3])];
  throw new Error(`not a colour: ${c}`);
}

const toLinear = (v: number) => {
  const c = v / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
};
const fromLinear = (y: number) => {
  const c = y <= 0.0031308 ? 12.92 * y : 1.055 * y ** (1 / 2.4) - 0.055;
  return Math.max(0, Math.min(255, Math.round(c * 255)));
};
/** CIE L* (0..100) of a relative luminance. */
export function lightness(y: number): number {
  return y > 216 / 24389 ? 116 * Math.cbrt(y) - 16 : (24389 / 27) * y;
}
function luminanceOfL(l: number): number {
  return l > 8 ? ((l + 16) / 116) ** 3 : (l * 27) / 24389;
}
export function luminance([r, g, b]: Rgb): number {
  return 0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);
}

/**
 * Tone -> RGBA (256 entries). 0 is paper and 255 ink, exactly; between them a
 * neutral grey stepped evenly in L* (the Precision view's perceptual order).
 */
export function toneLut(ink: string, paper: string): Uint8Array {
  const pi = parseColor(ink);
  const pp = parseColor(paper);
  const li = lightness(luminance(pi));
  const lp = lightness(luminance(pp));
  const lut = new Uint8Array(256 * 4);
  for (let t = 0; t < 256; t++) {
    let rgb: Rgb;
    if (t === 0) rgb = pp;
    else if (t === 255) rgb = pi;
    else {
      const g = fromLinear(luminanceOfL(lp + ((li - lp) * t) / 255));
      rgb = [g, g, g];
    }
    lut.set([rgb[0], rgb[1], rgb[2], 255], t * 4);
  }
  return lut;
}
