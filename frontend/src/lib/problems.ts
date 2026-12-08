import { useSyncExternalStore } from "react";

/** Problems reported by extensions (problems.set), shown in the bottom panel's Problems tab. */

export type Problem = { extension: string; message: string; severity: "error" | "warning" | "info"; source?: string };

let problems: Problem[] = [];
const listeners = new Set<() => void>();

export function setExtensionProblems(ext: string, items: { message: string; severity?: string; source?: string }[]) {
  problems = [
    ...problems.filter((p) => p.extension !== ext),
    ...items.slice(0, 500).map((i) => ({
      extension: ext,
      message: String(i.message).slice(0, 1000),
      severity: (i.severity === "error" || i.severity === "warning" ? i.severity : "info") as Problem["severity"],
      source: i.source ? String(i.source).slice(0, 200) : undefined,
    })),
  ];
  for (const l of listeners) l();
}

export function clearExtensionProblems(ext: string) {
  setExtensionProblems(ext, []);
}

export function useProblems(): Problem[] {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => problems,
    () => problems,
  );
}
