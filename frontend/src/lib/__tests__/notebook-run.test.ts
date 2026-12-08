import { qsId } from "@/data/qstudio-catalog";
import { templateFlow } from "@/data/workflows";
import type { RunEvent, RunRecord } from "@/lib/api/client";
import { groupAsComposite } from "@/lib/composite";
import { setNodeParams } from "@/lib/notebook/edit";
import {
  contentKeys,
  dependencies,
  executedPaths,
  outputsByNode,
} from "@/lib/notebook/run-state";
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

describe("stale marking", () => {
  it("an upstream edit changes the keys of everything downstream, nothing upstream", () => {
    const before = contentKeys(chain());
    const after = contentKeys(
      setNodeParams(chain(), "f", { n: 3, label: "x" }),
    );
    expect(after.get("prep")).toBe(before.get("prep"));
    for (const p of ["f", "fi", "m"])
      expect(after.get(p)).not.toBe(before.get(p));
  });

  it("is stable when nothing changes, across composites", () => {
    const grouped = groupAsComposite(chain(), ["f", "fi"], "c1", "Pair");
    if (!grouped.ok) throw new Error(grouped.reason);
    expect([...contentKeys(grouped.state)]).toEqual([
      ...contentKeys(grouped.state),
    ]);
    const edited = setNodeParams(grouped.state, "c1/f", { n: 3, label: "x" });
    const a = contentKeys(grouped.state);
    const b = contentKeys(edited);
    expect(b.get("prep")).toBe(a.get("prep"));
    // The inner edit changes the composite, its later inner node, and what follows it.
    for (const p of ["c1", "c1/f", "c1/fi", "m"])
      expect(b.get(p), p).not.toBe(a.get(p));
  });

  it("an inner node depends on what feeds its composite", () => {
    const grouped = groupAsComposite(chain(), ["f", "fi"], "c1", "Pair");
    if (!grouped.ok) throw new Error(grouped.reason);
    const deps = dependencies(grouped.state);
    expect([...(deps.get("c1/f") ?? [])]).toEqual(["prep"]);
    expect([...(deps.get("c1/fi") ?? [])]).toEqual(["c1/f"]);
  });
});

describe("what ran", () => {
  it("counts an oracle that ran inside another node's stage", () => {
    const flow = templateFlow("qml-qaoa-grover");
    if (!flow) throw new Error();
    const events: RunEvent[] = [
      { type: "stage_start", stage: "s0", nodes: ["agent"] },
      { type: "stage_start", stage: "s1", nodes: ["search", "m"] },
    ];
    expect([...executedPaths(events, dependencies(flow))].sort()).toEqual([
      "agent",
      "m",
      "mark",
      "search",
    ]);
  });

  it("maps stage outputs to their nodes, composite paths included", () => {
    const record = {
      result: {
        stages: [
          { id: "s0", outputs: { "agent.best": ["0101"] }, cached: true },
          { id: "s1", outputs: { "c1/m.counts": { "01": 3 } } },
        ],
      },
    } as unknown as RunRecord;
    const out = outputsByNode(record);
    expect(out.get("agent")).toEqual([
      { port: "best", value: ["0101"], stage: "s0", cached: true },
    ]);
    expect(out.get("c1/m")?.[0].port).toBe("counts");
  });
});

describe("what a cell shows", () => {
  it("shows the stage's measurement under a node with no outputs of its own", async () => {
    const { cellOutputs, outputsByNode, stageOf } = await import(
      "@/lib/notebook/run-state"
    );
    const flow = templateFlow("grover-search");
    if (!flow) throw new Error();
    const events: RunEvent[] = [
      { type: "stage_start", stage: "s0", nodes: ["search", "readout"] },
    ];
    const record = {
      result: {
        stages: [{ id: "s0", outputs: { "readout.counts": { "101": 9 } } }],
      },
    } as unknown as RunRecord;
    const stage = stageOf(events, "search", dependencies(flow));
    expect(stage).toBe("s0");
    const shown = cellOutputs(outputsByNode(record), stage, "search");
    expect(shown.from).toBe("readout");
    expect(shown.outputs[0].port).toBe("counts");
    expect(
      cellOutputs(outputsByNode(record), stage, "readout").from,
    ).toBeUndefined();
  });
});
