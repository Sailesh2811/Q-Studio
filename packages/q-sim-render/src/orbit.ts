/**
 * The orbit camera of the 3D view: the voxel volume seen from any yaw and
 * pitch, turned with the cursor like a 3D model viewer, in the same 1-bit
 * style as the isometric view (`volume.ts`).
 *
 * Exact on both renderers: the camera's float basis is turned into whole
 * numbers once (here, on the CPU) and every per-pixel step is integer
 * arithmetic, so the WebGL2 shader (`webgl.ts`) and the CPU reference draw
 * the same pixels.
 *
 * Fixed point: positions are in 1/FP of a voxel. The ray through pixel
 * (px, py) starts at O0 + px·R + py·U (in front of the volume, toward the
 * viewer) and samples the volume every quarter voxel along D. The integer
 * sample range [tIn, tOut] inside the grid comes from a slab test with
 * divisions of non-negative integers only. The first non-clear voxel met is
 * drawn: a field voxel of the cut plane carries the field (dithered against
 * the static Bayer map, or a grey in the Precision view); a solid voxel is
 * drawn by the face the ray entered: top or bottom (y) faces hatched, the x
 * and z face that turns toward screen-right solid ink, the other striped, as
 * in the isometric view. The cut removes every voxel on the viewer's side of
 * the plane.
 */

import { ditherInk } from "./bayer";
import type { View } from "./types";
import {
  type Axis,
  planeIndex,
  type VolumeInput,
  type VolumeModel,
  VOXEL,
} from "./volume";

/** Degrees. Yaw turns about the vertical (y) axis; pitch tilts toward looking down (positive) or up. */
export type Orbit = { yaw: number; pitch: number };

/** The 3D view's starting camera: from the front-right, looking down. */
export const DEFAULT_ORBIT: Orbit = { yaw: 45, pitch: 30 };
export const PITCH_LIMIT = 85;

/** Fixed-point units per voxel. */
export const FP = 4096;
/** The ray samples per voxel (step D is a quarter voxel long). */
const PER_VOXEL = 4;
/** The most samples one ray takes inside the grid (a chord of 512 voxels). */
export const MAX_ORBIT_STEPS = 2048;
const MARGIN = 4;
/** Face tones of a solid voxel: hatched, solid ink, striped. */
export const FACE_TONE = { hatch: 0, ink: 1, stripes: 2 } as const;

export type OrbitLayout = {
  width: number;
  height: number;
  nx: number;
  ny: number;
  nz: number;
  O0: [number, number, number];
  R: [number, number, number];
  U: [number, number, number];
  D: [number, number, number];
  /** Tone of the visible face normal to x, y and z (FACE_TONE). */
  face: [number, number, number];
  /** +1 when the viewer is on the + side of the axis (the cut clears coord > layer there), else −1. */
  sign: [number, number, number];
};

/** Wrap yaw to [0, 360) and clamp pitch, so a drag can turn forever but never flip over the top. */
export function normalizeOrbit(o: Orbit): Orbit {
  const yaw = ((o.yaw % 360) + 360) % 360;
  const pitch = Math.max(-PITCH_LIMIT, Math.min(PITCH_LIMIT, o.pitch));
  return { yaw, pitch };
}

/** The camera's whole-number basis for a volume on a width x height image. */
export function layoutOrbit(
  nx: number,
  ny: number,
  nz: number,
  width: number,
  height: number,
  view: View & { orbit: Orbit },
): OrbitLayout {
  if (!(Number.isFinite(view.zoom) && view.zoom >= 1))
    throw new Error("zoom must be a number >= 1");
  const { yaw, pitch } = normalizeOrbit(view.orbit);
  const y = (yaw * Math.PI) / 180;
  const p = (pitch * Math.PI) / 180;
  // e: from the volume toward the viewer; r: screen right; u: screen up.
  const e = [Math.cos(p) * Math.sin(y), Math.sin(p), Math.cos(p) * Math.cos(y)];
  const r = [Math.cos(y), 0, -Math.sin(y)];
  const u = [
    e[1] * r[2] - e[2] * r[1],
    e[2] * r[0] - e[0] * r[2],
    e[0] * r[1] - e[1] * r[0],
  ];
  const diag = Math.hypot(nx, ny, nz);
  // Pixels per voxel: the whole volume fits at any angle (its bounding sphere), times the zoom.
  const S =
    (Math.max(1, Math.min(width, height) - 2 * MARGIN) / diag) * view.zoom;
  const k = FP / S;
  const c = [(nx * FP) / 2, (ny * FP) / 2, (nz * FP) / 2];
  const x0 = 0.5 - width / 2 - view.pan[0];
  const y0 = 0.5 - height / 2 - view.pan[1];
  const O0 = [0, 1, 2].map((a) =>
    Math.round(c[a] + e[a] * diag * FP + x0 * r[a] * k - y0 * u[a] * k),
  ) as [number, number, number];
  const R = r.map((v) => Math.round(v * k)) as [number, number, number];
  const U = u.map((v) => Math.round(-v * k)) as [number, number, number];
  const D = e.map((v) => Math.round((-v * FP) / PER_VOXEL)) as [
    number,
    number,
    number,
  ];
  const sign = D.map((d) => (d < 0 ? 1 : -1)) as [number, number, number];
  // The visible face normal to axis a is −sign(D[a])·â; it is "right" when it turns toward screen-right.
  const face = [0, 1, 2].map((a) => {
    if (a === 1) return FACE_TONE.hatch;
    const n = D[a] < 0 ? 1 : -1;
    return n * r[a] > 0 ? FACE_TONE.ink : FACE_TONE.stripes;
  }) as [number, number, number];
  return { width, height, nx, ny, nz, O0, R, U, D, face, sign };
}

/** ⌈a / b⌉ for a >= 0, b > 0 (integers). */
const ceilDiv = (a: number, b: number) => Math.floor((a + b - 1) / b);

/** The integer sample range of the ray from o along D inside the grid, and the axis it enters through; null if it misses. */
export function rayRange(
  o: [number, number, number],
  L: OrbitLayout,
): { tIn: number; tOut: number; axis: number } | null {
  const n = [L.nx * FP, L.ny * FP, L.nz * FP];
  let tIn = 0;
  let tOut = 1 << 30;
  let axis = 1;
  for (let a = 0; a < 3; a++) {
    const d = L.D[a];
    const hi = n[a] - 1;
    let lo: number;
    let up: number;
    if (d === 0) {
      if (o[a] < 0 || o[a] > hi) return null;
      continue;
    }
    if (d > 0) {
      if (o[a] > hi) return null;
      lo = o[a] < 0 ? ceilDiv(-o[a], d) : 0;
      up = Math.floor((hi - o[a]) / d);
    } else {
      if (o[a] < 0) return null;
      lo = o[a] > hi ? ceilDiv(o[a] - hi, -d) : 0;
      up = Math.floor(o[a] / -d);
    }
    if (lo > tIn) {
      tIn = lo;
      axis = a;
    }
    if (up < tOut) tOut = up;
  }
  return tIn <= tOut ? { tIn, tOut, axis } : null;
}

const AXIS_INDEX: Record<Axis, 0 | 1 | 2> = { x: 0, y: 1, z: 2 };

/** A full-resolution voxel in the cutaway: clear, solid or a field voxel of the cut plane. */
export function orbitState(
  v: [number, number, number],
  L: OrbitLayout,
  vol: VolumeModel,
): number {
  const ax = AXIS_INDEX[vol.cut.axis];
  if ((v[ax] - vol.cut.layer) * L.sign[ax] > 0) return VOXEL.clear;
  if (vol.cells[(v[2] * vol.ny + v[1]) * vol.nx + v[0]] !== 0)
    return VOXEL.solid;
  return v[ax] === vol.cut.layer ? VOXEL.field : VOXEL.clear;
}

export type OrbitHit = {
  state: number;
  /** The axis of the face the ray entered through (0 x, 1 y, 2 z). */
  axis: number;
  voxel: [number, number, number];
};

/** The first non-clear voxel on the ray through pixel (px, py), or null. */
export function classifyOrbit(
  px: number,
  py: number,
  L: OrbitLayout,
  vol: VolumeModel,
): OrbitHit | null {
  const o: [number, number, number] = [
    L.O0[0] + px * L.R[0] + py * L.U[0],
    L.O0[1] + px * L.R[1] + py * L.U[1],
    L.O0[2] + px * L.R[2] + py * L.U[2],
  ];
  const range = rayRange(o, L);
  if (!range) return null;
  let prev: [number, number, number] | null = null;
  const last = Math.min(range.tOut, range.tIn + MAX_ORBIT_STEPS - 1);
  for (let t = range.tIn; t <= last; t++) {
    const p = [o[0] + t * L.D[0], o[1] + t * L.D[1], o[2] + t * L.D[2]];
    const v: [number, number, number] = [
      Math.floor(p[0] / FP),
      Math.floor(p[1] / FP),
      Math.floor(p[2] / FP),
    ];
    let axis = range.axis;
    if (prev) {
      if (v[0] === prev[0] && v[1] === prev[1] && v[2] === prev[2]) continue;
      // Of the axes whose voxel changed, the boundary crossed last (the least distance past it, per unit of D).
      let best = -1;
      let bestPast = 0;
      let bestD = 1;
      for (let a = 0; a < 3; a++) {
        if (v[a] === prev[a]) continue;
        const d = Math.abs(L.D[a]);
        const past = L.D[a] > 0 ? p[a] - v[a] * FP : (v[a] + 1) * FP - 1 - p[a];
        if (best < 0 || past * bestD < bestPast * d) {
          best = a;
          bestPast = past;
          bestD = d;
        }
      }
      axis = best;
    }
    prev = v;
    const st = orbitState(v, L, vol);
    if (st !== VOXEL.clear) return { state: st, axis, voxel: v };
  }
  return null;
}

/** The tone of one pixel (0 paper .. 255 ink). */
export function toneOrbit(
  px: number,
  py: number,
  hit: OrbitHit | null,
  L: OrbitLayout,
  inp: Omit<VolumeInput, "L">,
): number {
  if (!hit) return 0;
  if (hit.state === VOXEL.field) {
    if (!inp.plane) return 0;
    const [i, j, k] = hit.voxel;
    const level = inp.plane[planeIndex(i, j, k, inp.volume)];
    if (inp.mode === "precision") return level;
    return ditherInk(level, px, py, inp.bayerN, inp.bayer) ? 255 : 0;
  }
  const f = L.face[hit.axis];
  if (f === FACE_TONE.hatch) return (px + 2 * py) % 6 === 0 ? 255 : 0;
  if (f === FACE_TONE.ink) return 255;
  return px % 2 === 0 ? 255 : 0;
}

/** Rasterise the whole internal image through the orbit camera: tones, row-major. */
export function rasterizeOrbit(
  L: OrbitLayout,
  inp: Omit<VolumeInput, "L">,
): Uint8Array {
  const out = new Uint8Array(L.width * L.height);
  for (let py = 0; py < L.height; py++)
    for (let px = 0; px < L.width; px++)
      out[py * L.width + px] = toneOrbit(
        px,
        py,
        classifyOrbit(px, py, L, inp.volume),
        L,
        inp,
      );
  return out;
}
