import type {
  Design,
  Dot,
  FrameInput,
  OrbSize,
  OrbState,
  StateModule,
} from "../core/types";

/** Per-size tuning every design has, plus the state's own knobs. */
export type Tuning = {
  dots: number;
  radius: number;
  tempo: number;
  still: number;
};

/**
 * Builds a state from one frame function and three tunings. The frame
 * function is called with the tuning of the size being drawn, so the 20, 40
 * and 64 px designs differ in dot count, radius, tempo and any knob a state
 * adds (layers, rings, grid shape…).
 */
export function defineState<T extends Tuning>(spec: {
  state: OrbState;
  label: string;
  loops?: boolean;
  sizes: Record<OrbSize, T>;
  frame: (tuning: T, input: FrameInput, out: Dot[]) => void;
  /** Optional final frame for an outcome (otherwise the engine's generic one). */
  settle?: (
    tuning: T,
    outcome: "success" | "failure" | "warning",
    out: Dot[],
  ) => boolean;
}): StateModule & {
  settle?: (
    size: OrbSize,
    outcome: "success" | "failure" | "warning",
    out: Dot[],
  ) => boolean;
} {
  const designs = {} as Record<OrbSize, Design>;
  for (const size of [20, 40, 64] as const) {
    const tuning = spec.sizes[size];
    designs[size] = {
      dots: tuning.dots,
      radius: tuning.radius,
      tempo: tuning.tempo,
      still: tuning.still,
      frame: (input, out) =>
        spec.frame(tuning, { ...input, t: input.t * tuning.tempo }, out),
    };
  }
  const settle = spec.settle;
  return {
    state: spec.state,
    label: spec.label,
    loops: spec.loops ?? true,
    designs,
    settle: settle
      ? (size, outcome, out) => settle(spec.sizes[size], outcome, out)
      : undefined,
  };
}
