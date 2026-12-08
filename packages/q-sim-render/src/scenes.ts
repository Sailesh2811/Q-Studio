/**
 * Small, deterministic test scenes: the golden images (CPU reference), the
 * WebGL/CPU parity check in the browser and the dev page all draw these.
 * Fields are analytic (no solver output), so a scene never changes unless
 * the code here does.
 */

import { CpuRenderer } from "./cpu";
import { encodePng } from "./png";
import { toneLut } from "./raster";
import { type Axis, sliceDims, type VolumeModel } from "./volume";
import type {
  FieldFrame,
  Overlay,
  ScaleSpec,
  SceneModel,
  Theme,
  View,
} from "./types";

export type TestScene = {
  name: string;
  scene: SceneModel;
  field: FieldFrame | null;
  scale: ScaleSpec;
  view: View;
  overlay: Overlay;
  tracers: Float32Array | null;
};

const VIEW: View = { rotation: 0, zoom: 1, pan: [0, 0] };
const FIXED: ScaleSpec = { offset: 0, scale: 1 / 255, mode: "fixed" };
const DITHER: Overlay = { mode: "dither", compare: null, divider: 0 };

function grid(
  nx: number,
  ny: number,
  solid: (i: number, j: number) => boolean,
): SceneModel {
  const cells = new Uint8Array(nx * ny);
  for (let j = 0; j < ny; j++)
    for (let i = 0; i < nx; i++) cells[j * nx + i] = solid(i, j) ? 1 : 0;
  return { nx, ny, nz: 1, cells, probes: [], dx: { value: 1e-3, unit: "m" } };
}

function field(
  nx: number,
  ny: number,
  f: (x: number, y: number) => number,
  name = "T",
  unit = "K",
): FieldFrame {
  const values = new Float32Array(nx * ny);
  for (let j = 0; j < ny; j++)
    for (let i = 0; i < nx; i++)
      values[j * nx + i] = f((i + 0.5) / nx, (j + 0.5) / ny);
  return { nx, ny, nz: 1, values, field: name, unit };
}

export function testScenes(): TestScene[] {
  const ramp = grid(16, 16, () => false);
  const cavity = grid(
    32,
    32,
    (i, j) => i === 0 || j === 0 || i === 31 || j === 31,
  );
  const channel = grid(
    24,
    16,
    (i, j) => j === 0 || j === 15 || (i >= 8 && i <= 10 && j >= 6 && j <= 9),
  );
  const cylinder = grid(64, 48, (i, j) => (i - 20) ** 2 + (j - 24) ** 2 <= 36);
  cylinder.probes = [
    { i: 40, j: 24, k: 0, label: "wake" },
    { i: 10, j: 10, k: 0, label: "inlet" },
  ];
  const tracers = new Float32Array([
    4.5, 4.5, 6.2, 8.1, 12.0, 3.3, 18.7, 12.2, 20.1, 7.7, 2.2, 11.9,
  ]);
  return [
    {
      name: "ramp-16",
      scene: ramp,
      field: field(16, 16, (x) => x),
      scale: FIXED,
      view: VIEW,
      overlay: DITHER,
      tracers: null,
    },
    {
      name: "cavity-32",
      scene: cavity,
      field: field(32, 32, (x, y) => Math.hypot(x - 0.5, y - 0.5) * 1.4),
      scale: FIXED,
      view: VIEW,
      overlay: DITHER,
      tracers: null,
    },
    {
      name: "channel-24x16-tracers",
      scene: channel,
      field: field(24, 16, (_x, y) => 4 * y * (1 - y)),
      scale: FIXED,
      view: VIEW,
      overlay: DITHER,
      tracers,
    },
    {
      name: "cylinder-64x48-rot1-probes",
      scene: cylinder,
      field: field(
        64,
        48,
        (x, y) => 0.5 + 0.5 * Math.sin(6 * x) * Math.cos(4 * y),
      ),
      scale: FIXED,
      view: { rotation: 1, zoom: 1, pan: [0, 0] },
      overlay: DITHER,
      tracers: null,
    },
    {
      name: "compare-32",
      scene: cavity,
      field: field(32, 32, (x) => x),
      scale: FIXED,
      view: VIEW,
      overlay: {
        mode: "dither",
        compare: { frame: field(32, 32, (_x, y) => y), scale: FIXED },
        divider: 80,
      },
      tracers: null,
    },
    {
      name: "precision-24x16",
      scene: channel,
      field: field(24, 16, (x, y) => x * y),
      scale: FIXED,
      view: VIEW,
      overlay: { mode: "precision", compare: null, divider: 0 },
      tracers: null,
    },
  ];
}

/** Draw a test scene with the CPU reference (headless): its tones and its PNG. */
export function renderTestScene(
  s: TestScene,
  theme: Theme,
  width = 160,
  height = 90,
): { tones: Uint8Array; png: Uint8Array } {
  const r = new CpuRenderer();
  r.init(null, { width, height });
  r.setScene(s.scene);
  r.setTheme(theme);
  r.setView(s.view);
  r.setField(s.field, s.scale);
  r.setOverlay(s.overlay);
  if (s.tracers) r.setTracers(s.tracers);
  const tones = r.tones();
  return {
    tones,
    png: encodePng(width, height, tones, toneLut(theme.ink, theme.paper), {
      "qstudio:scene": s.name,
    }),
  };
}

// -- 3D (Phase 2.1): the isometric volume view ------------------------------------------------

export type VolumeTestScene = {
  name: string;
  volume: VolumeModel;
  plane: FieldFrame | null;
  scale: ScaleSpec;
  view: View;
  mode: "dither" | "precision";
};

/** A closed box (one-voxel walls) with a block standing on its floor: the lid-driven and heated cubes' shape. */
function box3d(nx: number, ny: number, nz: number): Uint8Array {
  const cells = new Uint8Array(nx * ny * nz);
  for (let k = 0; k < nz; k++)
    for (let j = 0; j < ny; j++)
      for (let i = 0; i < nx; i++) {
        const wall =
          i === 0 ||
          j === 0 ||
          k === 0 ||
          i === nx - 1 ||
          j === ny - 1 ||
          k === nz - 1;
        const block = i >= 3 && i <= 5 && j >= 1 && j <= 3 && k >= 3 && k <= 5;
        cells[(k * ny + j) * nx + i] = wall || block ? 1 : 0;
      }
  return cells;
}

/** An analytic field on a cut plane, in the served slice's order. */
function planeField(
  v: VolumeModel,
  f: (u: number, w: number) => number,
): FieldFrame {
  const [w, h] = sliceDims(v.nx, v.ny, v.nz, v.cut.axis);
  const values = new Float32Array(w * h);
  for (let r = 0; r < h; r++)
    for (let c = 0; c < w; c++)
      values[r * w + c] = f((c + 0.5) / w, (r + 0.5) / h);
  return { nx: w, ny: h, nz: 1, values, field: "T", unit: "K" };
}

export function volumeTestScenes(): VolumeTestScene[] {
  const make = (axis: Axis, layer: number): VolumeModel => ({
    nx: 14,
    ny: 10,
    nz: 12,
    cells: box3d(14, 10, 12),
    cut: { axis, layer },
  });
  const zCut = make("z", 6);
  const xCut = make("x", 7);
  const yCut = make("y", 5);
  return [
    {
      name: "volume-z-cut",
      volume: zCut,
      plane: planeField(zCut, (u, w) => Math.hypot(u - 0.5, w - 0.5) * 1.4),
      scale: FIXED,
      view: VIEW,
      mode: "dither",
    },
    {
      name: "volume-x-cut-rot1",
      volume: xCut,
      plane: planeField(xCut, (u) => u),
      scale: FIXED,
      view: { rotation: 1, zoom: 1, pan: [0, 0] },
      mode: "dither",
    },
    {
      name: "volume-y-cut-precision",
      volume: yCut,
      plane: planeField(yCut, (u, w) => u * w),
      scale: FIXED,
      view: VIEW,
      mode: "precision",
    },
  ];
}

/**
 * The orbit camera (`orbit.ts`): the same box seen from free angles, each cut
 * axis, from below, zoomed and panned, and in the Precision view.
 */
export function orbitTestScenes(): VolumeTestScene[] {
  const [zCut, xCut, yCut] = volumeTestScenes();
  const at = (
    yaw: number,
    pitch: number,
    zoom = 1,
    pan: [number, number] = [0, 0],
  ): View => ({
    rotation: 0,
    zoom,
    pan,
    orbit: { yaw, pitch },
  });
  return [
    { ...zCut, name: "orbit-z-cut-yaw30", view: at(30, 25) },
    { ...xCut, name: "orbit-x-cut-yaw200-below", view: at(200, -20) },
    {
      ...yCut,
      name: "orbit-y-cut-precision-zoom2",
      view: at(310, 60, 2, [6, -4]),
    },
  ];
}

/** Draw a volume test scene with the CPU reference (headless). */
export function renderVolumeScene(
  s: VolumeTestScene,
  theme: Theme,
  width = 160,
  height = 90,
): { tones: Uint8Array; png: Uint8Array } {
  const r = new CpuRenderer();
  r.init(null, { width, height });
  r.setVolume(s.volume);
  r.setTheme(theme);
  r.setView(s.view);
  r.setOverlay({ mode: s.mode, compare: null, divider: 0 });
  r.setField(s.plane, s.scale);
  const tones = r.tones();
  return {
    tones,
    png: encodePng(width, height, tones, toneLut(theme.ink, theme.paper), {
      "qstudio:scene": s.name,
    }),
  };
}
