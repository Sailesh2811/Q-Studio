export { Orb, type OrbOptions } from "./core/engine";
export { animating, freeze, isFrozen } from "./core/clock";
/**
 * Shared internals, public for other canvas animations on the same page (the
 * Aiden mascot): one clock, one visibility observer, one theme watcher.
 */
export { now, subscribe, type Tick } from "./core/clock";
export { MAX_DPR, watchVisibility } from "./core/engine";
export {
  onReducedMotionChange,
  onThemeChange,
  prefersReducedMotion,
} from "./core/theme";
export {
  ORB_SIZES,
  ORB_STATES,
  type OrbOutcome,
  type OrbProgress,
  type OrbSize,
  type OrbState,
} from "./core/types";
export { STATES } from "./states";

import type { OrbOutcome, OrbState } from "./core/types";
import { STATES } from "./states";

/** The default accessible label for a state, e.g. "Compiling circuit…". */
export function orbLabel(state: OrbState): string {
  return STATES[state].label;
}

/** Text that always accompanies a final frame: outcomes are never colour alone. */
export const OUTCOME_LABELS: Record<OrbOutcome, string> = {
  success: "Done",
  failure: "Failed",
  warning: "Finished with warnings",
};
