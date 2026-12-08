/**
 * The data model and the renderer interface (PLAN.md §14).
 *
 * The model is 3D-ready: a scene is a voxel grid `(nx, ny, nz)` with cell
 * index `(k * ny + j) * nx + i`, x fastest (the frames' row-major `[y][x]`
 * order). A 2D scene has `nz = 1`; `setScene` refuses `nz > 1` with a reason.
 * A 3D run (Phase 2.1) is drawn either as a 2D scene of one slice (the slice
 * view) or through `setVolume` (the isometric 3D view, `volume.ts`).
 */

import type { VolumeModel } from "./volume";

/** Cell types of a scene. 0 is fluid; anything else is drawn as a block. */
export const CELL = { fluid: 0, solid: 1 } as const;

export type Probe = { i: number; j: number; k: number; label: string };

export type SceneModel = {
  nx: number;
  ny: number;
  /** 1 for every scene the 2D solvers produce. */
  nz: number;
  /** One cell type per voxel (`CELL`), length nx * ny * nz. */
  cells: Uint8Array;
  probes: Probe[];
  /** Grid spacing, for readouts. */
  dx?: { value: number; unit: string };
};

/** One frame of one field, as stored: display uint8 or raw float32, x fastest. */
export type FieldFrame = {
  nx: number;
  ny: number;
  nz: number;
  values: Uint8Array | Float32Array;
  field: string;
  unit: string | null;
  /** uint8 frames: value = offset + q * scale (the manifest's display scale). */
  encoding?: { scale: number; offset: number };
};

/**
 * How values map to ink density. The range is explicit and never changes
 * between frames by itself: `fixed` is the run's stored range (the
 * manifest's display scale/offset), `auto` a range the viewer chose.
 * For uint8 frames: value = offset + q * scale.
 */
export type ScaleSpec = {
  offset: number;
  scale: number;
  mode: "fixed" | "auto";
};

export type Theme = { ink: string; paper: string };

export type View = {
  rotation: 0 | 1 | 2 | 3;
  /** Integer zoom (1 = fit). */
  zoom: number;
  /** Whole internal pixels. */
  pan: [number, number];
  /**
   * The 3D view's orbit camera (degrees, `orbit.ts`): set, the volume is drawn from this yaw and pitch and
   * `rotation` is not used; unset, the isometric view in 90° steps (`volume.ts`). The 2D scene ignores it.
   */
  orbit?: { yaw: number; pitch: number };
};

/** `dither`: two colours only. `precision`: a smooth, labelled greyscale heatmap of the same data. */
export type RenderMode = "dither" | "precision";

export type Overlay = {
  mode: RenderMode;
  /** A second field drawn right of the divider (compare mode), or null. */
  compare: { frame: FieldFrame; scale: ScaleSpec } | null;
  /** The divider's column in internal pixels (compare mode only). */
  divider: number;
};

export type RenderOptions = {
  /** Internal (offscreen) resolution; default 320 x 180. */
  width?: number;
  height?: number;
  /** Integer upscale factor to the canvas backing store; default: the largest that fits the canvas. */
  upscale?: number;
};

export type Pick = { i: number; j: number; k: number };

export type RendererKind = "webgl2-1bit" | "cpu-reference";

export interface Renderer {
  readonly kind: RendererKind;
  init(target: HTMLCanvasElement | OffscreenCanvas, opts: RenderOptions): void;
  /** Grid (nx, ny, nz = 1), blocks, probes. */
  setScene(scene: SceneModel): void;
  /** u8 or f32 values, explicit range, units. */
  setField(frame: FieldFrame | null, scale: ScaleSpec): void;
  /** Positions (x0, y0, x1, y1, ...) in cell units, advanced on the CPU from the real velocity field. */
  setTracers(tracers: Float32Array): void;
  setTheme(t: Theme): void;
  setView(v: View): void;
  setOverlay(o: Overlay): void;
  /**
   * The isometric 3D view (Phase 2.1): a voxel volume with a cut plane, or null for the 2D scene. While a
   * volume is set, `setField` takes the cut plane's slice (as the frame API serves it) and the scene,
   * tracers and overlays are not drawn.
   */
  setVolume(v: VolumeModel | null): void;
  render(): void;
  /** The cell under internal pixel (px, py), for the exact readout. */
  pick(px: number, py: number): Pick | null;
  /** The internal image as bits (1 = ink), after the last render (tests, parity checks). */
  readBits(): Uint8Array;
  /** The internal image as RGBA, top row first, after the last render (parity checks). */
  readRgba(): Uint8Array;
  dispose(): void;
}
