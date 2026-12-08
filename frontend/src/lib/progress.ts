import type { RunEvent } from "@/lib/api/client";

/**
 * What a progress bar may show, from real reports only: a percentage and
 * bytes only when the total is known, a speed only once two reports a
 * measurable time apart exist. Otherwise the bar is indeterminate.
 */
export type Progress = {
  name: string;
  done: number | null;
  total: number | null;
  unit: "bytes" | "items";
  /** units per second, measured; null until it can be. */
  rate: number | null;
  final: boolean;
};

export function percent(p: Progress): number | null {
  if (p.total == null || p.total <= 0 || p.done == null) return null;
  return Math.max(0, Math.min(100, (p.done / p.total) * 100));
}

/** The latest state of each named load in a run's events (optionally one node's). */
export function progressFrom(
  events: readonly RunEvent[],
  node?: string,
): Progress[] {
  const by = new Map<string, { first: RunEvent; last: RunEvent }>();
  for (const e of events) {
    if (e.type !== "progress" || !e.name) continue;
    if (node && e.node !== node) continue;
    const seen = by.get(e.name);
    if (seen) seen.last = e;
    else by.set(e.name, { first: e, last: e });
  }
  return [...by.values()].map(({ first, last }) => {
    const dt = (last.t ?? 0) - (first.t ?? 0);
    const moved = (last.done ?? 0) - (first.done ?? 0);
    return {
      name: last.name ?? "",
      done: last.done ?? null,
      total: last.total ?? null,
      unit: last.unit ?? "bytes",
      rate: dt >= 0.05 && moved > 0 ? moved / dt : null,
      final: !!last.final,
    };
  });
}

/** 1536 → "1.5 kB" (decimal units, as storage is sold). */
export function formatBytes(n: number): string {
  if (n < 1000) return `${n} B`;
  const units = ["kB", "MB", "GB", "TB"];
  let v = n;
  let i = -1;
  do {
    v /= 1000;
    i++;
  } while (v >= 1000 && i < units.length - 1);
  return `${v.toFixed(v < 10 ? 1 : 0)} ${units[i]}`;
}
