/**
 * Dev-only page for the 1-bit renderer (served at /dev/sim-render by
 * `npm run dev`; not part of the production build).
 *
 * Default: every test scene drawn by the WebGL2 renderer and the CPU
 * reference side by side, with the number of pixels where they differ
 * (`window.__simParity`; e2e/sim-render.spec.ts expects 0).
 * `?fps=<seconds>`: a 128 x 128 field with 400 tracers, redrawn every
 * animation frame for that long; `window.__simFps` holds the frame
 * intervals and the renderer kind.
 */
import {
  CpuRenderer,
  DEFAULT_THEME,
  type Renderer,
  TracerSet,
  WebGLRenderer,
  createRenderer,
  displayStep,
  orbitTestScenes,
  testScenes,
  volumeTestScenes,
} from "@qstudio/q-sim-render";
import { createRoot } from "react-dom/client";
import "../src/styles/index.css";

type Parity = {
  name: string;
  webgl: boolean;
  diff: number;
  pixels: number;
  error?: string;
};
const w = window as unknown as {
  __simParity?: Parity[];
  __simFps?: { kind: string; intervals: number[]; fallback: string | null };
};

const params = new URLSearchParams(location.search);
const fpsSeconds = Number(params.get("fps") ?? 0);
const SIZE = { width: 160, height: 90, upscale: 3 };

function parity(root: HTMLElement): void {
  const results: Parity[] = [];
  const scenes = [
    ...testScenes().map((s) => ({
      name: s.name,
      setup: (r: Renderer) => {
        r.setScene(s.scene);
        r.setTheme(DEFAULT_THEME);
        r.setView(s.view);
        r.setField(s.field, s.scale);
        r.setOverlay(s.overlay);
        if (s.tracers) r.setTracers(s.tracers);
        r.render();
      },
    })),
    // The 3D view (Phase 2.1): the isometric and orbit shaders against the CPU reference.
    ...[...volumeTestScenes(), ...orbitTestScenes()].map((s) => ({
      name: s.name,
      setup: (r: Renderer) => {
        r.setVolume(s.volume);
        r.setTheme(DEFAULT_THEME);
        r.setView(s.view);
        r.setOverlay({ mode: s.mode, compare: null, divider: 0 });
        r.setField(s.plane, s.scale);
        r.render();
      },
    })),
  ];
  for (const s of scenes) {
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:12px;align-items:center;margin:8px";
    const glCanvas = document.createElement("canvas");
    const cpuCanvas = document.createElement("canvas");
    for (const c of [glCanvas, cpuCanvas]) {
      c.className = "sim-canvas";
      c.style.width = `${SIZE.width * 2}px`;
      c.style.height = `${SIZE.height * 2}px`;
    }
    const label = document.createElement("code");
    row.append(glCanvas, cpuCanvas, label);
    root.append(row);
    const setup = s.setup;
    const cpu = new CpuRenderer();
    cpu.init(cpuCanvas, SIZE);
    setup(cpu);
    const ref = cpu.readRgba();
    const gl = new WebGLRenderer();
    try {
      gl.init(glCanvas, SIZE);
      setup(gl);
      const got = gl.readRgba();
      let diff = 0;
      for (let p = 0; p < ref.length; p += 4)
        if (
          got[p] !== ref[p] ||
          got[p + 1] !== ref[p + 1] ||
          got[p + 2] !== ref[p + 2]
        )
          diff++;
      results.push({ name: s.name, webgl: true, diff, pixels: ref.length / 4 });
      label.textContent = `${s.name}: ${diff} of ${ref.length / 4} pixels differ (RGB)`;
    } catch (e) {
      results.push({
        name: s.name,
        webgl: false,
        diff: -1,
        pixels: ref.length / 4,
        error: (e as Error).message,
      });
      label.textContent = `${s.name}: WebGL2 unavailable (${(e as Error).message})`;
    }
  }
  w.__simParity = results;
}

function fps(root: HTMLElement, seconds: number): void {
  const n = 128;
  const canvas = document.createElement("canvas");
  canvas.className = "sim-canvas";
  canvas.style.width = "960px";
  canvas.style.height = "540px";
  root.append(canvas);
  const prefer = params.get("cpu") ? "cpu-reference" : "webgl2-1bit";
  const { renderer, fallback } = createRenderer(
    canvas,
    { width: 320, height: 180, upscale: 3 },
    prefer,
  );
  const cells = new Uint8Array(n * n);
  for (let j = 0; j < n; j++)
    for (let i = 0; i < n; i++)
      if (i === 0 || j === 0 || i === n - 1 || j === n - 1)
        cells[j * n + i] = 1;
  const ux = new Float32Array(n * n);
  const uy = new Float32Array(n * n);
  const values = new Uint8Array(n * n);
  for (let j = 0; j < n; j++)
    for (let i = 0; i < n; i++) {
      const x = (i + 0.5) / n - 0.5;
      const y = (j + 0.5) / n - 0.5;
      ux[j * n + i] = -y;
      uy[j * n + i] = x;
      values[j * n + i] = Math.round(255 * Math.min(1, Math.hypot(x, y) * 2));
    }
  renderer.setScene({ nx: n, ny: n, nz: 1, cells, probes: [] });
  renderer.setTheme(DEFAULT_THEME);
  renderer.setView({ rotation: 0, zoom: 1, pan: [0, 0] });
  const field = { nx: n, ny: n, ux, uy, solid: cells };
  const tracers = new TracerSet(400, field, 3);
  const h = displayStep(field);
  const intervals: number[] = [];
  let last = performance.now();
  const end = last + seconds * 1000;
  let frame = 0;
  const tick = (now: number) => {
    intervals.push(now - last);
    last = now;
    // a new field every frame (the worst case: playback at display rate)
    values[frame % values.length] ^= 1;
    renderer.setField(
      {
        nx: n,
        ny: n,
        nz: 1,
        values,
        field: "T",
        unit: "K",
        encoding: { scale: 1, offset: 0 },
      },
      { offset: 0, scale: 1, mode: "fixed" },
    );
    tracers.step(h);
    renderer.setTracers(tracers.positions);
    renderer.render();
    frame++;
    if (now < end) requestAnimationFrame(tick);
    else
      w.__simFps = {
        kind: renderer.kind,
        intervals: intervals.slice(1),
        fallback,
      };
  };
  requestAnimationFrame(tick);
}

function App() {
  return (
    <div
      style={{
        padding: 16,
        background: "#242424",
        color: "#dedede",
        minHeight: "100vh",
      }}
      ref={(el) => {
        if (!el || el.dataset.ready) return;
        el.dataset.ready = "1";
        if (fpsSeconds > 0) fps(el, fpsSeconds);
        else parity(el);
      }}
    />
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<App />);
