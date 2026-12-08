import { cn } from "@/lib/cn";
import {
  type FrameSet,
  type Manifest,
  type ManifestField,
  type SimTarget,
  downloadExport,
  fieldLabel,
  formatQuantity,
  framesUrl,
  listFrames,
  saveBlob,
  unitLabel,
} from "@/lib/simulation";
import {
  type Axis,
  CpuRenderer,
  DEFAULT_ORBIT,
  DEFAULT_THEME,
  type FieldFrame,
  type Orbit,
  type Overlay,
  type Renderer,
  type RendererKind,
  type ScaleSpec,
  type SceneModel,
  SwapGate,
  type Theme,
  TracerSet,
  tracerCount,
  type VelocityField,
  WebGLRenderer,
  displayStep,
  encodePng,
  legendSteps,
  normalizeOrbit,
  swapTheme,
  swatchTones,
  sliceDims,
  toneLut,
  type VolumeModel,
} from "@qstudio/q-sim-render";
import {
  ChevronFirst,
  ChevronLast,
  Pause,
  Play,
  RotateCw,
  SkipBack,
  SkipForward,
} from "lucide-react";
import {
  type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { FrameLoader } from "./frame-loader";

/** The renderer's internal (offscreen) resolution (PLAN.md §14). */
export const INTERNAL = { width: 320, height: 180 } as const;
/** Expanded window: the height kept for the title, playback rows and timeline below the canvas (CSS px). */
const EXPANDED_CHROME = 230;
/** Playback rate at 1x, frames per second. */
const BASE_FPS = 8;
/** Largest range request, in bytes (a chunk of frames of one field). */
const CHUNK_BYTES = 2_000_000;
const SPEEDS = [0.5, 1, 2, 4] as const;

type Props = {
  target: SimTarget;
  /** Which renderer to try first (the CPU reference is the fallback). */
  prefer?: RendererKind;
  /** Overrides the media query (tests). */
  reducedMotion?: boolean;
  /** Overrides the worker-backed loader (tests). */
  loader?: FrameLoader;
  /** The window fills the screen: the canvas may grow to the height left for it. */
  expanded?: boolean;
};

type FieldCache = { data: Uint8Array; loaded: Uint8Array };

/** The ink and paper tokens of the current app theme (styles/index.css). */
function readTheme(): Theme {
  if (typeof document === "undefined") return DEFAULT_THEME;
  const s = getComputedStyle(document.documentElement);
  const ink = s.getPropertyValue("--sim-ink").trim();
  const paper = s.getPropertyValue("--sim-paper").trim();
  return ink && paper ? { ink, paper } : DEFAULT_THEME;
}

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(
    () =>
      typeof window !== "undefined" &&
      !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches,
  );
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!mq) return;
    const on = () => setReduced(mq.matches);
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, []);
  return reduced;
}

const preferredField = (m: Manifest, want?: string) =>
  (want && m.fields.find((f) => f.name === want)?.name) ??
  m.fields.find((f) => ["T", "theta", "c"].includes(f.name))?.name ??
  m.fields[0]?.name ??
  "";

export function SimulationView({
  target,
  prefer = "webgl2-1bit",
  reducedMotion: reducedProp,
  loader: loaderProp,
  expanded = false,
}: Props) {
  const mediaReduced = usePrefersReducedMotion();
  const reduced = reducedProp ?? mediaReduced;
  const loader = useMemo(() => loaderProp ?? new FrameLoader(), [loaderProp]);
  useEffect(() => () => loader.dispose(), [loader]);

  // -- the run's frame sets ----------------------------------------------------------------------
  const [sets, setSets] = useState<FrameSet[] | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [node, setNode] = useState<string | null>(target.node ?? null);
  useEffect(() => {
    let live = true;
    setSets(null);
    setError(null);
    listFrames(target.runId, target.projectId)
      .then((r) => {
        if (!live) return;
        setStatus(r.status);
        setSets(r.sets);
        setNode((n) =>
          n && r.sets.some((s) => s.node === n) ? n : (r.sets[0]?.node ?? null),
        );
      })
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [target.runId, target.projectId]);
  const set = sets?.find((s) => s.node === node) ?? null;
  const m = set?.manifest ?? null;
  // A 3D run (Phase 2.1) is shown one axis-aligned slice at a time (the slice view), or as an isometric volume
  // cut at that slice (the 3D view). Every frame request then asks for the slice: nx and ny below are its size.
  const nz = m?.grid.nz ?? 1;
  const is3d = nz > 1;
  const [axis, setAxis] = useState<Axis>("z");
  const [layer, setLayer] = useState(0);
  const [view3d, setView3d] = useState<"slice" | "iso">("slice");
  const [sx, sy, layers] = m
    ? is3d
      ? sliceDims(m.grid.nx, m.grid.ny, nz, axis)
      : [m.grid.nx, m.grid.ny, 1]
    : [0, 0, 1];
  const nx = sx;
  const ny = sy;
  const cells = nx * ny;
  const count = m?.frames.count ?? 0;
  const sliceQ = useMemo(
    () => (is3d ? { axis, layer } : {}),
    [is3d, axis, layer],
  );
  const iso = is3d && view3d === "iso";

  // -- the frames --------------------------------------------------------------------------------
  const [field, setField] = useState("");
  const [compareField, setCompareField] = useState<string | null>(null);
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1);
  const [solid, setSolid] = useState<Uint8Array | null>(null);
  const [volumeCells, setVolumeCells] = useState<Uint8Array | null>(null);
  const cache = useRef(new Map<string, FieldCache>());
  const [loadedVersion, setLoadedVersion] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);

  // A new frame set: reset everything that belonged to the old one.
  // biome-ignore lint/correctness/useExhaustiveDependencies: once per frame set: m changes when the run's frame set does
  useEffect(() => {
    setCompareField(null);
    setVolumeCells(null);
    if (!m) return;
    setField(preferredField(m, target.field));
    const steady = m.frames.steady_index ?? Math.max(0, m.frames.count - 1);
    // Reduced motion: no playback; open on the steady (or last) frame (PLAN.md §21).
    setIndex(reduced ? steady : 0);
    setPlaying(!reduced && m.frames.count > 1);
    if ((m.grid.nz ?? 1) > 1) {
      // 3D: open on the middle z slice; the 3D view needs the whole voxel mask.
      setAxis("z");
      setLayer(Math.floor(m.grid.nz / 2));
      let live = true;
      loader
        .get(
          framesUrl(target.runId, "/solid", {
            node: set?.node,
            project_id: target.projectId,
          }),
        )
        .then((r) => live && setVolumeCells(new Uint8Array(r.buffer)))
        .catch(
          () =>
            live &&
            setVolumeCells(new Uint8Array(m.grid.nx * m.grid.ny * m.grid.nz)),
        );
      return () => {
        live = false;
      };
    }
  }, [m]);

  // The frames of the shown slice (2D: the whole grid): a new frame set or a new slice starts a new cache.
  const sliceKey = is3d ? `${axis}:${layer}` : "";
  // biome-ignore lint/correctness/useExhaustiveDependencies: once per frame set and per slice
  useEffect(() => {
    cache.current = new Map();
    setSolid(null);
    setLoadError(null);
    if (!m) return;
    let live = true;
    loader
      .get(
        framesUrl(target.runId, "/solid", {
          node: set?.node,
          project_id: target.projectId,
          ...sliceQ,
        }),
      )
      .then((r) => live && setSolid(new Uint8Array(r.buffer)))
      .catch(() => live && setSolid(new Uint8Array(cells)));
    return () => {
      live = false;
    };
  }, [m, sliceKey]);

  const ensureField = useCallback(
    (name: string, from: number) => {
      if (!m || !name || cells === 0 || count === 0) return;
      if (cache.current.has(name)) return;
      const entry: FieldCache = {
        data: new Uint8Array(count * cells),
        loaded: new Uint8Array(count),
      };
      cache.current.set(name, entry);
      const per = Math.max(1, Math.floor(CHUNK_BYTES / cells));
      const chunks: [number, number][] = [];
      for (let s = 0; s < count; s += per)
        chunks.push([s, Math.min(count, s + per)]);
      // The chunk holding the shown frame first, then the rest in order.
      chunks.sort(
        (a, b) =>
          Number(!(from >= b[0] && from < b[1])) -
          Number(!(from >= a[0] && from < a[1])),
      );
      void (async () => {
        for (const [start, stop] of chunks) {
          if (cache.current.get(name) !== entry) return; // a new frame set replaced it
          try {
            const r = await loader.get(
              framesUrl(target.runId, "/range", {
                start,
                stop,
                field: name,
                node: set?.node,
                project_id: target.projectId,
                ...sliceQ,
              }),
            );
            entry.data.set(new Uint8Array(r.buffer), start * cells);
            entry.loaded.fill(1, start, stop);
            setLoadedVersion((v) => v + 1);
          } catch (e) {
            setLoadError((e as Error).message);
            return;
          }
        }
      })();
    },
    [
      m,
      cells,
      count,
      loader,
      target.runId,
      target.projectId,
      set?.node,
      sliceQ,
    ],
  );

  const info = (name: string | null): ManifestField | undefined =>
    m?.fields.find((f) => f.name === name);
  const fieldInfo = info(field);
  const hasVelocity = !!info("ux") && !!info("uy");

  // -- view state --------------------------------------------------------------------------------
  const [night, setNight] = useState(false);
  const [baseTheme, setBaseTheme] = useState<Theme>(readTheme);
  const gate = useRef(new SwapGate());
  const [precision, setPrecision] = useState(false);
  const [tracersOn, setTracersOn] = useState(false);
  const [autoRange, setAutoRange] = useState(false);
  const [rotation, setRotation] = useState<0 | 1 | 2 | 3>(0);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<[number, number]>([0, 0]);
  // The 3D view's orbit camera: dragged with the cursor (orbit.ts).
  const [orbit, setOrbit] = useState<Orbit>(DEFAULT_ORBIT);
  const [divider, setDivider] = useState(Math.floor(INTERNAL.width / 2));
  const [probe, setProbe] = useState<{ i: number; j: number } | null>(null);
  const [hover, setHover] = useState<{ i: number; j: number } | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const theme = night ? swapTheme(baseTheme) : baseTheme;

  // The app theme can change while the window is open.
  useEffect(() => {
    const obs = new MutationObserver(() => setBaseTheme(readTheme()));
    obs.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme", "class"],
    });
    return () => obs.disconnect();
  }, []);

  const announce = useCallback((text: string) => {
    // Cleared first, so the same text twice is announced twice.
    setAnnouncement("");
    setTimeout(() => setAnnouncement(text), 30);
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: the shown index only orders the first chunk; loading starts when the field set changes
  useEffect(() => {
    if (field) ensureField(field, index);
    if (compareField) ensureField(compareField, index);
    if (tracersOn && hasVelocity) {
      ensureField("ux", index);
      ensureField("uy", index);
    }
  }, [field, compareField, tracersOn, hasVelocity, ensureField]);

  const loadedAt = (name: string | null, i: number) =>
    !!name && cache.current.get(name)?.loaded[i] === 1;
  const valuesAt = (name: string, i: number) =>
    cache.current.get(name)?.data.subarray(i * cells, (i + 1) * cells) ?? null;

  // -- playback ----------------------------------------------------------------------------------
  // biome-ignore lint/correctness/useExhaustiveDependencies: loadedAt reads the cache ref; a field change restarts the timer
  useEffect(() => {
    if (!playing || count < 2) return;
    const t = setInterval(
      () => {
        setIndex((i) => {
          if (i >= count - 1) {
            setPlaying(false);
            return i;
          }
          // Only frames that have arrived are shown: wait for the next one.
          return loadedAt(field, i + 1) ? i + 1 : i;
        });
      },
      1000 / (BASE_FPS * speed),
    );
    return () => clearInterval(t);
  }, [playing, speed, count, field]);
  useEffect(() => {
    if (playing && index >= count - 1) setPlaying(false);
  }, [playing, index, count]);

  // -- the renderer ------------------------------------------------------------------------------
  const [kind, setKind] = useState<RendererKind>(prefer);
  const [fallback, setFallback] = useState<string | null>(null);
  const [rendererVersion, setRendererVersion] = useState(0);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  // The canvas mounts only once the frame list has loaded (and again on a renderer change): track the element itself.
  const [canvasEl, setCanvasEl] = useState<HTMLCanvasElement | null>(null);
  const canvasCallback = useCallback((el: HTMLCanvasElement | null) => {
    canvasRef.current = el;
    setCanvasEl(el);
  }, []);
  const renderer = useRef<Renderer | null>(null);
  // A state, not a ref: the box mounts only once the frames are listed, and the sizing must start then.
  const [boxEl, setBoxEl] = useState<HTMLDivElement | null>(null);
  const [upscale, setUpscale] = useState(2);
  const dpr = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;

  useEffect(() => {
    const el = boxEl;
    if (!el || typeof ResizeObserver === "undefined") return;
    const fit = () => {
      const w = el.clientWidth;
      if (!w) return;
      const byWidth = Math.floor((w * dpr) / INTERNAL.width);
      // Expanded, the canvas also fits the height left beside the playback rows and grows past 6x.
      const byHeight = expanded
        ? Math.floor(
            (Math.max(INTERNAL.height, window.innerHeight - EXPANDED_CHROME) *
              dpr) /
              INTERNAL.height,
          )
        : 6;
      setUpscale(Math.max(1, Math.min(expanded ? 12 : 6, byWidth, byHeight)));
    };
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    window.addEventListener("resize", fit);
    fit();
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", fit);
    };
  }, [boxEl, dpr, expanded]);

  useEffect(() => {
    const c = canvasEl;
    if (!c) return;
    let r: Renderer;
    try {
      r = kind === "webgl2-1bit" ? new WebGLRenderer() : new CpuRenderer();
      r.init(c, { ...INTERNAL, upscale });
    } catch (e) {
      if (kind === "webgl2-1bit") {
        setFallback(`${(e as Error).message}: using the CPU renderer`);
        setKind("cpu-reference");
      } else
        setFallback(
          `The CPU renderer could not start: ${(e as Error).message}`,
        );
      return;
    }
    renderer.current = r;
    const lost = (ev: Event) => {
      ev.preventDefault();
      setFallback("The WebGL context was lost: using the CPU renderer");
      setKind("cpu-reference");
    };
    c.addEventListener("webglcontextlost", lost);
    setRendererVersion((v) => v + 1);
    return () => {
      c.removeEventListener("webglcontextlost", lost);
      r.dispose();
      if (renderer.current === r) renderer.current = null;
    };
  }, [kind, upscale, canvasEl]);

  const scene: SceneModel | null = useMemo(
    () =>
      m && solid
        ? {
            nx,
            ny,
            nz: 1,
            cells: solid,
            probes: probe ? [{ ...probe, k: 0, label: "probe" }] : [],
            dx: m.grid.dx,
          }
        : null,
    [m, solid, nx, ny, probe],
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: reads the frame cache ref; loadedVersion says when it grew
  const frameOf = useCallback(
    (name: string | null, i: number): FieldFrame | null => {
      const f = info(name);
      if (!f || !name || !loadedAt(name, i)) return null;
      const values = valuesAt(name, i);
      if (!values) return null;
      return {
        nx,
        ny,
        nz: 1,
        values,
        field: name,
        unit: f.unit,
        encoding: { scale: f.display.scale, offset: f.display.offset },
      };
    },
    [m, nx, ny, loadedVersion],
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: info reads the manifest m
  const scaleFor = useCallback(
    (name: string | null, frame: FieldFrame | null): ScaleSpec => {
      const f = info(name);
      const fixed: ScaleSpec = {
        offset: f?.display.offset ?? 0,
        scale: f?.display.scale ?? 0,
        mode: "fixed",
      };
      if (!autoRange || !frame || !f || !solid) return fixed;
      // Auto: this frame's own range over the fluid cells (said so in the legend).
      let lo = 255;
      let hi = 0;
      frame.values.forEach((q, c) => {
        if (solid[c]) return;
        if (q < lo) lo = q;
        if (q > hi) hi = q;
      });
      if (hi <= lo) return fixed;
      const offset = f.display.offset + lo * f.display.scale;
      return {
        offset,
        scale: ((hi - lo) * f.display.scale) / 255,
        mode: "auto",
      };
    },
    [m, autoRange, solid],
  );

  const frame = useMemo(() => frameOf(field, index), [frameOf, field, index]);
  const scale = useMemo(() => scaleFor(field, frame), [scaleFor, field, frame]);
  const compareFrame = useMemo(
    () => (compareField ? frameOf(compareField, index) : null),
    [frameOf, compareField, index],
  );

  // Tracers: advected through this frame's stored velocity (dequantised display values).
  const tracers = useRef<TracerSet | null>(null);
  const velocity: VelocityField | null = useMemo(() => {
    if (!tracersOn || !hasVelocity || !solid) return null;
    const ux = frameOf("ux", index);
    const uy = frameOf("uy", index);
    if (!ux || !uy) return null;
    const deq = (fr: FieldFrame) => {
      const e = fr.encoding ?? { scale: 1, offset: 0 };
      return Float32Array.from(fr.values, (q) => e.offset + q * e.scale);
    };
    return { nx, ny, ux: deq(ux), uy: deq(uy), solid };
  }, [tracersOn, hasVelocity, solid, frameOf, index, nx, ny]);
  useEffect(() => {
    if (!velocity) {
      tracers.current = null;
      return;
    }
    if (!tracers.current)
      tracers.current = new TracerSet(
        tracerCount(
          velocity.solid
            ? velocity.solid.filter((c) => c === 0).length
            : velocity.nx * velocity.ny,
        ),
        velocity,
        1,
      );
    else tracers.current.setField(velocity);
  }, [velocity]);

  const overlay: Overlay = useMemo(
    () => ({
      mode: precision ? "precision" : "dither",
      compare: compareFrame
        ? { frame: compareFrame, scale: scaleFor(compareField, compareFrame) }
        : null,
      divider,
    }),
    [precision, compareFrame, compareField, scaleFor, divider],
  );

  const volume: VolumeModel | null = useMemo(
    () =>
      iso && m && volumeCells
        ? {
            nx: m.grid.nx,
            ny: m.grid.ny,
            nz,
            cells: volumeCells,
            cut: { axis, layer },
          }
        : null,
    [iso, m, volumeCells, nz, axis, layer],
  );

  const draw = useCallback(() => {
    const r = renderer.current;
    if (!r) return;
    if (volume) {
      // The 3D view: the voxel volume cut at the slice, the slice's field on the cut plane.
      r.setVolume(volume);
      r.setTheme(theme);
      r.setView({ rotation, zoom, pan, orbit });
      r.setOverlay({ ...overlay, compare: null });
      r.setField(
        frame && frame.nx === nx && frame.ny === ny ? frame : null,
        scale,
      );
      r.render();
      return;
    }
    if (!scene) return;
    r.setVolume(null);
    r.setScene(scene);
    r.setTheme(theme);
    r.setView({ rotation, zoom, pan });
    r.setField(frame, scale);
    r.setOverlay(overlay);
    r.setTracers(tracers.current?.positions ?? new Float32Array(0));
    r.render();
  }, [
    volume,
    scene,
    theme,
    rotation,
    zoom,
    pan,
    orbit,
    frame,
    scale,
    overlay,
    nx,
    ny,
  ]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: a new renderer (rendererVersion) must draw at once
  useEffect(() => {
    draw();
  }, [draw, rendererVersion]);

  // Moving tracers: one RK2 step per animation frame (not under reduced motion).
  useEffect(() => {
    if (!velocity || reduced) return;
    const h = displayStep(velocity);
    let raf = 0;
    const tick = () => {
      tracers.current?.step(h);
      draw();
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [velocity, reduced, draw]);

  // -- interaction -------------------------------------------------------------------------------
  const toInternal = (e: { clientX: number; clientY: number }) => {
    const c = canvasRef.current;
    if (!c) return null;
    const box = c.getBoundingClientRect();
    if (!box.width || !box.height) return null;
    return [
      Math.floor(((e.clientX - box.left) / box.width) * INTERNAL.width),
      Math.floor(((e.clientY - box.top) / box.height) * INTERNAL.height),
    ] as const;
  };
  const pickAt = (e: { clientX: number; clientY: number }) => {
    if (iso) return null; // the 3D view has no cell readout: the slice view gives the values
    const p = toInternal(e);
    const hit = p ? renderer.current?.pick(p[0], p[1]) : null;
    return hit ? { i: hit.i, j: hit.j } : null;
  };

  const frameLabel = (i: number) => {
    if (!m) return "";
    const step = m.frames.steps[i];
    const t = m.frames.t_physical?.[i];
    return `Frame ${i + 1} of ${count}, step ${step}${t != null ? `, t = ${formatQuantity(t, "s")}` : ""}`;
  };

  const goTo = (i: number, say = true) => {
    const next = Math.max(0, Math.min(count - 1, i));
    setIndex(next);
    if (say) announce(frameLabel(next));
  };
  const togglePlay = () => {
    if (count < 2) return;
    const next = !playing;
    if (next && index >= count - 1) setIndex(0);
    setPlaying(next);
    announce(next ? "Playing" : `Paused. ${frameLabel(index)}`);
  };
  const toggleNight = () => {
    // At most one swap per 500 ms: a held key cannot flash (WCAG 2.3.1).
    if (!gate.current.request()) return;
    announce(night ? "Day view" : "Night view");
    setNight(!night);
  };
  const steadyIndex = m?.frames.steady_index ?? null;

  // -- the 3D view's orbit camera: drag to turn, Shift-drag or right-drag to pan, wheel to zoom ----
  const turn = (dYaw: number, dPitch: number) => {
    const next = normalizeOrbit({
      yaw: orbit.yaw + dYaw,
      pitch: orbit.pitch + dPitch,
    });
    setOrbit(next);
    announce(
      `Turned to ${Math.round(next.yaw)} degrees around, ${Math.round(next.pitch)} degrees ${next.pitch >= 0 ? "above" : "below"}`,
    );
  };
  const drag = useRef<{
    x: number;
    y: number;
    pan: boolean;
    moved: boolean;
  } | null>(null);
  const onDragStart = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (!iso) return;
    e.currentTarget.setPointerCapture?.(e.pointerId);
    drag.current = {
      x: e.clientX,
      y: e.clientY,
      pan: e.shiftKey || e.button === 1 || e.button === 2,
      moved: false,
    };
  };
  const onDragMove = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const d = drag.current;
    if (!iso || !d) return;
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    if (!dx && !dy) return;
    d.moved = true;
    if (d.pan) {
      // Whole internal pixels: CSS pixels over the upscale (the canvas is upscale/dpr CSS px per internal px).
      const f = dpr / upscale;
      const px = Math.trunc(dx * f);
      const py = Math.trunc(dy * f);
      if (!px && !py) return;
      setPan(([x, y]) => [x + px, y + py]);
      d.x += px / f;
      d.y += py / f;
      return;
    }
    // Half a degree per CSS pixel: across the canvas is about a half turn.
    setOrbit((o) =>
      normalizeOrbit({ yaw: o.yaw - dx * 0.5, pitch: o.pitch + dy * 0.5 }),
    );
    d.x = e.clientX;
    d.y = e.clientY;
  };
  const onDragEnd = () => {
    const d = drag.current;
    drag.current = null;
    if (d?.moved && !d.pan)
      announce(
        `Turned to ${Math.round(orbit.yaw)} degrees around, ${Math.round(orbit.pitch)} degrees ${orbit.pitch >= 0 ? "above" : "below"}`,
      );
  };
  // The wheel zooms the 3D view; a passive React listener cannot stop the page from scrolling, so a native one.
  useEffect(() => {
    const c = canvasEl;
    if (!c || !iso) return;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      setZoom((z) => Math.max(1, Math.min(8, z + (e.deltaY < 0 ? 1 : -1))));
    };
    c.addEventListener("wheel", wheel, { passive: false });
    return () => c.removeEventListener("wheel", wheel);
  }, [canvasEl, iso]);

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget) return;
    const k = e.key;
    const stepPan = 8;
    let handled = true;
    if (k === " " || k === "k") togglePlay();
    else if (is3d && (k === "[" || k === "]")) {
      const next = Math.max(
        0,
        Math.min(layers - 1, layer + (k === "]" ? 1 : -1)),
      );
      setLayer(next);
      announce(`${axis} layer ${next}`);
    } else if (e.shiftKey && k === "ArrowLeft")
      setPan(([x, y]) => [x - stepPan, y]);
    else if (e.shiftKey && k === "ArrowRight")
      setPan(([x, y]) => [x + stepPan, y]);
    else if (e.shiftKey && k === "ArrowUp")
      setPan(([x, y]) => [x, y - stepPan]);
    else if (e.shiftKey && k === "ArrowDown")
      setPan(([x, y]) => [x, y + stepPan]);
    else if (k === "ArrowLeft") goTo(index - 1);
    else if (k === "ArrowRight") goTo(index + 1);
    else if (k === "Home") goTo(0);
    else if (k === "End") goTo(count - 1);
    else if (k === "s" && steadyIndex !== null) goTo(steadyIndex);
    else if (k === "n") toggleNight();
    else if (k === "p") {
      setPrecision((v) => !v);
      announce(precision ? "Dithered view" : "Precision view");
    } else if (k === "t" && hasVelocity) {
      setTracersOn((v) => !v);
      announce(tracersOn ? "Tracers off" : "Tracers on");
    } else if (iso && (k === "r" || k === "," || k === ".")) {
      turn(k === "," ? -15 : k === "." ? 15 : 45, 0);
    } else if (iso && (k === "PageUp" || k === "PageDown")) {
      turn(0, k === "PageUp" ? 10 : -10);
    } else if (k === "r") {
      setRotation((r) => ((r + 1) % 4) as 0 | 1 | 2 | 3);
      announce(`Rotated to ${((rotation + 1) % 4) * 90} degrees`);
    } else if (k === "+" || k === "=") setZoom((z) => Math.min(8, z + 1));
    else if (k === "-") setZoom((z) => Math.max(1, z - 1));
    else if (k === "0") {
      setZoom(1);
      setPan([0, 0]);
      setRotation(0);
      setOrbit(DEFAULT_ORBIT);
      announce("View reset");
    } else handled = false;
    if (handled) e.preventDefault();
  };

  // -- readouts ----------------------------------------------------------------------------------
  const valueAt = (name: string, at: { i: number; j: number } | null) => {
    if (!at || !m) return null;
    const f = info(name);
    const vals = valuesAt(name, index);
    if (!f || !vals || !loadedAt(name, index)) return null;
    const c = at.j * nx + at.i;
    if (solid?.[c]) return { solid: true as const };
    return {
      solid: false as const,
      value: f.display.offset + vals[c] * f.display.scale,
      error: f.display.scale / 2,
      unit: f.unit,
    };
  };

  // Exact value at the probe: the float32 frame when this frame was stored raw.
  const [exact, setExact] = useState<{ key: string; value: number } | null>(
    null,
  );
  const isRaw = !!m?.frames.raw_indices.includes(index);
  const probeKey = probe ? `${field}:${index}:${probe.i}:${probe.j}` : "";
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed on probeKey (field, frame, cell) and whether the frame is raw
  useEffect(() => {
    if (!probe || !isRaw || !field || !m) return;
    let live = true;
    const key = probeKey;
    loader
      .get(
        framesUrl(target.runId, `/${index}`, {
          field,
          format: "f32",
          node: set?.node,
          project_id: target.projectId,
          ...sliceQ,
        }),
      )
      .then((r) => {
        if (!live) return;
        const v = new Float32Array(r.buffer)[probe.j * nx + probe.i];
        setExact({ key, value: v });
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [probeKey, isRaw]);

  // -- exports -----------------------------------------------------------------------------------
  const [exporting, setExporting] = useState<string | null>(null);
  const [exportNote, setExportNote] = useState<string | null>(null);
  const nearestRaw = m?.frames.raw_indices.reduce(
    (best, r) => (Math.abs(r - index) < Math.abs(best - index) ? r : best),
    m.frames.raw_indices[0] ?? 0,
  );
  const serverExport = async (
    label: string,
    query: Record<string, string | number | undefined>,
  ) => {
    setExporting(label);
    setExportNote(null);
    try {
      const name = await downloadExport(target.runId, {
        node: set?.node,
        project_id: target.projectId,
        ...query,
      });
      setExportNote(`Saved ${name}`);
      announce(`Saved ${name}`);
    } catch (e) {
      setExportNote((e as Error).message);
    } finally {
      setExporting(null);
    }
  };
  const viewPng = () => {
    if (!m || !(scene || volume)) return;
    // The CPU reference at the internal size: the same pixels as the canvas.
    const cpu = new CpuRenderer();
    cpu.init(null, INTERNAL);
    if (volume) {
      cpu.setVolume(volume);
      cpu.setOverlay({ ...overlay, compare: null });
    } else if (scene) cpu.setScene(scene);
    cpu.setTheme(theme);
    cpu.setView(
      volume ? { rotation, zoom, pan, orbit } : { rotation, zoom, pan },
    );
    cpu.setField(frame, scale);
    if (!volume) cpu.setOverlay(overlay);
    cpu.setTracers(tracers.current?.positions ?? new Float32Array(0));
    const png = encodePng(
      INTERNAL.width,
      INTERNAL.height,
      cpu.tones(),
      toneLut(theme.ink, theme.paper),
      {
        "qstudio:field": field,
        "qstudio:unit": fieldInfo?.unit ?? "",
        "qstudio:range": `${scale.offset} to ${scale.offset + 255 * scale.scale} (${scale.mode})`,
        "qstudio:frame": String(index),
        "qstudio:step": String(m.frames.steps[index] ?? ""),
        "qstudio:view": precision ? "precision" : "dither",
        "qstudio:slice": is3d
          ? `${axis} = ${layer}${iso ? " (3D view)" : ""}`
          : "",
        "qstudio:solver": m.solver?.version ?? "",
      },
    );
    const name = `${set?.node ?? "simulation"}-${target.runId.slice(0, 8)}-${field}-${index}-view.png`;
    saveBlob(new Blob([png as BlobPart], { type: "image/png" }), name);
    setExportNote(`Saved ${name}`);
  };

  // -- render ------------------------------------------------------------------------------------
  if (error)
    return (
      <EmptyState>
        {error.includes("finished") || status === "running"
          ? "This run has not finished: frames can be opened once it ends."
          : error}
      </EmptyState>
    );
  if (!sets) return <EmptyState>Loading the run's frames…</EmptyState>;
  if (!sets.length)
    return (
      <EmptyState>
        {status &&
        status !== "succeeded" &&
        status !== "failed" &&
        status !== "cancelled"
          ? `This run is ${status}: frames can be opened once it ends.`
          : "No frames: this run stored none (no simulation node, or frames = 0)."}
      </EmptyState>
    );
  if (!m) return <EmptyState>Choose a simulation node.</EmptyState>;

  const diverged = m.diverged;
  const steps = legendSteps(
    scale.scale > 0 ? scale : { ...scale, scale: 0 },
    5,
  );
  const hoverValue = field ? valueAt(field, hover) : null;
  const probeValue = field ? valueAt(field, probe) : null;
  const probeExact = exact && exact.key === probeKey ? exact.value : null;
  const t = m.frames.t_physical?.[index];
  const cssWidth = (INTERNAL.width * upscale) / dpr;
  const cssHeight = (INTERNAL.height * upscale) / dpr;

  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-3 lg:flex-row"
      data-testid="simulation-view"
    >
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        {diverged ? (
          <p
            role="alert"
            className="rounded-md border-l-2 border-[hsl(var(--status-error))] bg-[hsl(var(--status-error)/0.12)] px-3 py-2 text-[12px] text-foreground"
          >
            Run diverged at step {diverged.step} (NaN/Inf in {diverged.field} at
            cell i = {diverged.cell[2]}, j = {diverged.cell[1]}).
            {count
              ? ` The ${count} frame(s) before it are kept; the last is step ${m.frames.steps[count - 1]}.`
              : " No frame was kept before it."}
          </p>
        ) : null}
        {fallback ? (
          <p
            className="text-[11.5px] text-[hsl(var(--status-warn))]"
            data-testid="renderer-fallback"
          >
            {fallback.startsWith("WebGL2 is not available")
              ? "WebGL2 unavailable — using CPU renderer"
              : fallback}
          </p>
        ) : null}
        {loadError ? (
          <p className="text-[11.5px] text-[hsl(var(--danger-text))]">
            {loadError}
          </p>
        ) : null}
        <div ref={setBoxEl} className="relative w-full">
          <div
            // biome-ignore lint/a11y/noNoninteractiveTabindex: the canvas region takes the window's keyboard controls
            tabIndex={0}
            role="application"
            aria-roledescription="simulation view"
            aria-label={`${set?.node ?? "Simulation"}: ${field} field, ${is3d ? (iso ? `3D simulation, 3D view cut at ${axis} = ${layer}` : `3D simulation, slice ${axis} = ${layer}`) : "2D simulation"} shown as blocks.${is3d ? " Left and right brackets move the slice." : ""}${iso ? " Drag to turn the model, Shift-drag or right-drag to pan, the wheel zooms; comma and period turn it, Page Up and Page Down tilt it." : ""} Space plays or pauses, arrows step frames, Home and End jump, S steady state, N night, P precision, T tracers, R rotate, plus and minus zoom, Shift with arrows pans, 0 resets the view.`}
            aria-describedby="sim-readout"
            onKeyDown={onKey}
            className="relative mx-auto w-fit rounded-md outline-none ring-offset-2 ring-offset-panel focus-visible:ring-2 focus-visible:ring-ring"
            data-testid="simulation-canvas-region"
          >
            <canvas
              key={`${kind}-${upscale}`}
              ref={canvasCallback}
              className={cn(
                "sim-canvas block",
                iso && "cursor-grab touch-none active:cursor-grabbing",
              )}
              style={{ width: cssWidth, height: cssHeight }}
              data-renderer={kind}
              data-testid="simulation-canvas"
              onPointerDown={onDragStart}
              onPointerMove={(e) => {
                if (iso) onDragMove(e);
                else setHover(pickAt(e));
              }}
              onPointerUp={onDragEnd}
              onPointerCancel={onDragEnd}
              onPointerLeave={() => setHover(null)}
              onContextMenu={(e) => iso && e.preventDefault()}
              onClick={(e) => {
                const hit = pickAt(e);
                if (hit) {
                  setProbe(hit);
                  announce(`Probe at column ${hit.i}, row ${hit.j}`);
                }
              }}
            />
            {compareFrame ? (
              <div
                role="slider"
                tabIndex={0}
                aria-label="Compare divider"
                aria-valuemin={0}
                aria-valuemax={INTERNAL.width - 1}
                aria-valuenow={divider}
                aria-valuetext={`${field} left, ${compareField} right, divider at ${Math.round((divider / INTERNAL.width) * 100)} percent`}
                data-testid="compare-divider"
                className="absolute top-0 h-full w-3 -translate-x-1/2 cursor-ew-resize outline-none focus-visible:ring-2 focus-visible:ring-ring"
                style={{ left: `${(divider / INTERNAL.width) * 100}%` }}
                onKeyDown={(e) => {
                  const d = e.shiftKey ? 32 : 4;
                  if (e.key === "ArrowLeft")
                    setDivider((v) => Math.max(0, v - d));
                  else if (e.key === "ArrowRight")
                    setDivider((v) => Math.min(INTERNAL.width - 1, v + d));
                  else if (e.key === "Home") setDivider(0);
                  else if (e.key === "End") setDivider(INTERNAL.width - 1);
                  else return;
                  e.preventDefault();
                }}
                onPointerDown={(e) => {
                  (e.currentTarget as HTMLElement).setPointerCapture?.(
                    e.pointerId,
                  );
                }}
                onPointerMove={(e) => {
                  if (!(e.buttons & 1)) return;
                  const p = toInternal(e);
                  if (p)
                    setDivider(Math.max(0, Math.min(INTERNAL.width - 1, p[0])));
                }}
              />
            ) : null}
          </div>
          {!frame && count > 0 ? (
            <p className="pt-1 text-center text-[11.5px] text-faint">
              Loading frame {index + 1}…
            </p>
          ) : null}
          {count === 0 ? (
            <p className="pt-1 text-center text-[11.5px] text-faint">
              No frames yet: this run stored only its final fields (exports
              below).
            </p>
          ) : null}
        </div>

        {/* Playback */}
        <fieldset
          className="min-w-0 border-0 p-0 m-0 flex flex-wrap items-center gap-1.5"
          aria-label="Playback"
        >
          <IconButton
            label="First frame"
            onClick={() => goTo(0)}
            disabled={count < 2}
          >
            <ChevronFirst className="h-4 w-4" />
          </IconButton>
          <IconButton
            label="Previous frame"
            onClick={() => goTo(index - 1)}
            disabled={index <= 0}
          >
            <SkipBack className="h-4 w-4" />
          </IconButton>
          <IconButton
            label={playing ? "Pause" : "Play"}
            onClick={togglePlay}
            disabled={count < 2}
            pressed={playing}
          >
            {playing ? (
              <Pause className="h-4 w-4" />
            ) : (
              <Play className="h-4 w-4" />
            )}
          </IconButton>
          <IconButton
            label="Next frame"
            onClick={() => goTo(index + 1)}
            disabled={index >= count - 1}
          >
            <SkipForward className="h-4 w-4" />
          </IconButton>
          <IconButton
            label="Last frame"
            onClick={() => goTo(count - 1)}
            disabled={count < 2}
          >
            <ChevronLast className="h-4 w-4" />
          </IconButton>
          <button
            type="button"
            onClick={() => steadyIndex !== null && goTo(steadyIndex)}
            disabled={steadyIndex === null}
            title={
              steadyIndex === null
                ? "This run did not reach a steady state"
                : undefined
            }
            className={chip}
          >
            Steady state
          </button>
          <label className="flex items-center gap-1 text-[11.5px] text-muted-foreground">
            Speed
            <select
              value={speed}
              onChange={(e) =>
                setSpeed(Number(e.target.value) as (typeof SPEEDS)[number])
              }
              className="rounded bg-panel-raised px-1 py-0.5 text-[11.5px] text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {SPEEDS.map((s) => (
                <option key={s} value={s}>
                  {s}×
                </option>
              ))}
            </select>
          </label>
          <span
            className="ml-auto font-mono text-[11px] text-faint"
            data-testid="frame-label"
          >
            {count
              ? `${index + 1}/${count} · step ${m.frames.steps[index]}${t != null ? ` · ${formatQuantity(t, "s")}` : ""}`
              : ""}
          </span>
        </fieldset>
        <input
          type="range"
          aria-label="Timeline"
          min={0}
          max={Math.max(0, count - 1)}
          value={index}
          disabled={count < 2}
          aria-valuetext={frameLabel(index)}
          onChange={(e) => goTo(Number(e.target.value), false)}
          className="w-full rounded accent-[hsl(var(--ring))] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          data-testid="timeline"
        />
        <p className="text-[11px] text-faint">
          {is3d
            ? iso
              ? `3D simulation, cut at ${axis} = ${layer} · drag to turn, Shift-drag to pan, wheel to zoom`
              : `3D simulation, slice ${axis} = ${layer} of ${layers} shown as blocks`
            : "2D simulation shown as blocks"}{" "}
          · {kind === "webgl2-1bit" ? "WebGL2" : "CPU"} renderer
          {reduced
            ? " · reduced motion: playback starts paused, tracers stay still"
            : ""}
          {!loader.usesWorker ? "" : " · frames load in a worker"}
        </p>
      </div>

      {/* Side panel */}
      <aside
        // Firefox makes a scrolling region focusable (to scroll it from the keyboard): show where focus is.
        className="flex w-full shrink-0 flex-col gap-4 overflow-y-auto rounded-md text-[12px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring lg:w-72"
        aria-label="Simulation controls"
      >
        {sets.length > 1 ? (
          <Field label="Simulation node">
            <select
              value={node ?? ""}
              onChange={(e) => setNode(e.target.value)}
              className={select}
            >
              {sets.map((s) => (
                <option key={s.node} value={s.node}>
                  {s.node}
                </option>
              ))}
            </select>
          </Field>
        ) : null}
        {is3d ? (
          <Field label="3D">
            <div className="flex flex-col gap-1.5" data-testid="slice-controls">
              <fieldset className="flex gap-1" aria-label="3D view">
                {(["slice", "iso"] as const).map((v) => (
                  <button
                    key={v}
                    type="button"
                    aria-pressed={view3d === v}
                    onClick={() => {
                      setView3d(v);
                      announce(
                        v === "iso" ? "Isometric 3D view" : "Slice view",
                      );
                    }}
                    className={cn(
                      "rounded px-2 py-0.5 text-[11.5px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      view3d === v
                        ? "bg-panel-raised text-foreground"
                        : "text-muted-foreground",
                    )}
                    data-testid={`view3d-${v}`}
                  >
                    {v === "iso" ? "3D view" : "Slice"}
                  </button>
                ))}
              </fieldset>
              <label className="flex items-center gap-1 text-[11.5px] text-muted-foreground">
                Slice plane
                <select
                  value={axis}
                  onChange={(e) => {
                    const a = e.target.value as Axis;
                    const n = sliceDims(m.grid.nx, m.grid.ny, nz, a)[2];
                    setAxis(a);
                    setLayer(Math.floor(n / 2));
                    announce(
                      `Slice normal to ${a}, layer ${Math.floor(n / 2)}`,
                    );
                  }}
                  className={select}
                  aria-label="Slice plane"
                  data-testid="slice-axis"
                >
                  <option value="z">z (x–y plane)</option>
                  <option value="y">y (x–z plane)</option>
                  <option value="x">x (y–z plane)</option>
                </select>
              </label>
              <input
                type="range"
                aria-label="Slice layer"
                min={0}
                max={Math.max(0, layers - 1)}
                value={layer}
                aria-valuetext={`${axis} layer ${layer} of ${layers}`}
                onChange={(e) => setLayer(Number(e.target.value))}
                className="w-full rounded accent-[hsl(var(--ring))] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                data-testid="slice-layer"
              />
              <span className="font-mono text-[11px] text-faint">
                {axis} = {layer} of 0…{layers - 1}
              </span>
            </div>
          </Field>
        ) : null}
        <Field label="Field">
          <select
            value={field}
            onChange={(e) => setField(e.target.value)}
            className={select}
            aria-label="Field"
          >
            {m.fields.map((f) => (
              <option key={f.name} value={f.name}>
                {fieldLabel(f.name)} [{unitLabel(f.unit)}] · {f.description}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Compare">
          <select
            value={compareField ?? ""}
            onChange={(e) => setCompareField(e.target.value || null)}
            className={select}
            aria-label="Compare with field"
          >
            <option value="">off</option>
            {m.fields
              .filter((f) => f.name !== field)
              .map((f) => (
                <option key={f.name} value={f.name}>
                  {fieldLabel(field)} | {fieldLabel(f.name)}
                </option>
              ))}
          </select>
        </Field>

        <section aria-label="Legend" data-testid="legend">
          <h3 className={heading}>
            Legend · {fieldLabel(field)} [{unitLabel(fieldInfo?.unit ?? null)}]
          </h3>
          {scale.scale > 0 ? (
            <ul className="flex flex-col gap-1">
              {[...steps].reverse().map((s) => (
                <li key={s.level} className="flex items-center gap-2">
                  <Swatch level={s.level} theme={theme} precision={precision} />
                  <span className="font-mono text-[11px] text-muted-foreground">
                    {formatQuantity(s.values[0], null)} –{" "}
                    {formatQuantity(s.values[1], fieldInfo?.unit ?? null)}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-faint">
              Constant field: one value,{" "}
              {formatQuantity(scale.offset, fieldInfo?.unit ?? null)}.
            </p>
          )}
          <p className="pt-1 text-[11px] text-faint" data-testid="range-mode">
            Range{" "}
            {scale.mode === "fixed"
              ? "fixed for the run (min to max over the fluid cells of every stored frame)"
              : "auto: this frame's own min to max (frames are not comparable)"}
            .
            {precision
              ? " Precision view: a smooth greyscale of the same values, ordered in lightness."
              : " Denser ink = higher value."}
          </p>
          <label className="flex items-center gap-2 pt-1 text-[11.5px] text-muted-foreground">
            <input
              type="checkbox"
              checked={autoRange}
              onChange={(e) => setAutoRange(e.target.checked)}
              className="rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />{" "}
            Auto range (this frame)
          </label>
        </section>

        <section aria-label="Readout" id="sim-readout" data-testid="readout">
          <h3 className={heading}>Readout</h3>
          <p className="text-muted-foreground">
            {hover ? (
              <>
                Cursor i = {hover.i}, j = {hover.j}: {describe(hoverValue)}
              </>
            ) : (
              "Point at a cell; click to place the probe."
            )}
          </p>
          <div className="flex items-center gap-2 pt-1.5">
            <span className="text-muted-foreground">Probe</span>
            <NumberBox
              label="Probe column i"
              value={probe?.i}
              max={nx - 1}
              onChange={(i) => setProbe({ i, j: probe?.j ?? 0 })}
            />
            <NumberBox
              label="Probe row j"
              value={probe?.j}
              max={ny - 1}
              onChange={(j) => setProbe({ i: probe?.i ?? 0, j })}
            />
            {probe ? (
              <button
                type="button"
                className={chip}
                onClick={() => setProbe(null)}
              >
                Clear
              </button>
            ) : null}
          </div>
          {probe ? (
            <div
              className="pt-1 font-mono text-[11.5px] text-foreground"
              data-testid="probe-value"
            >
              <div>
                x = {formatQuantity(probe.i * m.grid.dx.value, m.grid.dx.unit)},
                y = {formatQuantity(probe.j * m.grid.dx.value, m.grid.dx.unit)}
              </div>
              <div>
                {field} ={" "}
                {probeExact !== null
                  ? `${formatQuantity(probeExact, fieldInfo?.unit ?? null)} (exact, float32 frame)`
                  : describe(probeValue)}
              </div>
              {!isRaw && probeValue && !probeValue.solid ? (
                <div className="text-faint">
                  Float values are stored every {m.frames.raw_every}th frame and
                  the last; nearest: frame {(nearestRaw ?? 0) + 1}.
                </div>
              ) : null}
            </div>
          ) : null}
        </section>

        <section aria-label="View">
          <h3 className={heading}>View</h3>
          <div className="flex flex-wrap gap-1.5">
            <Toggle on={night} onClick={toggleNight} label="Night" />
            <Toggle
              on={precision}
              onClick={() => {
                setPrecision((v) => !v);
                announce(precision ? "Dithered view" : "Precision view");
              }}
              label="Precision"
            />
            <Toggle
              on={tracersOn}
              disabled={!hasVelocity}
              title={
                hasVelocity
                  ? reduced
                    ? "Reduced motion: tracers are shown still"
                    : "Dots carried by the stored velocity (RK2)"
                  : "No velocity field in this run"
              }
              onClick={() => {
                setTracersOn((v) => !v);
                announce(tracersOn ? "Tracers off" : "Tracers on");
              }}
              label="Tracers"
            />
            <button
              type="button"
              className={chip}
              onClick={() => {
                if (iso) {
                  turn(45, 0);
                  return;
                }
                setRotation((r) => ((r + 1) % 4) as 0 | 1 | 2 | 3);
                announce(`Rotated to ${((rotation + 1) % 4) * 90} degrees`);
              }}
              aria-label={iso ? "Turn 45 degrees" : "Rotate 90 degrees"}
            >
              <RotateCw className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              className={chip}
              onClick={() => setZoom((z) => Math.min(8, z + 1))}
              aria-label="Zoom in"
            >
              +
            </button>
            <button
              type="button"
              className={chip}
              onClick={() => setZoom((z) => Math.max(1, z - 1))}
              aria-label="Zoom out"
            >
              −
            </button>
            <button
              type="button"
              className={chip}
              onClick={() => {
                setZoom(1);
                setPan([0, 0]);
                setRotation(0);
                setOrbit(DEFAULT_ORBIT);
              }}
            >
              Reset
            </button>
          </div>
          <p className="pt-1 text-[11px] text-faint">
            {iso
              ? `turned ${Math.round(orbit.yaw)}°, tilted ${Math.round(orbit.pitch)}°`
              : `${rotation * 90}°`}{" "}
            · zoom {zoom}× · pan {pan[0]}, {pan[1]} px
          </p>
          <label className="flex items-center gap-2 pt-1 text-[11.5px] text-muted-foreground">
            Renderer
            <select
              value={kind}
              onChange={(e) => {
                setFallback(null);
                setKind(e.target.value as RendererKind);
              }}
              className={select}
            >
              <option value="webgl2-1bit">WebGL2 (1-bit)</option>
              <option value="cpu-reference">CPU reference</option>
            </select>
          </label>
        </section>

        <section aria-label="Export">
          <h3 className={heading}>Export</h3>
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              className={chip}
              onClick={viewPng}
              disabled={!frame}
            >
              PNG · this view
            </button>
            <button
              type="button"
              className={chip}
              disabled={!!exporting || !count}
              onClick={() =>
                void serverExport("png", {
                  format: "png",
                  field,
                  frame: index,
                  scale: 4,
                  ...sliceQ,
                })
              }
            >
              PNG · field
            </button>
            <button
              type="button"
              className={chip}
              disabled={!!exporting || count < 2}
              onClick={() =>
                void serverExport("gif", {
                  format: "gif",
                  field,
                  start: 0,
                  stop: count,
                  every: Math.max(1, Math.ceil(count / 100)),
                  scale: 2,
                  ...sliceQ,
                })
              }
            >
              GIF
            </button>
            <button
              type="button"
              className={chip}
              disabled={!!exporting}
              onClick={() => void serverExport("npz", { format: "npz" })}
            >
              npz
            </button>
            <button
              type="button"
              className={chip}
              disabled={!!exporting}
              onClick={() =>
                void serverExport("csv", {
                  format: "csv",
                  field,
                  frame: isRaw ? index : "final",
                })
              }
            >
              CSV
            </button>
            <button
              type="button"
              className={chip}
              disabled={!!exporting}
              onClick={() => void serverExport("vti", { format: "vti" })}
            >
              VTI
            </button>
          </div>
          <p className="pt-1 text-[11px] text-faint" aria-live="polite">
            {exporting
              ? `Exporting ${exporting}…`
              : (exportNote ??
                `npz and VTI hold the final fields; CSV ${isRaw ? "this frame" : "the final fields"}.`)}
          </p>
        </section>

        <section aria-label="Run information" data-testid="run-info">
          <h3 className={heading}>Run</h3>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-[11.5px]">
            <Info k="module" v={m.module ?? "—"} />
            <Info
              k="grid"
              v={`${nx} × ${ny} (nz = ${m.grid.nz}), δx = ${formatQuantity(m.grid.dx.value, m.grid.dx.unit)}`}
            />
            <Info
              k="frames"
              v={`${count} kept, every ${m.frames.every_steps} steps; float frames every ${m.frames.raw_every}th`}
            />
            <Info k="final step" v={String(m.time.final_step)} />
            <Info
              k="Δt"
              v={
                m.time.dt_physical
                  ? formatQuantity(
                      m.time.dt_physical.value,
                      m.time.dt_physical.unit,
                    )
                  : "no physical time (the scenario gave no viscosity)"
              }
            />
            <Info
              k="steady"
              v={
                steadyIndex !== null
                  ? `frame ${steadyIndex + 1}`
                  : "not reached"
              }
            />
            <Info
              k="solver"
              v={
                [m.solver?.version, m.solver?.collision]
                  .filter(Boolean)
                  .join(", ") || "—"
              }
            />
            <Info
              k="scenario"
              v={m.scenario_sha256 ? `${m.scenario_sha256.slice(0, 12)}…` : "—"}
            />
            <Info k="run" v={target.runId} />
          </dl>
        </section>
      </aside>
      <div aria-live="polite" className="sr-only" data-testid="sim-announcer">
        {announcement}
      </div>
    </div>
  );
}

function describe(
  v:
    | { solid: true }
    | { solid: false; value: number; error: number; unit: string | null }
    | null,
): string {
  if (!v) return "not loaded";
  if (v.solid) return "solid cell (no fluid value)";
  return `${formatQuantity(v.value, v.unit)} ± ${formatQuantity(v.error, v.unit)} (8-bit display value)`;
}

const chip =
  "flex h-7 items-center rounded-md bg-panel-raised px-2 text-[11.5px] text-foreground hover:bg-tab-active focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40";
const select =
  "min-w-0 flex-1 rounded-md bg-panel-raised px-1.5 py-1 text-[11.5px] text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const heading =
  "pb-1 text-[11px] font-semibold uppercase tracking-wide text-faint";

function EmptyState({ children }: { children: React.ReactNode }) {
  return (
    <div
      className="flex flex-1 items-center justify-center p-8 text-center text-caption text-muted-foreground"
      data-testid="simulation-empty"
    >
      {children}
    </div>
  );
}

function IconButton({
  label,
  onClick,
  disabled,
  pressed,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  pressed?: boolean;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={pressed}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className={chip}
    >
      {children}
    </button>
  );
}

function Toggle({
  on,
  onClick,
  label,
  disabled,
  title,
}: {
  on: boolean;
  onClick: () => void;
  label: string;
  disabled?: boolean;
  title?: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      disabled={disabled}
      title={title}
      className={cn(chip, on && "bg-tab-active ring-1 ring-ring")}
    >
      {label}
    </button>
  );
}

function Field({
  label,
  children,
}: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <span className="w-20 shrink-0 text-muted-foreground">{label}</span>
      {children}
    </div>
  );
}

function Info({ k, v }: { k: string; v: string }) {
  return (
    <>
      <dt className="text-faint">{k}</dt>
      <dd className="min-w-0 break-words font-mono text-foreground">{v}</dd>
    </>
  );
}

function NumberBox({
  label,
  value,
  max,
  onChange,
}: {
  label: string;
  value: number | undefined;
  max: number;
  onChange: (v: number) => void;
}) {
  return (
    <input
      type="number"
      aria-label={label}
      min={0}
      max={Math.max(0, max)}
      value={value ?? ""}
      placeholder={label.endsWith("i") ? "i" : "j"}
      onChange={(e) => {
        const v = Number.parseInt(e.target.value, 10);
        if (Number.isFinite(v)) onChange(Math.max(0, Math.min(max, v)));
      }}
      className="w-14 rounded-md bg-panel-raised px-1.5 py-0.5 font-mono text-[11.5px] text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    />
  );
}

/** A legend swatch: the level dithered with the same static thresholds (or its grey in Precision). */
function Swatch({
  level,
  theme,
  precision,
}: { level: number; theme: Theme; precision: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const c = ref.current;
    const ctx = c?.getContext("2d");
    if (!c || !ctx) return;
    const w = 24;
    const h = 12;
    const lut = toneLut(theme.ink, theme.paper);
    const tones = precision
      ? new Uint8Array(w * h).fill(level)
      : swatchTones(level, w, h);
    const img = ctx.createImageData(w, h);
    for (let p = 0; p < tones.length; p++)
      img.data.set(lut.subarray(tones[p] * 4, tones[p] * 4 + 4), p * 4);
    ctx.putImageData(img, 0, 0);
  }, [level, theme, precision]);
  return (
    <span aria-hidden="true" className="shrink-0">
      <canvas
        ref={ref}
        width={24}
        height={12}
        className="sim-canvas block h-3 w-6 ring-1 ring-ink/20"
      />
    </span>
  );
}
