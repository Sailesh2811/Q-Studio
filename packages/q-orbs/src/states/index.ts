import type { Dot, OrbSize, OrbState, StateModule } from "../core/types";
import { building, compiling, routing } from "./build-compile";
import {
  cached,
  deploying,
  optimizing,
  sweeping,
  verifying,
  waking,
} from "./progress";
import {
  entangling,
  interfering,
  measuring,
  queued,
  superposing,
} from "./simulate";

type Module = StateModule & {
  settle?: (
    size: OrbSize,
    outcome: "success" | "failure" | "warning",
    out: Dot[],
  ) => boolean;
};

export const STATES: Record<OrbState, Module> = {
  building,
  compiling,
  routing,
  queued,
  superposing,
  entangling,
  interfering,
  measuring,
  optimizing,
  sweeping,
  verifying,
  deploying,
  waking,
  cached,
};
