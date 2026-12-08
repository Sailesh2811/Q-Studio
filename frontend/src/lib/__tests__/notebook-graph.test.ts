import { TEMPLATES } from "@/data/templates";
import { templateFlow } from "@/data/workflows";
import { flatCells, notebookCells } from "@/lib/notebook/cells";
import { setNodeParams } from "@/lib/notebook/edit";
import { toQStudioGraph } from "@/lib/qstudio-graph";
import { toWorkflowDoc } from "@/lib/workflow-file";
import type { FlowNodeData } from "@/types";
import { describe, expect, it } from "vitest";

/** Key-sorted JSON, as the backend hashes the graph (qstudio_build canonical). */
const canonical = (v: unknown): string =>
  JSON.stringify(v, (_k, x) =>
    x && typeof x === "object" && !Array.isArray(x)
      ? Object.fromEntries(
          Object.entries(x).sort(([a], [b]) => a.localeCompare(b)),
        )
      : x,
  );

describe("one graph, two views", () => {
  it("writing every cell back unchanged leaves the graph (and so its IR) identical", () => {
    for (const { id } of TEMPLATES) {
      const flow = templateFlow(id);
      if (!flow) throw new Error(id);
      let state = flow;
      for (const cell of flatCells(notebookCells(flow))) {
        if (cell.kind !== "node") continue;
        const params = (cell.node.data as FlowNodeData).params ?? {};
        state = setNodeParams(state, cell.path, structuredClone(params));
      }
      expect(canonical(toQStudioGraph(state.nodes, state.edges, id)), id).toBe(
        canonical(toQStudioGraph(flow.nodes, flow.edges, id)),
      );
    }
  });

  it("Text cells are saved beside the graph, never in it", () => {
    const flow = templateFlow("grover-search");
    if (!flow) throw new Error();
    const text = [{ id: "t1", after: "search", markdown: "# Notes" }];
    const withText = toWorkflowDoc(flow, "G", "", new Date(0), undefined, text);
    const without = toWorkflowDoc(flow, "G", "", new Date(0));
    expect(withText.notebook?.text).toEqual(text);
    expect(withText.graph).toEqual(without.graph);
    expect(JSON.stringify(withText.graph)).not.toContain("Notes");
  });
});

describe("notebook styles", () => {
  it("use theme tokens only (no hard-coded colours)", () => {
    const files = import.meta.glob("../../components/notebook/*.tsx", {
      query: "?raw",
      import: "default",
      eager: true,
    }) as Record<string, string>;
    expect(Object.keys(files).length).toBeGreaterThan(5);
    for (const [file, text] of Object.entries(files))
      expect(text.match(/#[0-9a-fA-F]{3,8}\b|rgba?\(/g), file).toBeNull();
  });
});
