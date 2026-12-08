import { CircuitGrid } from "@/components/composer/circuit-grid";
import { api } from "@/lib/api/client";
import type { Op } from "@/lib/circuit-model";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { useEffect, useState } from "react";

type Circuit = { ops: Op[]; numQubits: number };

const noop = () => undefined;

/**
 * The circuit as a gate diagram, drawn by the composer's grid (read-only
 * here). A Circuit Block draws its own ops; any other node is expanded by
 * the server exactly as the compiler would, then read back from its QASM 3.
 */
export function CircuitView({
  graph,
  path,
  own,
}: {
  graph: QStudioGraph;
  path: string;
  /** A Circuit Block's own ops: drawn without asking the server. */
  own?: Circuit;
}) {
  const [circuit, setCircuit] = useState<Circuit | null>(own ?? null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const key = JSON.stringify(graph);
  const ownKey = own ? JSON.stringify(own) : "";

  // biome-ignore lint/correctness/useExhaustiveDependencies: refetch when the graph changes
  useEffect(() => {
    if (own) {
      setCircuit(own);
      return;
    }
    let live = true;
    setError(null);
    (async () => {
      const code = await api.nodeCode(graph, path);
      const qasm = code.sections.map((s) => s.qasm3).find(Boolean);
      if (!qasm)
        throw new Error(
          code.errors.map((e) => e.message).join(" ") ||
            "This node has no circuit of its own (it is classical).",
        );
      const parsed = await api.parseQasm(qasm);
      return { ops: parsed.ops as Op[], numQubits: parsed.num_qubits };
    })()
      .then((c) => live && setCircuit(c))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [key, path, ownKey]);

  if (error)
    return <p className="text-caption text-muted-foreground">{error}</p>;
  if (!circuit)
    return <p className="text-caption text-faint">Drawing the circuit…</p>;
  if (!circuit.ops.length)
    return (
      <p className="text-caption text-muted-foreground">An empty circuit.</p>
    );
  return (
    <div className="custom-scroll overflow-x-auto rounded-lg bg-background/50 p-2">
      <CircuitGrid
        ops={circuit.ops}
        numQubits={circuit.numQubits}
        selected={selected}
        onSelect={setSelected}
        onInsert={noop}
        onMove={noop}
      />
      <p className="px-1 pt-1 text-[11px] text-faint">
        {circuit.numQubits} qubit{circuit.numQubits === 1 ? "" : "s"} ·{" "}
        {circuit.ops.length} operations · read-only (edit the code, or the
        circuit in the composer)
      </p>
    </div>
  );
}
