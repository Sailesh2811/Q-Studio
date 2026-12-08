/**
 * One animation clock for every orb on the page.
 *
 * A single requestAnimationFrame loop draws the orbs that are visible; it
 * stops when none is (offscreen, hidden tab, paused, reduced motion). Frames
 * read the time from this clock, so an orb that was paused or offscreen
 * resumes in phase with the others.
 */

export type Tick = (nowMs: number) => void;

const active = new Set<Tick>();
let frame = 0;
/** A fixed time for snapshots (set by the dev demo page through `freeze`). */
let frozenMs: number | null = null;

export function now(): number {
  if (frozenMs !== null) return frozenMs;
  return typeof performance !== "undefined" ? performance.now() : Date.now();
}

export function isFrozen(): boolean {
  return frozenMs !== null;
}

/** Freeze (or with null, release) the shared clock: tests and the demo page. */
export function freeze(ms: number | null): void {
  frozenMs = ms;
}

function loop(): void {
  frame = 0;
  if (!active.size) return;
  const t = now();
  for (const tick of active) tick(t);
  if (frozenMs === null) frame = requestAnimationFrame(loop);
}

function wake(): void {
  if (!frame && active.size && typeof requestAnimationFrame !== "undefined")
    frame = requestAnimationFrame(loop);
}

export function subscribe(tick: Tick): () => void {
  active.add(tick);
  wake();
  return () => {
    active.delete(tick);
  };
}

/** Number of orbs currently animating (for tests and the benchmark page). */
export function animating(): number {
  return active.size;
}

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
    } else wake();
  });
}
