/** Every state a Q-Orb can show. Each one is tied to a real platform event. */
export const ORB_STATES = [
  "building",
  "compiling",
  "routing",
  "queued",
  "superposing",
  "entangling",
  "interfering",
  "measuring",
  "optimizing",
  "sweeping",
  "verifying",
  "deploying",
  "waking",
  "cached",
] as const;

export type OrbState = (typeof ORB_STATES)[number];

/** Separately tuned designs, not scaled copies: inline text, node badges, panels. */
export const ORB_SIZES = [20, 40, 64] as const;
export type OrbSize = (typeof ORB_SIZES)[number];

/** How a finished job ended: drawn as a final frame, always with a text label. */
export type OrbOutcome = "success" | "failure" | "warning";

/** Real progress, for the two states that have it (optimizing, sweeping). */
export type OrbProgress = {
  /** Iterations done, or points done. */
  done: number;
  /** Points in the sweep; for a loop, its iteration limit (when known). */
  total?: number;
};

/** One dot of a frame, in a unit box centred on the orb: x and y in [-1, 1]. */
export type Dot = {
  x: number;
  y: number;
  /** Opacity, 0..1. */
  a: number;
  /** Radius multiplier (1 = the design's dot radius). */
  s: number;
  /** The single brand-accent dot a state may have. */
  accent?: boolean;
};

export type FrameInput = {
  /** Shared clock, seconds (already multiplied by the instance's speed). */
  t: number;
  /** Seconds since this instance entered the state. */
  since: number;
  progress?: OrbProgress;
  /** Seconds since the progress last changed (a real step happened). */
  stepAge: number;
};

/** A state's design at one size. */
export type Design = {
  /** Dots in a frame. */
  dots: number;
  /** Dot radius, CSS px at this size. */
  radius: number;
  /** Time scale of the motion (1 = the state's base tempo). */
  tempo: number;
  /** The clock value (s) of the frame shown when motion is reduced. */
  still: number;
  /** Positions of all dots at a moment. Pure: same input, same frame. */
  frame: (input: FrameInput, out: Dot[]) => void;
};

export type StateModule = {
  state: OrbState;
  /** Default accessible label, e.g. "Compiling circuit…". */
  label: string;
  /** False for one-shot states (cached): they play once and hold. */
  loops: boolean;
  designs: Record<OrbSize, Design>;
};
