import { useEffect, useRef } from "react";

/**
 * Pixel spaceships drifting through a starfield behind "Name your project".
 *
 * Drawn at a third of the screen's resolution and scaled up without smoothing, so every
 * pixel is a crisp block. It answers the form: a keystroke flares the nearest ship's
 * engine, a free name brings the lead ship into line, and creating the project launches
 * it. Reduced motion draws one still frame; a hidden tab stops drawing; about 30 fps.
 */

export type FleetMood = "idle" | "typing" | "valid" | "invalid" | "launch";

const SCALE = 3;
/** Screen pixels per sprite pixel, in the low-resolution canvas (a ship is about 60 px wide). */
const SP = 2;
const FRAME_MS = 1000 / 30;

// Original sprites, facing right. Palette: h hull, b body, a accent, w window, k cockpit.
export const SHIPS: string[][] = [
  [
    "..hh.......",
    "..haah.....",
    "hhhbbbbhh..",
    "hbbbwwbbbk.",
    "hhhbbbbhh..",
    "..haah.....",
    "..hh.......",
  ],
  ["hh......", "hbbaa...", "hbbbbwk.", "hbbaa...", "hh......"],
  [
    "...hh....",
    "..hbbh...",
    "hhbbbbaa.",
    "hbbwwbbbk",
    "hhbbbbaa.",
    "..hbbh...",
    "...hh....",
  ],
];

// Mid-tones that read on the dark and the light theme alike.
export const PALETTE: Record<string, string> = {
  h: "#6E7681",
  b: "#B8BEC6",
  a: "#3FC1C9",
  w: "#4B9FE1",
  k: "#E0A33B",
};

type Ship = {
  sprite: string[];
  x: number;
  y: number;
  lane: number;
  speed: number;
  flare: number;
};

type Star = { x: number; y: number; depth: number };

export function seeded(seed: number) {
  let s = seed >>> 0 || 1;
  return () => {
    s ^= s << 13;
    s ^= s >>> 17;
    s ^= s << 5;
    return (s >>> 0) / 4294967296;
  };
}

export function PixelFleet({
  mood,
  sparks,
}: {
  mood: FleetMood;
  /** Increments on each keystroke: the nearest ship's engine flares. */
  sparks: number;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const moodRef = useRef(mood);
  const sparkRef = useRef(sparks);
  const pending = useRef(0);
  moodRef.current = mood;

  useEffect(() => {
    if (sparks !== sparkRef.current) {
      pending.current += 1;
      sparkRef.current = sparks;
    }
  }, [sparks]);

  useEffect(() => {
    const el = canvas.current;
    const ctx = el?.getContext("2d");
    if (!el || !ctx) return;
    const reduced = window.matchMedia?.(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    const rand = seeded(20261106);
    let w = 0;
    let h = 0;
    let stars: Star[] = [];
    let ships: Ship[] = [];

    const layout = () => {
      w = Math.max(1, Math.ceil(el.clientWidth / SCALE));
      h = Math.max(1, Math.ceil(el.clientHeight / SCALE));
      el.width = w;
      el.height = h;
      ctx.imageSmoothingEnabled = false;
      stars = Array.from({ length: Math.round((w * h) / 700) }, () => ({
        x: rand() * w,
        y: rand() * h,
        depth: 1 + Math.floor(rand() * 3),
      }));
      const lanes = [0.16, 0.3, 0.72, 0.84, 0.92];
      ships = lanes.map((lane, i) => ({
        sprite: SHIPS[i % SHIPS.length],
        x: rand() * w,
        y: lane * h,
        lane: lane * h,
        speed: 6 + rand() * 7,
        flare: 0,
      }));
    };

    const drawSprite = (s: Ship) => {
      const rows = s.sprite;
      const top = Math.round(s.y - (rows.length * SP) / 2);
      const left = Math.round(s.x);
      rows.forEach((row, r) => {
        for (let c = 0; c < row.length; c++) {
          const color = PALETTE[row[c]];
          if (!color) continue;
          ctx.fillStyle = color;
          ctx.fillRect(left + c * SP, top + r * SP, SP, SP);
        }
      });
      // The engine: a flickering exhaust behind the middle row, longer when it flares.
      const mid = top + Math.floor(rows.length / 2) * SP;
      const len = 1 + Math.round(rand() * 2 + s.flare * 7);
      for (let k = 1; k <= len; k++) {
        ctx.fillStyle = k <= 1 + s.flare * 2 ? "#FFB347" : "#E07A3B";
        ctx.globalAlpha = Math.max(0.2, 1 - k / (len + 1));
        ctx.fillRect(left - k * SP, mid, SP, SP);
      }
      ctx.globalAlpha = 1;
    };

    const step = (dt: number, t: number) => {
      const m = moodRef.current;
      if (pending.current > 0) {
        pending.current = 0;
        const centre = w / 2;
        let best = ships[0];
        for (const s of ships)
          if (Math.abs(s.x - centre) < Math.abs(best.x - centre)) best = s;
        best.flare = 1;
      }
      for (const [i, s] of ships.entries()) {
        s.flare = Math.max(0, s.flare - dt * 1.6);
        const lead = i === 0;
        if (lead && m === "valid") {
          // Into line: ease towards a holding point beside the form, on the left.
          s.x += (w * 0.2 - s.x) * Math.min(1, dt * 1.5);
          s.y += (h * 0.5 - s.y) * Math.min(1, dt * 2);
          s.flare = Math.max(s.flare, 0.25);
        } else if (lead && m === "launch") {
          s.speed = Math.min(s.speed + dt * 260, 320);
          s.flare = 1;
          s.x += s.speed * dt;
          if (s.x > w + 20) s.x = w + 20; // gone: stays off screen
        } else {
          if (lead) s.speed += (9 - s.speed) * Math.min(1, dt);
          s.y += (s.lane + Math.sin(t / 900 + i) * 2 - s.y) * Math.min(1, dt);
          s.x += (s.speed + s.flare * 30) * dt;
          if (s.x > w + 14) s.x = -16 * SP;
        }
      }
      for (const st of stars) {
        st.x -= (st.depth * 2 + (m === "launch" ? 40 : 0)) * dt;
        if (st.x < 0) st.x += w;
      }
    };

    const draw = () => {
      ctx.clearRect(0, 0, w, h);
      for (const st of stars) {
        ctx.fillStyle = "#8A8A8A";
        ctx.globalAlpha = st.depth === 3 ? 0.7 : 0.35;
        ctx.fillRect(Math.round(st.x), Math.round(st.y), 1, 1);
      }
      ctx.globalAlpha = 1;
      for (const s of ships) drawSprite(s);
    };

    layout();
    if (reduced) {
      draw();
      return;
    }
    const resize =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(() => layout());
    resize?.observe(el);
    let raf = 0;
    let last = performance.now();
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop);
      if (now - last < FRAME_MS) return; // about 30 fps
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      step(dt, now);
      draw();
    };
    const visibility = () => {
      cancelAnimationFrame(raf);
      if (document.visibilityState === "visible") {
        last = performance.now();
        raf = requestAnimationFrame(loop);
      }
    };
    raf = requestAnimationFrame(loop);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      cancelAnimationFrame(raf);
      resize?.disconnect();
      document.removeEventListener("visibilitychange", visibility);
    };
  }, []);

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 opacity-80"
    >
      <canvas
        ref={canvas}
        className="h-full w-full"
        style={{ imageRendering: "pixelated" }}
      />
    </div>
  );
}
