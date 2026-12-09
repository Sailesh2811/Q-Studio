import { cn } from "@/lib/cn";
import { useEffect, useRef } from "react";

/**
 * Two wave sources just above the top edge and their interference, drawn in the accent colour: the
 * double-slit picture, the bright fringes fanning down as hyperbolas, with a slow swell of light
 * moving out from the sources. It sits behind the greeting and fades to nothing before the lists
 * begin. Computed at a quarter of the screen's resolution and scaled up smoothly, about twenty
 * frames a second; a hidden tab stops it, a theme change recolours it, and reduced motion draws one
 * still frame.
 */

/** Screen pixels per computed cell. */
const CELL = 4;
const FRAME_MS = 1000 / 20;
/** The swell of light moves out one wavelength in this time. */
const PERIOD_MS = 11000;
/** Peak opacity of a bright fringe, per theme: quiet enough to sit behind text. */
const PEAK = { dark: 0.15, light: 0.09 };

function smooth(t: number): number {
  const x = Math.min(1, Math.max(0, t));
  return x * x * (3 - 2 * x);
}

export function InterferenceField({ className }: { className?: string }) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const reduced =
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

    let w = 0;
    let h = 0;
    let img: ImageData | null = null;
    let rgb = [63, 193, 201];
    let peak = PEAK.dark;
    let fadeX = new Float32Array(0);
    let fadeY = new Float32Array(0);

    // The colour is the canvas's own text colour (text-accent), so the theme decides it.
    const readColour = () => {
      const m = getComputedStyle(canvas).color.match(/\d+(\.\d+)?/g);
      if (m && m.length >= 3) rgb = m.slice(0, 3).map(Number);
      peak =
        document.documentElement.dataset.theme === "light"
          ? PEAK.light
          : PEAK.dark;
    };

    const resize = () => {
      const r = canvas.getBoundingClientRect();
      w = Math.max(1, Math.round(r.width / CELL));
      h = Math.max(1, Math.round(r.height / CELL));
      canvas.width = w;
      canvas.height = h;
      img = ctx.createImageData(w, h);
      fadeX = new Float32Array(w);
      for (let x = 0; x < w; x++)
        fadeX[x] = smooth(Math.min(x, w - 1 - x) / (w * 0.16));
      fadeY = new Float32Array(h);
      for (let y = 0; y < h; y++) fadeY[y] = 1 - smooth((y / h - 0.04) / 0.86);
    };

    const draw = (t: number) => {
      if (!img) return;
      const d = img.data;
      // The sources sit above the top edge, a third of the width apart, right of the greeting.
      const sx1 = w * 0.36;
      const sx2 = w * 0.72;
      const sy = -h * 0.35;
      // Fringes: where the two path lengths differ by a whole wavelength. About seven across.
      const kf = (2 * Math.PI) / Math.max(10, w / 9);
      // The swell: a long wave of brightness travelling out from both sources.
      const kc = (2 * Math.PI) / Math.max(20, w / 4);
      const phase = (2 * Math.PI * (t % PERIOD_MS)) / PERIOD_MS;
      const [cr, cg, cb] = rgb;
      let i = 0;
      for (let y = 0; y < h; y++) {
        const dy = y - sy;
        const dy2 = dy * dy;
        const fy = fadeY[y] * peak * 255;
        for (let x = 0; x < w; x++) {
          const dx1 = x - sx1;
          const dx2 = x - sx2;
          const r1 = Math.sqrt(dx1 * dx1 + dy2);
          const r2 = Math.sqrt(dx2 * dx2 + dy2);
          const band = 0.5 + 0.5 * Math.cos(kf * (r1 - r2));
          const swell = 0.5 + 0.5 * Math.cos(kc * (r1 + r2) * 0.5 - phase);
          d[i] = cr;
          d[i + 1] = cg;
          d[i + 2] = cb;
          d[i + 3] = (band * band * (0.55 + 0.45 * swell) * fy * fadeX[x]) | 0;
          i += 4;
        }
      }
      ctx.putImageData(img, 0, 0);
    };

    const start = performance.now();
    const since = () => performance.now() - start;
    let raf = 0;
    let last = 0;
    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      if (now - last < FRAME_MS) return;
      last = now;
      draw(now - start);
    };
    const run = () => {
      if (!raf && !reduced && !document.hidden)
        raf = requestAnimationFrame(tick);
    };
    const stop = () => {
      cancelAnimationFrame(raf);
      raf = 0;
    };
    const onVisibility = () => (document.hidden ? stop() : run());

    readColour();
    resize();
    draw(0);
    document.addEventListener("visibilitychange", onVisibility);
    const sizes =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(() => {
            resize();
            draw(since());
          });
    sizes?.observe(canvas);
    const themes =
      typeof MutationObserver === "undefined"
        ? null
        : new MutationObserver(() => {
            readColour();
            draw(since());
          });
    themes?.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    run();
    return () => {
      stop();
      sizes?.disconnect();
      themes?.disconnect();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  return (
    <div
      aria-hidden="true"
      className={cn("pointer-events-none select-none", className)}
    >
      <canvas ref={ref} className="h-full w-full text-accent" />
    </div>
  );
}
