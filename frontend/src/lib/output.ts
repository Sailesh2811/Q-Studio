import { useSyncExternalStore } from "react";

/**
 * Output: named channels of log lines (the core's own, and one per extension from M3), shown in the bottom
 * panel's Output tab. Lines live in memory for this window only; each channel keeps its last 2000.
 */

export type OutputLine = { t: number; text: string; level: "info" | "warn" | "error" };

const MAX = 2000;
const channels = new Map<string, OutputLine[]>();
const listeners = new Set<() => void>();
let version = 0;

export function appendOutput(
  channel: string,
  text: string,
  level: OutputLine["level"] = "info",
  t: number = Date.now(),
) {
  const lines = channels.get(channel) ?? [];
  lines.push({ t, text, level });
  if (lines.length > MAX) lines.splice(0, lines.length - MAX);
  channels.set(channel, lines);
  version++;
  for (const l of listeners) l();
}

export function clearOutput(channel: string) {
  channels.delete(channel);
  version++;
  for (const l of listeners) l();
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

/** Re-renders on every new line; returns the channels and their lines. */
export function useOutput(): { version: number; channels: Map<string, OutputLine[]> } {
  const v = useSyncExternalStore(
    subscribe,
    () => version,
    () => version,
  );
  return { version: v, channels };
}
