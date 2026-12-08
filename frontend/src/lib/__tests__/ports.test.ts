import { nodeDefinition } from "@/data/node-catalog";
import { qsId } from "@/data/qstudio-catalog";

const nodeDefinitionSync = (type: string) => nodeDefinition(qsId(type));
import {
  checkConnection,
  compat,
  edgeClassOf,
  edgeExtras,
  edgeKindOf,
  isUnitary,
  modifierLabel,
  nodeTypeOf,
  qubitMapProblem,
  withExtras,
} from "@/lib/ports";
import { toQStudioGraph } from "@/lib/qstudio-graph";
import type { Edge, Node } from "@xyflow/react";
import { describe, expect, it } from "vitest";

const node = (
  id: string,
  type: string,
  params: Record<string, unknown> = {},
): Node => ({
  id,
  type: "crystal",
  position: { x: 0, y: 0 },
  data: { definition: qsId(type), params },
});

const conn = (
  source: string,
  sourceHandle: string,
  target: string,
  targetHandle: string,
) => ({
  source,
  sourceHandle,
  target,
  targetHandle,
});

describe("compat table (generated from the backend)", () => {
  it("rejects Counts → QReg with the backend's reason", () => {
    const v = compat("Counts", "QReg");
    expect(v.ok).toBe(false);
    expect(!v.ok && v.reason).toContain(
      "Counts is a measured classical result",
    );
  });

  it("classifies edges", () => {
    expect(compat("QReg", "QReg")).toEqual({ ok: true, edge: "coherent" });
    expect(compat("Unitary", "Oracle")).toEqual({
      ok: true,
      edge: "subroutine",
    });
    expect(compat("Counts", "Bitstrings")).toEqual({
      ok: true,
      edge: "classical",
    });
  });
});

describe("checkConnection", () => {
  const nodes = [
    node("prep", "state_prep", { n: 3 }),
    node("m", "measure"),
    node("g", "grover", { n: 3 }),
    node("g2", "grover", { n: 2 }),
    node("o", "bitstrings_to_oracle", { n: 3 }),
  ];

  it("accepts a typed coherent edge", () => {
    expect(checkConnection(nodes, [], conn("prep", "out", "g", "in"))).toEqual({
      ok: true,
    });
  });

  it("rejects Counts → QReg", () => {
    const v = checkConnection(nodes, [], conn("m", "counts", "g", "in"));
    expect(v.ok).toBe(false);
  });

  it("lets qubits of another width through to the qubit mapper", () => {
    expect(checkConnection(nodes, [], conn("prep", "out", "g2", "in"))).toEqual(
      { ok: true, needsMap: true },
    );
    const mapped: Edge = {
      id: "x",
      ...conn("prep", "out", "g2", "in"),
      data: { qubit_map: [0, 2] },
    };
    expect(checkConnection(nodes, [], mapped)).toEqual({ ok: true });
  });

  it("rejects a gate of the wrong width, counting ctrl", () => {
    const o2 = node("o2", "bitstrings_to_oracle", { n: 2 });
    const v = checkConnection(
      [...nodes, o2],
      [],
      conn("o2", "oracle", "g", "oracle"),
    );
    expect(!v.ok && v.reason).toContain("Width mismatch: Oracle[2]");
    const withCtrl: Edge = {
      id: "y",
      ...conn("o2", "oracle", "g", "oracle"),
      data: { modifiers: { ctrl: 1 } },
    };
    expect(checkConnection([...nodes, o2], [], withCtrl).ok).toBe(true);
  });

  it("enforces no-cloning and single inputs", () => {
    const edges: Edge[] = [{ id: "a", ...conn("prep", "out", "g", "in") }];
    const v = checkConnection(nodes, edges, conn("prep", "out", "m", "in"));
    expect(!v.ok && v.reason).toContain("no-cloning");
    const w = checkConnection(nodes, edges, conn("prep", "out", "g", "in"));
    expect(w.ok).toBe(false);
  });

  it("rejects cycles", () => {
    const edges: Edge[] = [
      { id: "a", ...conn("g", "out", "m", "in") },
      { id: "b", ...conn("m", "counts", "o", "bits") },
    ];
    const v = checkConnection(nodes, edges, conn("o", "oracle", "g", "oracle"));
    expect(!v.ok && v.reason).toContain("cycle");
  });

  it("styles edges by class", () => {
    const e: Edge = { id: "x", ...conn("o", "oracle", "g", "oracle") };
    expect(edgeClassOf(nodes, e)).toBe("subroutine");
  });

  it("gives every edge its formal kind", () => {
    const kind = (s: string, sp: string, t: string, tp: string) =>
      edgeKindOf(nodes, { id: "k", ...conn(s, sp, t, tp) });
    expect(kind("prep", "out", "g", "in")).toBe("compose");
    expect(kind("g", "out", "m", "in")).toBe("measure");
    expect(kind("o", "oracle", "g", "oracle")).toBe("invoke");
    expect(kind("m", "counts", "o", "bits")).toBe("dataflow");
  });
});

describe("toQStudioGraph", () => {
  it("emits backend node types and ports", () => {
    const g = toQStudioGraph(
      [node("g", "grover", { n: 3, marked: ["101"] }), node("m", "measure")],
      [{ id: "e", ...conn("g", "out", "m", "in") }],
    );
    expect(g.nodes[0]).toEqual({
      id: "g",
      type: "grover",
      params: { n: 3, marked: ["101"] },
    });
    expect(g.schema).toBe("qstudio-graph/v0.3");
    expect(g.edges[0]).toMatchObject({
      source: "g",
      sourcePort: "out",
      target: "m",
      targetPort: "in",
      kind: "measure",
    });
  });
});

describe("resolvePorts mirrors the backend's dynamic ports", () => {
  it("adds θ inputs and a counts output to measuring circuit blocks", async () => {
    const { resolvePorts } = await import("@/lib/ports");
    const { nodeDefinition } = await import("@/data/node-catalog");
    const def = nodeDefinition(qsId("circuit_block"));
    if (!def) throw new Error("circuit_block missing");
    const plain = resolvePorts(def, {
      num_qubits: 1,
      ops: [{ op: "h", q: [0] }],
    });
    expect(plain.outputs.map((p) => p.id)).toEqual(["out", "unitary"]);
    // A measuring block is not a gate: no Unitary output, a Counts output.
    const measuring = resolvePorts(def, {
      num_qubits: 1,
      symbols: { theta: 2 },
      ops: [{ op: "measure", q: [0], c: "c" }],
    });
    expect(measuring.outputs.map((p) => p.id)).toEqual(["out", "counts"]);
    expect(measuring.inputs.map((p) => p.id)).toEqual(["in", "theta"]);
  });
});

describe("node types and unitarity mirror the backend", () => {
  const def = (type: string) => {
    const d = nodeDefinitionSync(type);
    if (!d) throw new Error(`${type} missing`);
    return d;
  };

  it("reads the formal type from the manifest", () => {
    expect(def("grover").nodeType).toBe("algorithm");
    expect(def("qft").nodeType).toBe("subroutine");
    expect(def("measure").nodeType).toBe("measurement");
    expect(isUnitary(def("qft"))).toBe(true);
    expect(isUnitary(def("grover"))).toBe(false);
  });

  it("detects circuit-block unitarity and promotion", () => {
    const cb = def("circuit_block");
    const gate = { num_qubits: 1, ops: [{ op: "t", q: [0] }] };
    expect(isUnitary(cb, gate)).toBe(true);
    expect(isUnitary(cb, { ...gate, ops: [{ op: "reset", q: [0] }] })).toBe(
      false,
    );
    expect(nodeTypeOf(cb, gate)).toBe("circuit_block");
    expect(nodeTypeOf(cb, { ...gate, promoted: { name: "T" } })).toBe(
      "subroutine",
    );
  });

  it("validates qubit maps like the Build Factory", () => {
    expect(qubitMapProblem([1, null, 0], 2, 3)).toBeNull();
    expect(qubitMapProblem([0, 1], 2, 3)).toContain("has 2 entries");
    expect(qubitMapProblem([0, 0, null], 2, 3)).toContain("mapped twice");
    expect(qubitMapProblem([0, 4, null], 2, 3)).toContain("does not exist");
  });

  it("stores modifiers without identity values", () => {
    const e: Edge = { id: "e", ...conn("a", "unitary", "b", "oracle") };
    const m = withExtras(e, { modifiers: { inv: true, ctrl: 0, power: 1 } });
    expect(edgeExtras(m)).toEqual({ modifiers: { inv: true } });
    expect(modifierLabel({ inv: true, ctrl: 2, power: 3, repeat: 2 })).toBe(
      "inv · ctrl 2 · ^3 · ×2",
    );
    expect(withExtras(m, { modifiers: undefined }).data).toBeUndefined();
  });
});
