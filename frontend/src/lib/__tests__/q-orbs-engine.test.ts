import { ORB_SIZES, ORB_STATES, Orb, STATES, freeze } from "@qstudio/q-orbs";
import { afterEach, describe, expect, it } from "vitest";

/** A canvas stand-in that records the dots drawn (node has no DOM canvas). */
function fakeCanvas() {
  const arcs: { x: number; y: number; r: number }[] = [];
  const ctx = {
    setTransform() {},
    clearRect() {
      arcs.length = 0;
    },
    beginPath() {},
    arc(x: number, y: number, r: number) {
      arcs.push({ x, y, r });
    },
    fill() {},
    globalAlpha: 1,
    fillStyle: "",
  };
  const canvas = {
    width: 0,
    height: 0,
    style: {} as Record<string, string>,
    getContext: () => ctx,
  };
  return { canvas: canvas as unknown as HTMLCanvasElement, arcs };
}

(globalThis as { getComputedStyle?: unknown }).getComputedStyle = () => ({
  getPropertyValue: () => "",
});
(globalThis as { window?: unknown }).window ??= globalThis;

afterEach(() => freeze(null));

describe("Q-Orbs designs", () => {
  it("has three separately tuned designs per state, not scaled copies", () => {
    for (const state of ORB_STATES) {
      const d = STATES[state].designs;
      expect(new Set(ORB_SIZES.map((s) => d[s].dots)).size, state).toBe(3);
      expect(d[20].dots).toBeLessThan(d[64].dots);
    }
  });

  it("is deterministic: the same time gives the same frame", () => {
    for (const state of ORB_STATES) {
      const a: never[] = [];
      const b: never[] = [];
      const input = {
        t: 1.234,
        since: 0.5,
        stepAge: 1,
        progress: { done: 3, total: 10 },
      };
      STATES[state].designs[40].frame(input, a);
      STATES[state].designs[40].frame(input, b);
      expect(a).toEqual(b);
      expect(a).toHaveLength(STATES[state].designs[40].dots);
    }
  });

  it("keeps every dot inside the orb", () => {
    for (const state of ORB_STATES)
      for (const size of ORB_SIZES)
        for (const t of [0, 0.7, 1.9, 3.3]) {
          const out: { x: number; y: number }[] = [];
          STATES[state].designs[size].frame(
            { t, since: t, stepAge: t, progress: { done: 40, total: 50 } },
            out as never,
          );
          for (const d of out) {
            expect(Math.abs(d.x), `${state} ${size}`).toBeLessThanOrEqual(1.01);
            expect(Math.abs(d.y), `${state} ${size}`).toBeLessThanOrEqual(1.01);
          }
        }
  });

  it("moves the optimizer one step per real iteration, and not otherwise", () => {
    const at = (done: number) => {
      const out: { x: number; accent?: boolean }[] = [];
      STATES.optimizing.designs[40].frame(
        { t: 5, since: 5, stepAge: 5, progress: { done } },
        out as never,
      );
      return out.find((d) => d.accent)?.x;
    };
    expect(at(3)).toEqual(at(3));
    expect(at(4)).not.toEqual(at(3));
  });

  it("fills sweep cells only as real points complete", () => {
    const lit = (done: number) => {
      const out: { a: number }[] = [];
      STATES.sweeping.designs[40].frame(
        { t: 0, since: 0, stepAge: 5, progress: { done, total: 20 } },
        out as never,
      );
      return out.filter((d) => d.a > 0.5).length;
    };
    expect(lit(0)).toBe(0);
    expect(lit(10)).toBe(10);
    expect(lit(20)).toBe(20);
  });
});

describe("Q-Orbs engine", () => {
  it("morphs between states instead of cutting", () => {
    freeze(1000);
    const { canvas, arcs } = fakeCanvas();
    const orb = new Orb(canvas, { state: "building", size: 64 });
    const before = arcs.map((a) => ({ ...a }));
    orb.update({ state: "compiling" });
    const draw = (ms: number) =>
      (orb as unknown as { draw: (t: number) => void }).draw(ms);
    draw(1000 + 225);
    const mid = arcs.map((a) => ({ ...a }));
    draw(1000 + 2000);
    const after = arcs.map((a) => ({ ...a }));
    // Halfway, dot 0 is between where it was and where it is going.
    expect(mid[0].x).not.toBeCloseTo(before[0].x, 3);
    expect(mid[0].x).not.toBeCloseTo(after[0].x, 3);
    orb.destroy();
  });

  it("caps the device pixel ratio at 2", () => {
    (globalThis as { devicePixelRatio?: number }).devicePixelRatio = 3;
    const { canvas } = fakeCanvas();
    const orb = new Orb(canvas, { state: "queued", size: 40 });
    expect(canvas.width).toBe(80);
    orb.destroy();
  });
});
