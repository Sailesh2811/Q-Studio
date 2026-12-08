import { qsId } from "@/data/qstudio-catalog";
import { TEMPLATES } from "@/data/templates";
import { templateFlow } from "@/data/workflows";
import { groupAsComposite } from "@/lib/composite";
import {
  type Cell,
  flatCells,
  notebookCells,
  topoOrder,
} from "@/lib/notebook/cells";
import { fromWorkflowDoc, toWorkflowDoc } from "@/lib/workflow-file";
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

const nodeCells = (cells: Cell[]) =>
  flatCells(cells).filter(
    (c): c is Exclude<Cell, { kind: "text" }> => c.kind !== "text",
  );

describe("cell order", () => {
  it("follows the edges, whatever the node-list order", () => {
    const nodes = [
      node("m", "measure"),
      node("f", "qft", { n: 3 }),
      node("prep", "state_prep", { n: 3 }),
    ];
    const edges = [edge("prep", "out", "f", "in"), edge("f", "out", "m", "in")];
    expect(topoOrder(nodes, edges)).toEqual(["prep", "f", "m"]);
  });

  it("keeps independent nodes in node-list (creation) order", () => {
    const nodes = ["c", "a", "b"].map((id) => node(id, "qft", { n: 2 }));
    expect(topoOrder(nodes, [])).toEqual(["c", "a", "b"]);
  });

  it("still gives every node of a cycle a cell", () => {
    const nodes = [node("a", "qft", { n: 2 }), node("b", "iqft", { n: 2 })];
    const edges = [edge("a", "out", "b", "in"), edge("b", "out", "a", "in")];
    expect(topoOrder(nodes, edges).sort()).toEqual(["a", "b"]);
  });

  it("is the same after save and reload, for every template", () => {
    for (const { id } of TEMPLATES) {
      const flow = templateFlow(id);
      if (!flow) throw new Error(id);
      const before = flatCells(notebookCells(flow)).map((c) => c.path);
      const doc = JSON.parse(JSON.stringify(toWorkflowDoc(flow, id)));
      const after = flatCells(notebookCells(fromWorkflowDoc(doc).state)).map(
        (c) => c.path,
      );
      expect(after, id).toEqual(before);
    }
  });
});

describe("cells", () => {
  it("gives every node exactly one cell, in every template", () => {
    for (const { id } of TEMPLATES) {
      const flow = templateFlow(id);
      if (!flow) throw new Error(id);
      const cells = notebookCells(flow);
      const top = cells.filter((c) => c.kind !== "text").map((c) => c.id);
      expect(top.sort(), id).toEqual(flow.nodes.map((n) => n.id).sort());
      const paths = nodeCells(cells).map((c) => c.path);
      expect(new Set(paths).size, id).toBe(paths.length);
    }
  });

  it("lists every edge on both of its cells, with its kind", () => {
    for (const { id } of TEMPLATES) {
      const flow = templateFlow(id);
      if (!flow) throw new Error(id);
      const cells = notebookCells(flow).filter(
        (c): c is Exclude<Cell, { kind: "text" }> => c.kind !== "text",
      );
      for (const e of flow.edges) {
        const src = cells.find((c) => c.id === e.source);
        const dst = cells.find((c) => c.id === e.target);
        const out = src?.outputs.find((c) => c.edgeId === e.id);
        const inn = dst?.inputs.find((c) => c.edgeId === e.id);
        expect(out, `${id} ${e.id}`).toBeDefined();
        expect(inn?.kind, `${id} ${e.id}`).toBe(out?.kind);
        expect(inn?.peerPath).toBe(e.source);
        expect(out?.peerPath).toBe(e.target);
      }
    }
  });

  it("shows the edge kinds the canvas draws", () => {
    const flow = templateFlow("qml-rule-search");
    if (!flow) throw new Error();
    const cells = notebookCells(flow);
    const kinds = Object.fromEntries(
      nodeCells(cells).flatMap((c) => c.outputs.map((o) => [o.edgeId, o.kind])),
    );
    expect(kinds["decide.oracle->search.oracle"]).toBe("invoke");
    expect(kinds["search.out->m.in"]).toBe("measure");
    expect(kinds["m.counts->decode.counts"]).toBe("dataflow");
  });

  it("makes a composite a section holding its inner cells", () => {
    const state = {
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
    };
    const res = groupAsComposite(state, ["f", "fi"], "c1", "Fourier pair");
    if (!res.ok) throw new Error(res.reason);
    const cells = notebookCells(res.state);
    expect(cells.map((c) => c.path)).toEqual(["prep", "c1", "m"]);
    const section = cells[1];
    if (section.kind !== "section") throw new Error("not a section");
    expect(section.label).toBe("Fourier pair");
    expect(section.children.map((c) => c.path)).toEqual(["c1/f", "c1/fi"]);
    const f = section.children[0];
    if (f.kind !== "node") throw new Error();
    // The section's input reaches f; f feeds fi inside it.
    expect(f.inputs[0]).toMatchObject({ boundary: true, peerPath: "c1" });
    expect(f.outputs[0]).toMatchObject({ peerPath: "c1/fi" });
  });

  it("places Text cells after their node, and keeps orphans at the top", () => {
    const flow = templateFlow("grover-search");
    if (!flow) throw new Error();
    const cells = notebookCells(flow, [
      { id: "t1", after: "search", markdown: "# Search" },
      { id: "t2", after: "gone", markdown: "kept" },
    ]);
    expect(cells.map((c) => c.path)).toEqual([
      "text:t2",
      "search",
      "text:t1",
      "readout",
    ]);
  });
});
