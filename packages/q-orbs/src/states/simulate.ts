import { TAU, cycle, ease, hash, lerp, put, spherePoint } from "../core/math";
import type { Dot } from "../core/types";
import { defineState } from "./define";

/**
 * queued — waiting for a worker or a QPU. An orderly, slow orbit; on the
 * panel size an inner ring turns the other way. (The real queue position,
 * when known, is shown beside the orb as text.)
 */
export const queued = defineState({
  state: "queued",
  label: "Queued…",
  sizes: {
    20: { dots: 6, radius: 1.2, tempo: 1, still: 0, inner: 0 },
    40: { dots: 10, radius: 1.6, tempo: 1, still: 0, inner: 0 },
    64: { dots: 22, radius: 1.7, tempo: 1, still: 0, inner: 8 },
  },
  frame: (k, { t }, out) => {
    const outer = k.dots - k.inner;
    for (let i = 0; i < outer; i++) {
      const a = (TAU * i) / outer + t * 0.35;
      put(
        out,
        i,
        0.72 * Math.cos(a),
        0.72 * Math.sin(a),
        i === 0 ? 1 : 0.55,
        1,
        i === 0,
      );
    }
    for (let j = 0; j < k.inner; j++) {
      const a = (TAU * j) / k.inner - t * 0.22;
      put(out, outer + j, 0.38 * Math.cos(a), 0.38 * Math.sin(a), 0.35, 0.8);
    }
  },
});

/** Points on a Bloch sphere turning about a tilted axis, projected flat; depth sets opacity. */
function blochCloud(
  n: number,
  t: number,
  scale: number,
  out: Dot[],
  from = 0,
): void {
  const spin = t * 0.5;
  const tilt = 0.45;
  for (let i = 0; i < n; i++) {
    const [x0, y0, z0] = spherePoint(i, n);
    const x1 = x0 * Math.cos(spin) + z0 * Math.sin(spin);
    const z1 = -x0 * Math.sin(spin) + z0 * Math.cos(spin);
    const y2 = y0 * Math.cos(tilt) - z1 * Math.sin(tilt);
    const z2 = y0 * Math.sin(tilt) + z1 * Math.cos(tilt);
    put(
      out,
      from + i,
      scale * x1,
      -scale * y2,
      0.2 + 0.75 * ((z2 + 1) / 2),
      0.75 + 0.35 * ((z2 + 1) / 2),
    );
  }
}

/**
 * superposing — a simulation is running. A soft cloud of dots breathing over
 * the surface of a Bloch sphere; the accent dot is the pole, |0⟩.
 */
export const superposing = defineState({
  state: "superposing",
  label: "Simulating…",
  sizes: {
    20: { dots: 10, radius: 1.12, tempo: 1, still: 0.7 },
    40: { dots: 28, radius: 1.4, tempo: 1, still: 0.7 },
    64: { dots: 56, radius: 1.5, tempo: 1, still: 0.7 },
  },
  frame: (k, { t }, out) => {
    const breathe = 0.78 + 0.07 * Math.sin((TAU * t) / 2.6);
    blochCloud(k.dots - 1, t, breathe, out);
    put(out, k.dots - 1, 0, -breathe, 1, 1.2, true);
  },
});

/**
 * entangling — composing multi-qubit blocks. Dots come in pairs whose
 * motions mirror each other through the centre: move one and its partner
 * answers, wherever it is on the orb.
 */
export const entangling = defineState({
  state: "entangling",
  label: "Entangling registers…",
  sizes: {
    20: { dots: 8, radius: 1.2, tempo: 1, still: 0.9 },
    40: { dots: 16, radius: 1.6, tempo: 1, still: 0.9 },
    64: { dots: 28, radius: 1.6, tempo: 1, still: 0.9 },
  },
  frame: (k, { t }, out) => {
    const pairs = k.dots / 2;
    for (let p = 0; p < pairs; p++) {
      const a = 0.7 + 0.5 * hash(p, 3);
      const b = 0.9 + 0.6 * hash(p, 4);
      const r = 0.35 + 0.42 * hash(p, 5);
      const x = r * Math.sin(a * t + TAU * hash(p, 6));
      const y = r * Math.sin(b * t + TAU * hash(p, 7));
      const alpha = 0.45 + 0.5 * (0.5 + 0.5 * Math.sin(t * 1.3 + p));
      put(out, 2 * p, x, y, alpha, 1, p === 0);
      put(out, 2 * p + 1, -x, -y, alpha, 1);
    }
  },
});

/**
 * interfering — Grover, QFT or phase-estimation stages. Rings of dots light
 * up in fringes, cos² of the radius against time; the fringes sharpen as the
 * pattern builds, then fade before it starts again.
 */
export const interfering = defineState({
  state: "interfering",
  label: "Interfering amplitudes…",
  sizes: {
    20: { dots: 13, radius: 1.12, tempo: 1, still: 1.1, rings: [5, 8] },
    40: { dots: 30, radius: 1.4, tempo: 1, still: 1.1, rings: [6, 10, 14] },
    64: { dots: 54, radius: 1.5, tempo: 1, still: 1.1, rings: [6, 11, 16, 21] },
  },
  frame: (k, { t }, out) => {
    const u = cycle(t, 3.6);
    const sharp = 1 + 2.5 * ease(u / 0.7);
    const fade = 1 - ease((u - 0.8) / 0.2);
    let i = 0;
    k.rings.forEach((count, ring) => {
      const r = lerp(
        0.22,
        0.82,
        k.rings.length === 1 ? 1 : ring / (k.rings.length - 1),
      );
      const fringe = Math.cos(9 * r - t * 3.1) ** 2;
      for (let j = 0; j < count; j++, i++) {
        const a = (TAU * j) / count + ring * 0.3;
        const lit = fringe ** sharp;
        put(
          out,
          i,
          r * Math.cos(a),
          r * Math.sin(a),
          (0.2 + 0.8 * lit) * (0.45 + 0.55 * fade),
          0.8 + 0.4 * lit,
          i === 0,
        );
      }
    });
  },
});

/**
 * measuring — sampling. The cloud collapses onto a few bright outcomes,
 * holds them, then reforms into a superposition.
 */
export const measuring = defineState({
  state: "measuring",
  label: "Measuring…",
  sizes: {
    20: { dots: 9, radius: 1.2, tempo: 1, still: 1.45, outcomes: 2 },
    40: { dots: 24, radius: 1.5, tempo: 1, still: 1.45, outcomes: 3 },
    64: { dots: 44, radius: 1.6, tempo: 1, still: 1.45, outcomes: 4 },
  },
  frame: (k, { t }, out) => {
    const u = cycle(t, 2.4);
    const collapse = ease((u - 0.3) / 0.22) * (1 - ease((u - 0.72) / 0.24));
    blochCloud(k.dots, t * 0.6, 0.78, out);
    for (let i = 0; i < k.dots; i++) {
      const o = Math.floor(hash(i, 9) * k.outcomes);
      const a = (TAU * o) / k.outcomes - Math.PI / 2;
      const d = out[i];
      d.x = lerp(d.x, 0.4 * Math.cos(a), collapse);
      d.y = lerp(d.y, 0.4 * Math.sin(a), collapse);
      d.a = lerp(d.a, 1, collapse);
      d.s = lerp(d.s, 1.25, collapse);
      d.accent = i === 0;
    }
  },
});
