/**
 * Undo/redo for one workflow's graph.
 *
 * Every edit, from the canvas or the notebook, reaches the workspace as a
 * whole new graph state, so history is a stack of earlier states. Changes
 * that arrive close together (a drag, typing in a cell) fold into one step:
 * a step starts only after `coalesceMs` without an edit. Pure, so the
 * workspace keeps it in a ref and tests drive it with a fake clock.
 */

export type History<T> = {
  past: T[];
  future: T[];
  /** When the last edit was recorded; 0 forces the next edit to a new step. */
  lastAt: number;
};

export const HISTORY_CAP = 200;
export const COALESCE_MS = 500;

export function emptyHistory<T>(): History<T> {
  return { past: [], future: [], lastAt: 0 };
}

/** Record an edit that replaced `before`. Clears redo. */
export function record<T>(
  history: History<T>,
  before: T,
  now: number,
  { cap = HISTORY_CAP, coalesceMs = COALESCE_MS } = {},
): History<T> {
  const continues =
    history.past.length > 0 &&
    history.lastAt > 0 &&
    now - history.lastAt < coalesceMs;
  return {
    past: continues ? history.past : [...history.past, before].slice(-cap),
    future: [],
    lastAt: now,
  };
}

/** Step back: the state to show, and the new history; null if nothing to undo. */
export function undo<T>(
  history: History<T>,
  current: T,
): { history: History<T>; state: T } | null {
  const state = history.past.at(-1);
  if (state === undefined) return null;
  return {
    state,
    history: {
      past: history.past.slice(0, -1),
      future: [current, ...history.future],
      lastAt: 0,
    },
  };
}

export function redo<T>(
  history: History<T>,
  current: T,
): { history: History<T>; state: T } | null {
  const state = history.future[0];
  if (state === undefined) return null;
  return {
    state,
    history: {
      past: [...history.past, current],
      future: history.future.slice(1),
      lastAt: 0,
    },
  };
}
