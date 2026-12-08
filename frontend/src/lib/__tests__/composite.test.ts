import { qsId } from "@/data/qstudio-catalog";
import {
  compositeGraph,
  groupAsComposite,
  nodeAtPath,
  toFlow,
  ungroupComposite,
  writeComposite,
} from "@/lib/composite";
import { toQStudioGraph } from "@/lib/qstudio-graph";
import type { Edge, Node } from "@xyflow/react";
import { describe, expect, it } from "vitest";

const node = (
  id: string,
  type: string,
  params: Record<string, unknown> = {},
  x = 0,
): Node => ({
  id,
  type: "crystal",
  position: { x, y: 0 },
  data: { definition: qsId(type), params },
});
const edge = (s: string, sp: string, t: string, tp: string): Edge => ({
  id: `${s}.${sp}->${t}.${tp}`,
  source: s,
  sourceHandle: sp,
  target: t,
  targetHandle: tp,
});

// prep → qft → iqft → measure ; group the two Fourier blocks
const state = {
  nodes: [
    node("prep", "state_prep", { n: 3 }),
    node("f", "qft", { n: 3 }, 300),
    node("fi", "iqft", { n: 3 }, 600),
    node("m", "measure", {}, 900),
  ],
  edges: [
    edge("prep", "out", "f", "in"),
    edge("f", "out", "fi", "in"),
    edge("fi", "out", "m", "in"),
  ],
};

describe("groupAsComposite", () => {
  const res = groupAsComposite(state, ["f", "fi"], "c1", "Fourier pair");
  if (!res.ok) throw new Error(res.reason);
  const comp = res.state.nodes.find((n) => n.id === "c1") as Node;
  const g = compositeGraph(comp);

  it("moves the selection inside and derives ports from boundary edges", () => {
    expect(res.state.nodes.map((n) => n.id).sort()).toEqual([
      "c1",
      "m",
      "prep",
    ]);
    expect(g.nodes.map((n) => n.id)).toEqual(["f", "fi"]);
    expect(g.edges).toEqual([
      { source: "f", sourcePort: "out", target: "fi", targetPort: "in" },
    ]);
    expect(g.inputs).toEqual([
      { name: "in", kind: "QReg", arity: 3, to: ["f", "in"] },
    ]);
    expect(g.outputs).toEqual([
      { name: "out", kind: "QReg", arity: 3, from: ["fi", "out"] },
    ]);
  });

  it("rewires outer edges to the composite's ports", () => {
    expect(res.state.edges.map((e) => e.id).sort()).toEqual([
      "c1.out->m.in",
      "prep.out->c1.in",
    ]);
  });

  it("serialises to the backend's inline-composite shape", () => {
    const qg = toQStudioGraph(res.state.nodes, res.state.edges);
    const c = qg.nodes.find((n) => n.id === "c1");
    expect(c?.type).toBe("composite");
    expect((c?.params.graph as { outputs: unknown[] }).outputs).toHaveLength(1);
  });

  it("ungroups back to the original wiring", () => {
    const back = ungroupComposite(res.state, "c1");
    expect(back.nodes.map((n) => n.id).sort()).toEqual([
      "f",
      "fi",
      "m",
      "prep",
    ]);
    expect(back.edges.map((e) => e.id).sort()).toEqual(
      state.edges.map((e) => e.id).sort(),
    );
  });

  it("prunes exported ports (and outer edges) whose inner block was deleted", () => {
    const innerFlow = toFlow(g);
    const edited = {
      nodes: innerFlow.nodes.filter((n) => n.id !== "fi"),
      edges: [],
    };
    const next = writeComposite(res.state, "c1", edited);
    const ng = compositeGraph(next.nodes.find((n) => n.id === "c1") as Node);
    expect(ng.outputs).toEqual([]);
    expect(next.edges.map((e) => e.id)).toEqual(["prep.out->c1.in"]);
  });

  it("resolves blocks inside composites by path", () => {
    expect(nodeAtPath(res.state, "c1/fi")?.id).toBe("fi");
    expect(nodeAtPath(res.state, "c1/nope")).toBeUndefined();
  });

  it("refuses unknown nodes", () => {
    const withUnknown = {
      nodes: [
        ...state.nodes,
        {
          id: "x",
          type: "crystal",
          position: { x: 0, y: 0 },
          data: { definition: "hadamard-layer" },
        },
      ],
      edges: state.edges,
    };
    const r = groupAsComposite(withUnknown, ["f", "x"], "c2");
    expect(r.ok).toBe(false);
  });
});

describe("edge modifiers and qubit maps survive grouping", () => {
  const withData = {
    nodes: [
      node("prep", "state_prep", { n: 2 }),
      node("b", "circuit_block", { num_qubits: 3, ops: [] }, 300),
      node(
        "t",
        "circuit_block",
        { num_qubits: 1, ops: [{ op: "t", q: [0] }] },
        300,
      ),
      node("q", "qpe", { t: 3 }, 600),
      node("m", "measure", {}, 900),
    ],
    edges: [
      { ...edge("prep", "out", "b", "in"), data: { qubit_map: [1, null, 0] } },
      {
        ...edge("t", "unitary", "q", "unitary"),
        data: { modifiers: { inv: true } },
      },
      edge("b", "out", "m", "in"),
    ],
  };

  it("keeps them on inner edges and back out on ungroup", () => {
    const res = groupAsComposite(withData, ["prep", "b", "t", "q"], "c9");
    if (!res.ok) throw new Error(res.reason);
    const g = compositeGraph(
      res.state.nodes.find((n) => n.id === "c9") as Node,
    );
    expect(g.edges).toContainEqual({
      source: "prep",
      sourcePort: "out",
      target: "b",
      targetPort: "in",
      qubit_map: [1, null, 0],
    });
    expect(g.edges).toContainEqual({
      source: "t",
      sourcePort: "unitary",
      target: "q",
      targetPort: "unitary",
      modifiers: { inv: true },
    });
    const back = ungroupComposite(res.state, "c9");
    const map = back.edges.find((e) => e.target === "b");
    expect(map?.data).toEqual({ qubit_map: [1, null, 0] });
    const inv = back.edges.find((e) => e.target === "q");
    expect(inv?.data).toEqual({ modifiers: { inv: true } });
    // The backend graph carries them too.
    const graph = toQStudioGraph(back.nodes, back.edges);
    expect(graph.edges.find((e) => e.target === "q")).toMatchObject({
      kind: "invoke",
      modifiers: { inv: true },
    });
  });
});
