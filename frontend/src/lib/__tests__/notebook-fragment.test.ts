import { addNode, insertFragment } from "@/lib/notebook/edit";
import { describe, expect, it } from "vitest";

const grover = {
  nodes: [
    { id: "oracle", type: "bitstrings_to_oracle", params: { n: 3 } },
    { id: "grover", type: "grover", params: { n: 3 } },
    { id: "measure", type: "measure", params: { n: 3 } },
  ],
  edges: [
    {
      source: "oracle",
      sourcePort: "oracle",
      target: "grover",
      targetPort: "oracle",
    },
    {
      source: "grover",
      sourcePort: "out",
      target: "measure",
      targetPort: "in",
    },
  ],
  attach: { input: { node: "oracle", port: "bits" } },
};

describe("insertFragment", () => {
  it("adds real nodes and the edges between them", () => {
    const { state, paths, skipped } = insertFragment(
      { nodes: [], edges: [] },
      grover,
      null,
      1000,
    );
    expect(skipped).toEqual([]);
    expect(paths).toHaveLength(3);
    expect(
      state.nodes.map((n) => (n.data as { definition: string }).definition),
    ).toEqual(["qs.bitstrings_to_oracle", "qs.grover", "qs.measure"]);
    expect(
      state.edges.map((e) => `${e.sourceHandle}->${e.targetHandle}`),
    ).toEqual(["oracle->oracle", "out->in"]);
  });

  it("wires the selected cell in when its output fits, and skips what doesn't", () => {
    const start = addNode({ nodes: [], edges: [] }, "qs.grover", null, 1);
    if (!start) throw new Error("no grover");
    const qft = {
      nodes: [{ id: "qft", type: "qft", params: { n: 2 } }],
      edges: [
        { source: "qft", sourcePort: "nope", target: "qft", targetPort: "in" },
      ],
      attach: { input: { node: "qft", port: "in" } },
    };
    const { state, skipped } = insertFragment(
      start.state,
      qft,
      start.path,
      2000,
    );
    expect(
      state.edges.some(
        (e) => e.source === start.path && e.targetHandle === "in",
      ),
    ).toBe(true);
    expect(skipped).toEqual(["qft.nope → qft.in"]);
  });
});
