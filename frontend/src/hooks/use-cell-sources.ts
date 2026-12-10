import { api } from "@/lib/api/client";
import { type Op, cregsOf, toQasm } from "@/lib/circuit-model";
import type { NodeCell } from "@/lib/notebook/cells";
import { toQStudioGraph } from "@/lib/qstudio-graph";
import type { FlowNodeData } from "@/types";
import { useEffect, useMemo, useRef, useState } from "react";

/** How a cell shows its node: the SDK call, or a circuit as Qiskit or QASM 3. */
export type CellLanguage = "sdk" | "qiskit" | "qasm";

export const isCircuitBlock = (cell: NodeCell) => cell.type === "circuit_block";

export const languagesFor = (cell: NodeCell): CellLanguage[] =>
  isCircuitBlock(cell) ? ["qiskit", "qasm"] : ["sdk"];

export type CellSource =
  | { status: "loading" }
  | { status: "ready"; text: string }
  | { status: "error"; message: string };

const paramsOf = (cell: NodeCell) =>
  (cell.node.data as FlowNodeData).params ?? {};

/** What a cell's text depends on: its type, params and chosen language. */
export const sourceKey = (cell: NodeCell, language: CellLanguage) =>
  `${language}|${cell.type}|${JSON.stringify(paramsOf(cell))}`;

/**
 * The text of every node cell, fetched from the server (the SDK call, or a
 * circuit block's Qiskit) or emitted locally (a circuit block's QASM 3, the
 * same text the micro composer shows). Cached by content, so a cell whose
 * node did not change is never fetched again; SDK calls go in one batch.
 */
export function useCellSources(
  cells: NodeCell[],
  languages: Record<string, CellLanguage>,
): Record<string, CellSource> {
  const cache = useRef(new Map<string, CellSource>());
  const [version, setVersion] = useState(0);

  const wanted = useMemo(
    () =>
      cells.map((cell) => {
        const language = languages[cell.path] ?? languagesFor(cell)[0];
        return { cell, language, key: sourceKey(cell, language) };
      }),
    [cells, languages],
  );

  useEffect(() => {
    const controller = new AbortController();
    const missing = wanted.filter(({ key }) => !cache.current.has(key));
    if (!missing.length) return;
    // A fetch this effect abandoned (the cells changed again) must not write: its keys may already
    // belong to the next fetch, and an error cached here would stick, since the cache is by content.
    const settle = (key: string, value: CellSource) => {
      if (controller.signal.aborted) return;
      cache.current.set(key, value);
    };
    for (const { key } of missing)
      cache.current.set(key, { status: "loading" });

    const sdk = missing.filter((m) => m.language === "sdk");
    const jobs: Promise<unknown>[] = [];
    if (sdk.length) {
      jobs.push(
        api
          .nodeSources(
            sdk.map(({ cell }) => ({
              type: cell.type,
              params: paramsOf(cell),
            })),
            controller.signal,
          )
          .then(({ sources }) =>
            sdk.forEach(({ key }, i) => {
              const s = sources[i];
              settle(
                key,
                s && "source" in s
                  ? { status: "ready", text: s.source }
                  : { status: "error", message: s?.error ?? "No code." },
              );
            }),
          ),
      );
    }
    for (const { cell, key, language } of missing) {
      if (language === "qasm") {
        const p = paramsOf(cell);
        const ops = (p.ops ?? []) as Op[];
        const n = Number(p.num_qubits ?? 1);
        settle(key, {
          status: "ready",
          text: toQasm(
            ops,
            n,
            (p.cregs as Record<string, number>) ?? cregsOf(ops, n),
          ),
        });
      } else if (language === "qiskit") {
        const graph = toQStudioGraph([cell.node], [], cell.label);
        jobs.push(
          api.nodeCode(graph, cell.id, controller.signal).then((res) => {
            const text = res.sections.map((s) => s.python ?? "").join("\n");
            settle(
              key,
              text.trim()
                ? { status: "ready", text: text.trimEnd() }
                : {
                    status: "error",
                    message:
                      res.errors.map((e) => e.message).join(" ") ||
                      "No Qiskit form for this circuit.",
                  },
            );
          }),
        );
      }
    }
    Promise.allSettled(jobs).then((results) => {
      if (controller.signal.aborted) return;
      for (const r of results) {
        if (
          r.status === "rejected" &&
          (r.reason as Error)?.name !== "AbortError"
        ) {
          for (const { key } of missing)
            if (cache.current.get(key)?.status === "loading")
              settle(key, {
                status: "error",
                message: (r.reason as Error)?.message ?? "Could not load code.",
              });
        }
      }
      if (!controller.signal.aborted) setVersion((v) => v + 1);
    });
    return () => {
      controller.abort();
      // Unfinished fetches are retried on the next render.
      for (const { key } of missing)
        if (cache.current.get(key)?.status === "loading")
          cache.current.delete(key);
    };
  }, [wanted]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: version re-reads the cache
  return useMemo(() => {
    const out: Record<string, CellSource> = {};
    for (const { cell, key } of wanted)
      out[cell.path] = cache.current.get(key) ?? { status: "loading" };
    return out;
  }, [wanted, version]);
}
