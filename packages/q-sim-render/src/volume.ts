/**
 * The isometric 3D view of a 3D run (Phase 2.1): the voxel volume with a
 * cutaway, in the same 1-bit style as the 2D view.
 *
 * The ground plane is the run's (x, z) plane, rotated in 90° steps like the 2D
 * view; y is up. One cut plane (axis x, y or z at a layer, the slice picker's
 * choice) removes every voxel on the viewer's side of it, so the plane faces
 * the viewer: solid voxels behind it are drawn as blocks (the 2D hatch on top,
 * solid ink on the right face, stripes on the left face) and the fluid voxels
 * of the plane itself carry the field, dithered against the static Bayer map
 * (or as a grey in the Precision view). All other fluid voxels are clear.
 *
 * Projection (integers only; the WebGL shader runs the same rules): with s
 * whole pixels per half tile and voxels s pixels tall, ground point (a, b) at
 * height z pixels is drawn at sx = ox + (a − b)s, sy = oy + (a + b)s/2 − z.
 * Each pixel walks its ray from the top of the volume down: at height z it
 * meets display cell a = ⌊n/4s⌋, b = ⌊m/4s⌋ (n = A + 2B, m = 2B − A,
 * A = 2(px − ox) + 1, B = 2(py − oy) + 1 + 2z) in voxel layer c = ⌊(z − 1)/s⌋.
 * The first voxel met is the visible one: its top face when the ray came down
 * into it from above (z = (c + 1)s with the same cell one pixel higher), else a
 * side (right when the step into it moved a down, as in the 2D view).
 * A volume too large for one pixel per half tile is drawn decimated: every
 * `step`-th voxel along each axis.
 */

import { ditherInk } from "./bayer";
import { dataToDisplay, displayToData } from "./iso";
import type { FieldFrame, View } from "./types";

export type Axis = "x" | "y" | "z";
export type Cut = { axis: Axis; layer: number };

/** A 3D run as the iso view needs it. */
export type VolumeModel = {
  nx: number;
  ny: number;
  nz: number;
  /** 1 = solid, per voxel, index (k * ny + j) * nx + i (the frames' order). */
  cells: Uint8Array;
  cut: Cut;
};

export type Layout3 = {
  width: number;
  height: number;
  /** Displayed ground extent (rotated, decimated): a and b. */
  NA: number;
  NB: number;
  /** Voxel layers (decimated ny). */
  layers: number;
  /** Decimated ground grid before rotation: x and z. */
  gnx: number;
  gnz: number;
  rotation: 0 | 1 | 2 | 3;
  /** Pixels per half tile and per voxel height. */
  s: number;
  ox: number;
  oy: number;
  /** Decimation: every step-th voxel. */
  step: number;
  /** +1 when a larger x (index 0) / z (index 2) moves toward the viewer, else −1; y is +1. */
  sign: [number, number, number];
};

const MARGIN = 4;
/** Ray-march bound (layers · s) the shader loops to. */
export const MAX_VOLUME_HEIGHT = 1024;
export const VOXEL = { clear: 0, solid: 1, field: 2 } as const;

/** Fit the volume (whole pixels per half tile, decimating when even 1 pixel is too many), then apply the view. */
export function layout3d(
  nx: number,
  ny: number,
  nz: number,
  width: number,
  height: number,
  view: View,
): Layout3 {
  if (!(Number.isInteger(view.zoom) && view.zoom >= 1))
    throw new Error("zoom must be a whole number >= 1");
  if (!view.pan.every(Number.isInteger))
    throw new Error("pan must be whole pixels");
  const r = view.rotation;
  const fits = (gx: number, gy: number, gz: number, s: number) =>
    (gx + gz) * s <= width - 2 * MARGIN &&
    ((gx + gz) * s) / 2 + gy * s <= height - 2 * MARGIN &&
    gy * s <= MAX_VOLUME_HEIGHT;
  let step = 1;
  const dims = (f: number) =>
    [Math.ceil(nx / f), Math.ceil(ny / f), Math.ceil(nz / f)] as const;
  while (!fits(...dims(step), 1) && step < 64) step++;
  const [gnx, gny, gnz] = dims(step);
  let s = 1;
  while (fits(gnx, gny, gnz, s + 1)) s++;
  s *= view.zoom;
  const NA = r % 2 === 0 ? gnx : gnz;
  const NB = r % 2 === 0 ? gnz : gnx;
  const span = NA + NB;
  const ox = Math.floor(width / 2 - ((NA - NB) * s) / 2) + view.pan[0];
  const oy = Math.floor((height - (span * s) / 2 + gny * s) / 2) + view.pan[1];
  const L0 = { rotation: r, nx: gnx, ny: gnz };
  const toward = (dx: number, dz: number) => {
    const [a0, b0] = dataToDisplay(1, 1, L0);
    const [a1, b1] = dataToDisplay(1 + dx, 1 + dz, L0);
    return a1 + b1 - (a0 + b0) > 0 ? 1 : -1;
  };
  return {
    width,
    height,
    NA,
    NB,
    layers: gny,
    gnx,
    gnz,
    rotation: r,
    s,
    ox,
    oy,
    step,
    sign: [toward(1, 0), 1, toward(0, 1)],
  };
}

/** Display voxel (a, b, c) to data voxel (i, j, k) (full resolution). */
export function voxelData(
  a: number,
  b: number,
  c: number,
  L: Layout3,
): [number, number, number] {
  const [id, kd] = displayToData(a, b, {
    rotation: L.rotation,
    nx: L.gnx,
    ny: L.gnz,
  });
  return [id * L.step, c * L.step, kd * L.step];
}

const AXIS_INDEX: Record<Axis, 0 | 1 | 2> = { x: 0, y: 1, z: 2 };

/** What a voxel is in the cutaway view: clear, a solid block, or a field voxel of the cut plane. */
export function voxelState(
  a: number,
  b: number,
  c: number,
  L: Layout3,
  v: VolumeModel,
): number {
  if (a < 0 || b < 0 || c < 0 || a >= L.NA || b >= L.NB || c >= L.layers)
    return VOXEL.clear;
  const [i, j, k] = voxelData(a, b, c, L);
  if (i >= v.nx || j >= v.ny || k >= v.nz) return VOXEL.clear;
  const ax = AXIS_INDEX[v.cut.axis];
  const coord = Math.floor([i, j, k][ax] / L.step);
  const plane = Math.floor(v.cut.layer / L.step);
  if ((coord - plane) * L.sign[ax] > 0) return VOXEL.clear;
  if (v.cells[(k * v.ny + j) * v.nx + i] !== 0) return VOXEL.solid;
  return coord === plane ? VOXEL.field : VOXEL.clear;
}

/** Where on the cut plane's field a data voxel's value is (the served slice's order). */
export function planeIndex(
  i: number,
  j: number,
  k: number,
  v: Pick<VolumeModel, "nx" | "ny" | "cut">,
): number {
  if (v.cut.axis === "z") return j * v.nx + i;
  if (v.cut.axis === "y") return k * v.nx + i;
  return k * v.ny + j;
}

/** Slice dimensions (width, height, layers) for an axis, as the frame API serves them. */
export function sliceDims(
  nx: number,
  ny: number,
  nz: number,
  axis: Axis,
): [number, number, number] {
  if (axis === "z") return [nx, ny, nz];
  if (axis === "y") return [nx, nz, ny];
  return [ny, nz, nx];
}

export const FACE = { none: 0, top: 1, right: 2, left: 3 } as const;
export type VoxelHit = {
  face: number;
  state: number;
  a: number;
  b: number;
  c: number;
};

/** The voxel and face the ray through pixel (px, py) meets first. */
export function classify3d(
  px: number,
  py: number,
  L: Layout3,
  v: VolumeModel,
): VoxelHit {
  const A = 2 * (px - L.ox) + 1;
  const B0 = 2 * (py - L.oy) + 1;
  const q = 4 * L.s;
  let pa = Number.NaN;
  let pb = Number.NaN;
  for (let z = L.layers * L.s; z > 0; z--) {
    const B = B0 + 2 * z;
    const n = A + 2 * B;
    const m = 2 * B - A;
    const a = n < 0 ? -1 : Math.floor(n / q);
    const b = m < 0 ? -1 : Math.floor(m / q);
    const c = Math.floor((z - 1) / L.s);
    const st = voxelState(a, b, c, L, v);
    if (st !== VOXEL.clear) {
      const fromAbove =
        z === (c + 1) * L.s && (Number.isNaN(pa) || (pa === a && pb === b));
      const face = fromAbove ? FACE.top : pa > a ? FACE.right : FACE.left;
      return { face, state: st, a, b, c };
    }
    pa = a;
    pb = b;
  }
  return { face: FACE.none, state: VOXEL.clear, a: -1, b: -1, c: -1 };
}

export type VolumeInput = {
  L: Layout3;
  volume: VolumeModel;
  /** Levels (0..255) of the cut plane's field, in the slice's order, or null. */
  plane: Uint8Array | null;
  mode: "dither" | "precision";
  bayerN: number;
  bayer: Uint8Array;
};

/** The tone of one pixel (0 paper .. 255 ink). */
export function tone3d(
  px: number,
  py: number,
  hit: VoxelHit,
  inp: VolumeInput,
): number {
  if (hit.face === FACE.none) return 0;
  if (hit.state === VOXEL.field) {
    if (!inp.plane) return 0;
    const [i, j, k] = voxelData(hit.a, hit.b, hit.c, inp.L);
    const level = inp.plane[planeIndex(i, j, k, inp.volume)];
    if (inp.mode === "precision") return level;
    return ditherInk(level, px, py, inp.bayerN, inp.bayer) ? 255 : 0;
  }
  if (hit.face === FACE.top) return (px + 2 * py) % 6 === 0 ? 255 : 0;
  if (hit.face === FACE.right) return 255;
  return px % 2 === 0 ? 255 : 0;
}

/** Rasterise the whole internal image of a volume: tones, row-major. */
export function rasterizeVolume(inp: VolumeInput): Uint8Array {
  const { L } = inp;
  const out = new Uint8Array(L.width * L.height);
  for (let py = 0; py < L.height; py++)
    for (let px = 0; px < L.width; px++)
      out[py * L.width + px] = tone3d(
        px,
        py,
        classify3d(px, py, L, inp.volume),
        inp,
      );
  return out;
}

/** Check a plane frame against a volume's cut (the slice the frame API served for it). */
export function checkPlane(v: VolumeModel, frame: FieldFrame): void {
  const [w, h, layers] = sliceDims(v.nx, v.ny, v.nz, v.cut.axis);
  if (frame.nx !== w || frame.ny !== h || frame.nz !== 1)
    throw new Error(
      `the cut plane's frame is ${frame.nx} x ${frame.ny} x ${frame.nz}; a ${v.cut.axis} slice of this volume is ${w} x ${h}`,
    );
  if (
    !(Number.isInteger(v.cut.layer) && v.cut.layer >= 0 && v.cut.layer < layers)
  )
    throw new Error(`cut layer ${v.cut.layer} is outside 0..${layers - 1}`);
}
