import {
  sweepPoints,
  sweepableParams,
} from "@/components/workflow/sweep-panel";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { describe, expect, it } from "vitest";

describe("sweep panel", () => {
  it("offers every element of every circuit symbol", () => {
    const graph: QStudioGraph = {
      schema: "qstudio-graph/v0.3",
      nodes: [
        {
          id: "rot",
          type: "circuit_block",
          params: { symbols: { theta: 2, phi: 1 } },
        },
        { id: "m", type: "measure", params: {} },
      ],
      edges: [],
    };
    expect(sweepableParams(graph)).toEqual([
      "rot.theta[0]",
      "rot.theta[1]",
      "rot.phi[0]",
    ]);
  });

  it("counts every combination, or the sample", () => {
    const params = {
      a: { range: { start: 0, stop: 1, num: 5 } },
      b: { grid: [1, 2, 3] },
    };
    expect(sweepPoints({ params })).toBe(15);
    expect(sweepPoints({ params, sample: { n: 4 } })).toBe(4);
    expect(sweepPoints({ params, sample: { n: 400 } })).toBe(15);
  });
});
