/**
 * The CPU reference renderer: the rules of `raster.ts` on a Canvas 2D
 * ImageData. It is the fallback when WebGL2 is unavailable and the source of
 * the golden images; it also runs headless (no canvas) for tests and exports.
 */

import { bayerMatrix } from "./bayer";
import { layout, type Layout, displayToData } from "./iso";
import {
  blockTest,
  classify,
  levels,
  overlayMask,
  rasterize,
  SURFACE,
  toneLut,
} from "./raster";
import {
  checkPlane,
  classify3d,
  FACE,
  type Layout3,
  layout3d,
  rasterizeVolume,
  type VolumeModel,
  voxelData,
} from "./volume";
import {
  classifyOrbit,
  layoutOrbit,
  type OrbitLayout,
  rasterizeOrbit,
} from "./orbit";
import type {
  FieldFrame,
  Overlay,
  Pick,
  Renderer,
  RenderOptions,
  ScaleSpec,
  SceneModel,
  Theme,
  View,
} from "./types";

export const DEFAULT_SIZE = { width: 320, height: 180 } as const;
export const DEFAULT_THEME: Theme = { ink: "#141414", paper: "#f4f1ea" };
export const BAYER_N = 8;

type Ctx2D = CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D;

/** State shared by both renderers: everything except how pixels reach the screen. */
export class RenderState {
  width: number = DEFAULT_SIZE.width;
  height: number = DEFAULT_SIZE.height;
  upscale = 1;
  scene: SceneModel | null = null;
  levelsA: Uint8Array | null = null;
  levelsB: Uint8Array | null = null;
  tracers: Float32Array | null = null;
  theme: Theme = DEFAULT_THEME;
  lut: Uint8Array = toneLut(DEFAULT_THEME.ink, DEFAULT_THEME.paper);
  view: View = { rotation: 0, zoom: 1, pan: [0, 0] };
  overlay: Overlay = { mode: "dither", compare: null, divider: 0 };
  /** The 3D view's volume (Phase 2.1), or null for the 2D scene. */
  volume: VolumeModel | null = null;
  readonly bayer = bayerMatrix(BAYER_N);

  options(opts: RenderOptions): void {
    this.width = opts.width ?? DEFAULT_SIZE.width;
    this.height = opts.height ?? DEFAULT_SIZE.height;
    if (
      !(
        Number.isInteger(this.width) &&
        Number.isInteger(this.height) &&
        this.width > 0 &&
        this.height > 0
      )
    )
      throw new Error("the internal size must be whole pixels");
    this.upscale = Math.max(1, Math.floor(opts.upscale ?? 1));
  }

  setScene(scene: SceneModel): void {
    if (scene.nz !== 1)
      throw new Error(
        `this renderer draws 2D scenes (nz = 1); the scene has nz = ${scene.nz}`,
      );
    if (scene.cells.length !== scene.nx * scene.ny * scene.nz)
      throw new Error(
        `scene cells: ${scene.cells.length} values for a ${scene.nx} x ${scene.ny} x ${scene.nz} grid`,
      );
    this.scene = scene;
  }

  private checkFrame(frame: FieldFrame): void {
    const s = this.scene;
    if (s && (frame.nx !== s.nx || frame.ny !== s.ny || frame.nz !== s.nz))
      throw new Error(
        `frame grid ${frame.nx} x ${frame.ny} does not match the scene's ${s.nx} x ${s.ny}`,
      );
  }

  setField(frame: FieldFrame | null, scale: ScaleSpec): void {
    if (frame && this.volume) checkPlane(this.volume, frame);
    else if (frame) this.checkFrame(frame);
    this.levelsA = frame ? levels(frame, scale) : null;
  }

  setVolume(v: VolumeModel | null): void {
    if (v && v.cells.length !== v.nx * v.ny * v.nz)
      throw new Error(
        `volume cells: ${v.cells.length} values for a ${v.nx} x ${v.ny} x ${v.nz} grid`,
      );
    this.volume = v;
    this.levelsA = null;
  }

  layout3(): Layout3 | null {
    const v = this.volume;
    return v
      ? layout3d(v.nx, v.ny, v.nz, this.width, this.height, this.view)
      : null;
  }

  /** The orbit camera's layout when the view has one and a volume is set. */
  layoutOrbit(): OrbitLayout | null {
    const v = this.volume;
    const view = this.view;
    return v && view.orbit
      ? layoutOrbit(v.nx, v.ny, v.nz, this.width, this.height, {
          ...view,
          orbit: view.orbit,
        })
      : null;
  }

  setOverlay(o: Overlay): void {
    if (o.compare) this.checkFrame(o.compare.frame);
    this.overlay = o;
    this.levelsB = o.compare ? levels(o.compare.frame, o.compare.scale) : null;
  }

  setTheme(t: Theme): void {
    this.lut = toneLut(t.ink, t.paper);
    this.theme = t;
  }

  layout(): Layout | null {
    const s = this.scene;
    return s ? layout(s.nx, s.ny, this.width, this.height, this.view) : null;
  }

  mask(L: Layout): Uint8Array {
    return overlayMask(
      L,
      this.tracers,
      this.scene?.probes ?? [],
      this.overlay.compare ? this.overlay.divider : null,
    );
  }

  pick(px: number, py: number): Pick | null {
    if (this.volume && this.view.orbit) {
      // The orbit view has no cell readout (the slice view gives the values); the voxel under the cursor:
      const LO = this.layoutOrbit();
      const x = Math.floor(px);
      const y = Math.floor(py);
      if (!LO || x < 0 || y < 0 || x >= this.width || y >= this.height)
        return null;
      const hit = classifyOrbit(x, y, LO, this.volume);
      return hit ? { i: hit.voxel[0], j: hit.voxel[1], k: hit.voxel[2] } : null;
    }
    if (this.volume) {
      const L3 = this.layout3();
      const x = Math.floor(px);
      const y = Math.floor(py);
      if (!L3 || x < 0 || y < 0 || x >= this.width || y >= this.height)
        return null;
      const hit = classify3d(x, y, L3, this.volume);
      if (hit.face === FACE.none) return null;
      const [i, j, k] = voxelData(hit.a, hit.b, hit.c, L3);
      return { i, j, k };
    }
    const L = this.layout();
    const s = this.scene;
    if (!L || !s) return null;
    const x = Math.floor(px);
    const y = Math.floor(py);
    if (x < 0 || y < 0 || x >= this.width || y >= this.height) return null;
    const hit = classify(x, y, L, blockTest(s.cells, L));
    if (hit.surface === SURFACE.background) return null;
    const [i, j] = displayToData(hit.a, hit.b, L);
    return { i, j, k: 0 };
  }
}

export class CpuRenderer implements Renderer {
  readonly kind = "cpu-reference" as const;
  readonly state = new RenderState();
  private target: HTMLCanvasElement | OffscreenCanvas | null = null;
  private small: HTMLCanvasElement | OffscreenCanvas | null = null;
  private last: Uint8Array | null = null;

  init(
    target: HTMLCanvasElement | OffscreenCanvas | null,
    opts: RenderOptions = {},
  ): void {
    this.state.options(opts);
    this.target = target;
    if (target) {
      target.width = this.state.width * this.state.upscale;
      target.height = this.state.height * this.state.upscale;
    }
  }

  setScene(scene: SceneModel): void {
    this.state.setScene(scene);
  }
  setField(frame: FieldFrame | null, scale: ScaleSpec): void {
    this.state.setField(frame, scale);
  }
  setTracers(tracers: Float32Array): void {
    this.state.tracers = tracers;
  }
  setTheme(t: Theme): void {
    this.state.setTheme(t);
  }
  setView(v: View): void {
    this.state.view = v;
  }
  setOverlay(o: Overlay): void {
    this.state.setOverlay(o);
  }
  setVolume(v: VolumeModel | null): void {
    this.state.setVolume(v);
  }

  /** The internal image's tones (0 paper .. 255 ink), row-major. */
  tones(): Uint8Array {
    const st = this.state;
    if (st.volume && st.view.orbit) {
      const LO = st.layoutOrbit();
      if (!LO) return new Uint8Array(st.width * st.height);
      return rasterizeOrbit(LO, {
        volume: st.volume,
        plane: st.levelsA,
        mode: st.overlay.mode,
        bayerN: BAYER_N,
        bayer: st.bayer,
      });
    }
    if (st.volume) {
      const L3 = st.layout3();
      if (!L3) return new Uint8Array(st.width * st.height);
      return rasterizeVolume({
        L: L3,
        volume: st.volume,
        plane: st.levelsA,
        mode: st.overlay.mode,
        bayerN: BAYER_N,
        bayer: st.bayer,
      });
    }
    const L = this.state.layout();
    if (!L || !st.scene) return new Uint8Array(st.width * st.height);
    return rasterize({
      L,
      cells: st.scene.cells,
      levelsA: st.levelsA,
      levelsB: st.levelsB,
      divider: st.overlay.divider,
      mode: st.overlay.mode,
      bayerN: BAYER_N,
      bayer: st.bayer,
      mask: st.mask(L),
    });
  }

  render(): void {
    const tones = this.tones();
    this.last = tones;
    const t = this.target;
    if (!t) return;
    const { width: w, height: h, lut } = this.state;
    const ctx = t.getContext("2d") as Ctx2D | null;
    if (!ctx) return;
    if (!this.small)
      this.small =
        typeof OffscreenCanvas !== "undefined"
          ? new OffscreenCanvas(w, h)
          : Object.assign(document.createElement("canvas"), {
              width: w,
              height: h,
            });
    if (this.small.width !== w || this.small.height !== h) {
      this.small.width = w;
      this.small.height = h;
    }
    const sctx = this.small.getContext("2d") as Ctx2D | null;
    if (!sctx) return;
    const img = sctx.createImageData(w, h);
    for (let p = 0; p < tones.length; p++)
      img.data.set(lut.subarray(tones[p] * 4, tones[p] * 4 + 4), p * 4);
    sctx.putImageData(img, 0, 0);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(
      this.small as CanvasImageSource,
      0,
      0,
      w * this.state.upscale,
      h * this.state.upscale,
    );
  }

  pick(px: number, py: number): Pick | null {
    return this.state.pick(px, py);
  }

  readBits(): Uint8Array {
    const tones = this.last ?? this.tones();
    return tones.map((t) => (t >= 128 ? 1 : 0));
  }

  readRgba(): Uint8Array {
    const tones = this.last ?? this.tones();
    const out = new Uint8Array(tones.length * 4);
    const lut = this.state.lut;
    for (let p = 0; p < tones.length; p++)
      out.set(lut.subarray(tones[p] * 4, tones[p] * 4 + 4), p * 4);
    return out;
  }

  dispose(): void {
    this.target = null;
    this.small = null;
    this.last = null;
  }
}
