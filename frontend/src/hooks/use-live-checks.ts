import { type Diagnostic, api } from "@/lib/api/client";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { useEffect, useRef, useState } from "react";

export type LiveChecks = {
  /** "offline": the backend could not be reached, so nothing was checked. */
  status: "idle" | "checking" | "ok" | "problems" | "offline";
  errors: Diagnostic[];
  warnings: Diagnostic[];
};

const IDLE: LiveChecks = { status: "idle", errors: [], warnings: [] };

/**
 * Build-check the graph on the backend shortly after each edit, so errors
 * appear on the node or edge they concern while you build, not only at Run.
 * The Build Factory is the single judge; nothing here re-implements it.
 * Checked against the ideal simulator, or against the chosen backend when
 * that one is not set up (a missing secret shows on the canvas, with its fix).
 */
export function useLiveChecks(
  graph: QStudioGraph,
  {
    unavailableBackend = null,
    projectId,
    delayMs = 500,
  }: {
    unavailableBackend?: string | null;
    /** Whose secrets count (with the org's) for a backend that lacks only a secret. */
    projectId?: string;
    delayMs?: number;
  } = {},
): LiveChecks {
  const [checks, setChecks] = useState<LiveChecks>(IDLE);
  const target = unavailableBackend ?? "aer_statevector";
  const key =
    JSON.stringify(graph.nodes) +
    JSON.stringify(graph.edges) +
    target +
    (projectId ?? "");
  const latest = useRef(0);
  const current = useRef(graph);
  current.current = graph;

  // Re-check when the graph's content changes (`key`); the object itself is
  // rebuilt on every render.
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed by content
  useEffect(() => {
    const graph = current.current;
    if (!graph.nodes.length) {
      setChecks(IDLE);
      return;
    }
    const ticket = ++latest.current;
    const timer = window.setTimeout(() => {
      setChecks((c) => ({ ...c, status: "checking" }));
      api
        .validate(graph, [target], projectId)
        .then((report) => {
          if (ticket !== latest.current) return;
          setChecks({
            status: report.errors.length ? "problems" : "ok",
            errors: report.errors,
            warnings: report.warnings,
          });
        })
        .catch(() => {
          if (ticket === latest.current)
            setChecks({ status: "offline", errors: [], warnings: [] });
        });
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [key, delayMs]);

  return checks;
}

/**
 * Diagnostics for one composite scope: node and edge paths are made local
 * (`comp/inner` → `inner` inside `comp`), and anything deeper is reported on
 * the composite that contains it.
 */
export function scopeDiagnostics(
  diags: Diagnostic[],
  scope: string[],
): { diag: Diagnostic; node?: string; edge?: string }[] {
  const prefix = scope.length ? `${scope.join("/")}/` : "";
  const local = (path: string | undefined) => {
    if (path === undefined) return undefined;
    if (!path.startsWith(prefix)) return undefined;
    return path.slice(prefix.length);
  };
  const out: { diag: Diagnostic; node?: string; edge?: string }[] = [];
  for (const diag of diags) {
    const node = local(diag.node);
    const edge = local(diag.edge);
    const inScope =
      (diag.node === undefined && diag.edge === undefined && !scope.length) ||
      node !== undefined ||
      edge !== undefined;
    if (!inScope) continue;
    out.push({
      diag,
      // Deeper paths belong to the composite node at this level.
      node: node?.split("/")[0],
      edge: edge?.includes("/") ? undefined : edge,
    });
  }
  return out;
}
