/**
 * @qstudio/q-sim-render: the Simulation window's 1-bit isometric renderer
 * (PLAN.md §14). Two renderers behind one interface: `webgl2-1bit` and the
 * CPU reference (the fallback and the source of the golden images). Every
 * pattern is procedural and original; the package ships no assets.
 */

import { CpuRenderer } from "./cpu";
import type { Renderer, RenderOptions } from "./types";
import { WebGLRenderer, WebGLUnavailable } from "./webgl";

export * from "./bayer";
export {
  BAYER_N,
  CpuRenderer,
  DEFAULT_SIZE,
  DEFAULT_THEME,
  RenderState,
} from "./cpu";
export * from "./iso";
export * from "./legend";
export * from "./orbit";
export * from "./png";
export * from "./raster";
export * from "./scenes";
export * from "./tracers";
export * from "./types";
export * from "./volume";
export { WebGLRenderer, WebGLUnavailable } from "./webgl";

export type Created = { renderer: Renderer; fallback: string | null };

/**
 * The WebGL2 renderer when it can start on `canvas`, else the CPU reference
 * with the reason. A canvas that gave out a WebGL2 context cannot give a 2D
 * one, so after a WebGL failure `cpuCanvas()` supplies a fresh canvas.
 */
export function createRenderer(
  canvas: HTMLCanvasElement,
  opts: RenderOptions,
  prefer: "webgl2-1bit" | "cpu-reference" = "webgl2-1bit",
  cpuCanvas: () => HTMLCanvasElement = () => canvas,
): Created {
  if (prefer === "webgl2-1bit") {
    const gl = new WebGLRenderer();
    try {
      gl.init(canvas, opts);
      return { renderer: gl, fallback: null };
    } catch (e) {
      gl.dispose();
      const reason =
        e instanceof WebGLUnavailable
          ? e.message
          : `WebGL2 failed: ${(e as Error).message}`;
      const cpu = new CpuRenderer();
      cpu.init(cpuCanvas(), opts);
      return { renderer: cpu, fallback: reason };
    }
  }
  const cpu = new CpuRenderer();
  cpu.init(canvas, opts);
  return { renderer: cpu, fallback: null };
}
