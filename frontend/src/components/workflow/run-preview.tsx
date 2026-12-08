import { BetaPriceNote } from "@/components/batteries/beta-price";
import { fmtBatteries } from "@/hooks/use-batteries";
import {
  type ConditionSet,
  type PreviewResponse,
  type PreviewStage,
  api,
} from "@/lib/api/client";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { useEffect, useState } from "react";

/**
 * Before you run: what each stage will be once compiled for this backend —
 * the same compile the run does, so the numbers are the executed circuit's.
 * Runtime appears only when this exact circuit has run before.
 */
export function RunPreview({
  graph,
  backend,
  conditions,
}: {
  graph: QStudioGraph;
  backend: string;
  conditions: Partial<ConditionSet>;
}) {
  const [state, setState] = useState<
    | { kind: "loading" }
    | { kind: "ready"; preview: PreviewResponse }
    | { kind: "error"; message: string }
  >({ kind: "loading" });
  const key = JSON.stringify([graph.nodes, graph.edges, backend, conditions]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed by content
  useEffect(() => {
    if (!graph.nodes.length) return;
    const ctrl = new AbortController();
    setState({ kind: "loading" });
    const timer = window.setTimeout(() => {
      api
        .preview(graph, [backend], { [backend]: conditions }, ctrl.signal)
        .then((preview) => setState({ kind: "ready", preview }))
        .catch((e: Error) => {
          if (e.name !== "AbortError")
            setState({ kind: "error", message: e.message });
        });
    }, 400);
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [key]);

  return (
    <section className="flex flex-col gap-2">
      <h2 className="text-[13px] font-semibold text-foreground">
        Before you run
        <span className="ml-2 font-normal text-faint">
          compiled for {backend}
          {state.kind === "ready" && state.preview.ok
            ? compiledWith(state.preview.stages)
            : ""}
        </span>
      </h2>
      {state.kind === "loading" ? (
        <p className="text-caption text-faint">Compiling…</p>
      ) : state.kind === "error" ? (
        <p className="text-caption text-faint">No preview: {state.message}</p>
      ) : !state.preview.ok ? (
        <p className="text-caption text-port-params">{state.preview.error}</p>
      ) : (
        <div className="overflow-hidden rounded-lg bg-panel">
          <table className="w-full text-left text-caption">
            <thead className="text-faint">
              <tr>
                {[
                  "stage",
                  "qubits",
                  "depth",
                  "2-qubit gates",
                  "shots",
                  "runtime",
                  ...(state.preview.cost ? ["batteries"] : []),
                ].map((h) => (
                  <th key={h} className="px-3 py-2 font-normal">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="font-mono text-foreground">
              {state.preview.stages.map((s) => (
                <tr key={s.stage} className="border-t border-ink/[0.04]">
                  <td className="px-3 py-1.5">
                    {s.stage} <span className="text-faint">{s.engine}</span>
                  </td>
                  {s.error ? (
                    <td
                      colSpan={4}
                      className="px-3 py-1.5 font-sans text-port-params"
                    >
                      {s.error}
                    </td>
                  ) : s.engine === "quantum" && !s.late_bound ? (
                    <>
                      <td className="px-3 py-1.5">{s.qubits}</td>
                      <td className="px-3 py-1.5">{s.depth}</td>
                      <td className="px-3 py-1.5">{s.two_qubit_gates}</td>
                      <td className="px-3 py-1.5">{s.shots ?? "exact"}</td>
                    </>
                  ) : (
                    <td
                      colSpan={4}
                      className="px-3 py-1.5 font-sans text-faint"
                    >
                      {s.late_bound
                        ? `${s.qubits} qubits · ${s.note}`
                        : s.work
                          ? s.work.circuits !== undefined
                            ? `kernel: ${s.work.circuits.toLocaleString()} circuits × ${s.work.shots_each} shots`
                            : `training: ≤ ${s.work.circuit_evaluations?.toLocaleString()} circuit evaluations (${s.bounds?.optimizer ?? ""})`
                          : s.bounds
                            ? `training: up to ${s.bounds.max_iters} iterations (${s.bounds.optimizer})`
                            : s.engine === "hybrid"
                              ? "runs circuits on the backend (no training loop)"
                              : "classical step"}
                      {s.work ? (
                        <span className="block text-[11px]">
                          {s.work.basis}
                        </span>
                      ) : null}
                    </td>
                  )}
                  <td
                    className="px-3 py-1.5"
                    title={
                      s.runtime_ms
                        ? `median of ${s.runtime_ms.runs} earlier run${s.runtime_ms.runs > 1 ? "s" : ""} of this exact circuit on ${s.backend}`
                        : "shown once this circuit has run on this backend"
                    }
                  >
                    {s.runtime_ms
                      ? `~${Math.round(s.runtime_ms.median)} ms`
                      : "—"}
                  </td>
                  {state.preview.cost ? (
                    <td
                      className="px-3 py-1.5"
                      title={
                        state.preview.cost.cached
                          ? "served from cache"
                          : (s.cost?.basis ?? s.cost?.note ?? "")
                      }
                    >
                      {state.preview.cost.cached
                        ? "0"
                        : s.cost?.batteries == null
                          ? "—"
                          : `${s.cost.estimate ? "~" : ""}${fmtBatteries(s.cost.batteries)}`}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {state.kind === "ready" && state.preview.cost?.billing?.beta ? (
        <BetaPriceNote billing={state.preview.cost.billing} />
      ) : null}
      {state.kind === "ready" && state.preview.cost ? (
        <p className="text-caption text-muted-foreground">
          {state.preview.cost.cached ? (
            <>
              This run will use{" "}
              <span className="text-foreground">0 batteries</span>: an identical
              run is cached.
            </>
          ) : state.preview.cost.complete ? (
            <>
              This run will use{" "}
              <span className="font-mono text-foreground">
                {state.preview.cost.estimate ? "~" : ""}
                {fmtBatteries(state.preview.cost.total)}
              </span>{" "}
              batteries.
            </>
          ) : state.preview.cost.total > 0 ? (
            <>
              At least{" "}
              <span className="font-mono text-foreground">
                ~{fmtBatteries(state.preview.cost.total)}
              </span>{" "}
              batteries; stages marked — are known after they have run once.
            </>
          ) : (
            "The battery cost is known after this circuit has run once on this backend."
          )}
        </p>
      ) : null}
      <p className="text-xxs text-faint">
        From the same compile the run uses (optimisation level, transpiler
        seed). Runtime is the median of earlier runs of this exact circuit;
        battery estimates (~) come from that runtime.
      </p>
    </section>
  );
}

/** " with pytket · level 2" when a stage was compiled by a non-default choice. */
function compiledWith(stages: PreviewStage[]): string {
  const s = stages.find((x) => x.compiler);
  if (!s?.compiler) return "";
  return ` with ${s.compiler} · level ${s.optimization_level}`;
}
