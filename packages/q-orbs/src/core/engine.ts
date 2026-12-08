import { STATES } from "../states";
import { isFrozen, now, subscribe } from "./clock";
import { TAU, ease, lerp, put } from "./math";
import {
  type Palette,
  onReducedMotionChange,
  onThemeChange,
  palette,
  prefersReducedMotion,
} from "./theme";
import type { Dot, OrbOutcome, OrbProgress, OrbSize, OrbState } from "./types";

export type OrbOptions = {
  state: OrbState;
  size: OrbSize;
  /** Tempo multiplier (1 = designed speed). */
  speed?: number;
  paused?: boolean;
  progress?: OrbProgress;
  /** Set when the job ended: the orb settles on a final frame. */
  outcome?: OrbOutcome | null;
  /** Override the OS setting (tests, the demo page). */
  reducedMotion?: boolean;
};

/** Morph between states this long (ms). */
const MORPH_MS = 450;
/** The one-time pulse when a job ends well (ms). */
const PULSE_MS = 600;
/** Device pixel ratio cap: sharp enough, and bounded cost. */
export const MAX_DPR = 2;

let observer: IntersectionObserver | null = null;
const seen = new WeakMap<Element, (visible: boolean) => void>();

export function watchVisibility(
  el: Element,
  fn: (visible: boolean) => void,
): () => void {
  if (typeof IntersectionObserver === "undefined") {
    fn(true);
    return () => undefined;
  }
  observer ??= new IntersectionObserver((entries) => {
    for (const e of entries) seen.get(e.target)?.(e.isIntersecting);
  });
  seen.set(el, fn);
  observer.observe(el);
  return () => {
    observer?.unobserve(el);
    seen.delete(el);
  };
}

/** The final frame for an outcome, when a state has no frame of its own. */
function settleGeneric(outcome: OrbOutcome, n: number, out: Dot[]): void {
  for (let i = 0; i < n; i++) {
    if (outcome === "success") {
      const a = (TAU * i) / n - Math.PI / 2;
      put(out, i, 0.62 * Math.cos(a), 0.62 * Math.sin(a), 0.9, 1, i === 0);
    } else if (outcome === "warning") {
      // A ring with a gap: three quarters closed.
      const a = -Math.PI / 4 + (1.5 * Math.PI * i) / Math.max(1, n - 1);
      put(
        out,
        i,
        0.62 * Math.cos(a + Math.PI / 2),
        0.62 * Math.sin(a + Math.PI / 2),
        0.8,
        1,
        i === 0,
      );
    } else {
      // Failure: the dots come to rest at the bottom, dim.
      put(
        out,
        i,
        lerp(-0.7, 0.7, n === 1 ? 0.5 : i / (n - 1)),
        0.62,
        0.35,
        0.9,
        i === 0,
      );
    }
  }
}

/**
 * Draws one orb into a canvas. Framework-agnostic: the React wrapper (and
 * anything else) creates one per canvas and calls `update` when its inputs
 * change. Plain 2D canvas only (no WebGL, no filters).
 */
export class Orb {
  readonly canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D;
  private opts: Required<
    Omit<OrbOptions, "progress" | "reducedMotion" | "outcome">
  > & {
    progress?: OrbProgress;
    outcome: OrbOutcome | null;
    reducedMotion?: boolean;
  };
  private colors: Palette | null = null;
  private visible = false;
  private reduced = prefersReducedMotion();
  private enteredAt = now();
  private outcomeAt = 0;
  private stepAt = now();
  private morphFrom: Dot[] | null = null;
  private morphAt = 0;
  private dots: Dot[] = [];
  private shown: Dot[] = [];
  private stop: (() => void) | null = null;
  private cleanups: (() => void)[] = [];
  /** Draw cost, for the benchmark: frames drawn and total milliseconds. */
  readonly stats = { frames: 0, ms: 0 };

  constructor(canvas: HTMLCanvasElement, options: OrbOptions) {
    this.canvas = canvas;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("q-orbs: 2D canvas is not available");
    this.ctx = ctx;
    // The benchmark page collects every orb's draw cost here (absent elsewhere).
    (globalThis as { __orbs?: { frames: number; ms: number }[] }).__orbs?.push(
      this.stats,
    );
    this.opts = { speed: 1, paused: false, outcome: null, ...options };
    this.resize();
    this.cleanups.push(
      watchVisibility(canvas, (v) => {
        this.visible = v;
        this.schedule();
      }),
      onThemeChange(() => {
        this.colors = null;
        this.drawNow();
      }),
      onReducedMotionChange(() => {
        this.reduced = prefersReducedMotion();
        this.schedule();
      }),
    );
    this.drawNow();
  }

  update(options: Partial<OrbOptions>): void {
    const prev = this.opts;
    const next = {
      ...prev,
      ...options,
      outcome:
        options.outcome === undefined
          ? prev.outcome
          : (options.outcome ?? null),
    };
    const t = now();
    if (next.state !== prev.state || next.outcome !== prev.outcome) {
      // Morph from what is on screen now into the new layout.
      this.morphFrom = this.shown.map((d) => ({ ...d }));
      this.morphAt = t;
    }
    if (next.state !== prev.state) this.enteredAt = t;
    if (next.outcome !== prev.outcome) this.outcomeAt = t;
    if (next.progress?.done !== prev.progress?.done) this.stepAt = t;
    const resized = next.size !== prev.size;
    this.opts = next;
    if (resized) this.resize();
    this.schedule();
    this.drawNow();
  }

  destroy(): void {
    this.stop?.();
    this.stop = null;
    for (const c of this.cleanups) c();
    this.cleanups = [];
  }

  private get reducedMotion(): boolean {
    return this.opts.reducedMotion ?? this.reduced;
  }

  private resize(): void {
    const dpr = Math.min(
      MAX_DPR,
      typeof devicePixelRatio === "number" ? devicePixelRatio : 1,
    );
    const px = this.opts.size;
    this.canvas.width = Math.round(px * dpr);
    this.canvas.height = Math.round(px * dpr);
    this.canvas.style.width = `${px}px`;
    this.canvas.style.height = `${px}px`;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  /** Whether the orb still has motion to show (otherwise it holds a still frame). */
  private moving(t: number): boolean {
    if (this.morphFrom && t - this.morphAt < MORPH_MS) return true;
    if (this.opts.outcome)
      return this.opts.outcome === "success" && t - this.outcomeAt < PULSE_MS;
    if (this.opts.paused || this.reducedMotion) return false;
    const mod = STATES[this.opts.state];
    if (!mod.loops) return t - this.enteredAt < 1000;
    if (this.opts.state === "optimizing" || this.opts.state === "sweeping")
      return t - this.stepAt < 600;
    return true;
  }

  private schedule(): void {
    const want =
      this.visible &&
      !(typeof document !== "undefined" && document.hidden) &&
      this.moving(now());
    if (want && !this.stop) this.stop = subscribe((t) => this.tick(t));
    else if (!want && this.stop) {
      this.stop();
      this.stop = null;
    }
  }

  private tick(t: number): void {
    this.draw(t);
    if (!this.moving(t)) this.schedule();
  }

  private drawNow(): void {
    this.draw(now());
  }

  private draw(nowMs: number): void {
    const start = typeof performance !== "undefined" ? performance.now() : 0;
    const { state, size, speed, progress, outcome } = this.opts;
    const mod = STATES[state];
    const design = mod.designs[size];
    const frozen = isFrozen();
    const still = this.reducedMotion || this.opts.paused;
    const t = still ? design.still : (nowMs / 1000) * speed;
    const since = frozen
      ? t
      : still
        ? design.still
        : ((nowMs - this.enteredAt) / 1000) * speed;
    const stepAge = still || frozen ? 1 : (nowMs - this.stepAt) / 1000;
    const out = this.dots;
    out.length = design.dots;
    if (outcome) {
      if (!mod.settle?.(size, outcome, out))
        settleGeneric(outcome, design.dots, out);
    } else design.frame({ t, since, progress, stepAge }, out);

    let pulse = 1;
    if (outcome === "success" && !still) {
      const u = (nowMs - this.outcomeAt) / PULSE_MS;
      if (u < 1) pulse = 1 + 0.45 * Math.sin(Math.PI * Math.min(1, u));
    }
    const morph =
      this.morphFrom && !still ? ease((nowMs - this.morphAt) / MORPH_MS) : 1;
    if (morph >= 1) this.morphFrom = null;

    this.colors ??= palette(this.canvas);
    const ctx = this.ctx;
    const half = size / 2;
    const reach = half - design.radius * 2.2;
    ctx.clearRect(0, 0, size, size);
    const shown = this.shown;
    shown.length = Math.max(out.length, this.morphFrom?.length ?? 0);
    for (let i = 0; i < shown.length; i++) {
      const to = out[i];
      const from = this.morphFrom?.[i];
      let x: number;
      let y: number;
      let a: number;
      let s: number;
      let accent = false;
      if (to && from) {
        x = lerp(from.x, to.x, morph);
        y = lerp(from.y, to.y, morph);
        a = lerp(from.a, to.a, morph);
        s = lerp(from.s, to.s, morph);
        accent = morph < 0.5 ? !!from.accent : !!to.accent;
      } else if (to) {
        // A dot the new state has and the old did not: grow in from the centre.
        x = to.x * morph;
        y = to.y * morph;
        a = to.a * morph;
        s = to.s;
        accent = !!to.accent;
      } else if (from) {
        // A dot the new state does not have: fade out where it was.
        x = from.x;
        y = from.y;
        a = from.a * (1 - morph);
        s = from.s;
      } else continue;
      put(shown, i, x, y, a, s, accent);
      if (a <= 0.01) continue;
      ctx.globalAlpha = Math.min(1, a);
      ctx.fillStyle = accent ? this.colors.accent : this.colors.ink;
      ctx.beginPath();
      ctx.arc(
        half + x * reach,
        half + y * reach,
        design.radius * s * pulse,
        0,
        TAU,
      );
      ctx.fill();
    }
    shown.length = out.length;
    ctx.globalAlpha = 1;
    if (start) {
      this.stats.frames++;
      this.stats.ms += performance.now() - start;
    }
  }
}
