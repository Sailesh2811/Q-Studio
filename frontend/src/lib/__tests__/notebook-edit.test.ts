import { qsId } from "@/data/qstudio-catalog";
import { TEMPLATES } from "@/data/templates";
import { templateFlow } from "@/data/workflows";
import { groupAsComposite, nodeAtPath } from "@/lib/composite";
import { flatCells, notebookCells } from "@/lib/notebook/cells";
import {
  addNode,
  allBrokenEdges,
  deleteNode,
  edgesOf,
  moveNode,
  newlyBroken,
  setNodeParams,
} from "@/lib/notebook/edit";
import type { FlowNodeData } from "@/types";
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
const edge = (s: string, sp: string, t: string, tp: string): Edge => ({
  id: `${s}.${sp}->${t}.${tp}`,
  source: s,
  sourceHandle: sp,
  target: t,
  targetHandle: tp,
});

const chain = () => ({
  nodes: [
    node("prep", "state_prep", { n: 3 }),
    node("f", "qft", { n: 3 }),
    node("fi", "iqft", { n: 3 }),
    node("m", "measure"),
  ],
  edges: [
    edge("prep", "out", "f", "in"),
    edge("f", "out", "fi", "in"),
    edge("fi", "out", "m", "in"),
  ],
});

const params = (state: { nodes: Node[] }, id: string) =>
  (state.nodes.find((n) => n.id === id)?.data as FlowNodeData).params;

describe("notebook edits", () => {
  it("no template has a broken edge", () => {
    for (const { id } of TEMPLATES) {
      const flow = templateFlow(id);
      if (!flow) throw new Error(id);
      expect([...allBrokenEdges(flow).entries()], id).toEqual([]);
    }
  });

  it("sets a node's params and leaves everything else alone", () => {
    const before = chain();
    const after = setNodeParams(before, "f", { n: 3, label: "Fourier" });
    expect(params(after, "f")).toEqual({ n: 3, label: "Fourier" });
    expect(after.edges).toBe(before.edges);
    expect(params(after, "prep")).toBe(params(before, "prep"));
  });

  it("keeps edges a port-breaking edit invalidates, and names them", () => {
    const before = setNodeParams(
      {
        nodes: [
          node("blk", "circuit_block", {
            num_qubits: 1,
            ops: [{ op: "rx", q: [0], p: [{ sym: "theta", i: 0 }] }],
            symbols: { theta: 1 },
          }),
          node("p", "loop", { n: 1 }),
        ],
        edges: [],
      },
      "blk",
      {
        num_qubits: 1,
        ops: [{ op: "rx", q: [0], p: [{ sym: "theta", i: 0 }] }],
        symbols: { theta: 1 },
      },
    );
    const wired = { ...before, edges: [edge("p", "params", "blk", "theta")] };
    expect(allBrokenEdges(wired).size).toBe(0);
    // The edit drops the θ symbol: its input port goes.
    const after = setNodeParams(wired, "blk", {
      num_qubits: 1,
      ops: [{ op: "h", q: [0] }],
    });
    expect(after.edges).toHaveLength(1);
    const broken = newlyBroken(wired, after, "blk");
    expect(broken.map((b) => b.edge.id)).toEqual(["p.params->blk.theta"]);
    expect(allBrokenEdges(after).has("p.params->blk.theta")).toBe(true);
    const cells = flatCells(
      notebookCells(after, [], new Set(allBrokenEdges(after).keys())),
    );
    const blk = cells.find((c) => c.path === "blk");
    if (blk?.kind !== "node") throw new Error();
    expect(blk.inputs[0].invalid).toBe(true);
  });

  it("edits, adds and deletes inside a composite", () => {
    const grouped = groupAsComposite(chain(), ["f", "fi"], "c1", "Pair");
    if (!grouped.ok) throw new Error(grouped.reason);
    const root = grouped.state;
    const edited = setNodeParams(root, "c1/f", { n: 3, label: "inner" });
    expect(
      (nodeAtPath(edited, "c1/f")?.data as FlowNodeData).params?.label,
    ).toBe("inner");

    const added = addNode(edited, qsId("qft"), "c1/f", 1_000);
    if (!added) throw new Error("not added");
    expect(added.path).toMatch(/^c1\//);
    expect(nodeAtPath(added.state, added.path)).toBeDefined();

    expect(edgesOf(added.state, "c1/f").map((e) => e.id)).toEqual([
      "f.out->fi.in",
    ]);
    const gone = deleteNode(added.state, "c1/f");
    expect(nodeAtPath(gone, "c1/f")).toBeUndefined();
    expect(edgesOf(gone, "c1/fi")).toEqual([]);
  });

  it("puts a cell added below another right after it", () => {
    const added = addNode(chain(), qsId("qft"), "prep", 7);
    if (!added) throw new Error();
    expect(notebookCells(added.state).map((c) => c.path)).toEqual([
      "prep",
      added.path,
      "f",
      "fi",
      "m",
    ]);
  });

  it("moves a cell only where dependency order allows", () => {
    const two = {
      nodes: [node("a", "qft", { n: 2 }), node("b", "qft", { n: 2 })],
      edges: [],
    };
    const moved = moveNode(two, "b", -1);
    if ("blocked" in moved) throw new Error(moved.blocked);
    expect(notebookCells(moved).map((c) => c.path)).toEqual(["b", "a"]);
    expect(moveNode(chain(), "f", -1)).toEqual({
      blocked: expect.stringContaining("feeds it"),
    });
    expect(moveNode(chain(), "prep", -1)).toEqual({
      blocked: "Already the first cell.",
    });
  });

  it("adds an unconnected node to the right of the others", () => {
    const added = addNode(chain(), qsId("qft"), null, 42);
    if (!added) throw new Error();
    const n = added.state.nodes.find((x) => x.id === added.path) as Node;
    // No anchor: first in the node list, so its cell comes first.
    expect(added.state.nodes[0]).toBe(n);
    expect(n.position.x).toBeGreaterThan(0);
    expect(added.state.edges).toHaveLength(3);
  });
});
