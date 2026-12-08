import { qsId } from "@/data/qstudio-catalog";
import type { Connection } from "@/lib/notebook/cells";
import { applyControls, controlsFor, snapAngle } from "@/lib/notebook/interact";
import type { Node } from "@xyflow/react";
import { describe, expect, it } from "vitest";

const node = (type: string, params: Record<string, unknown> = {}): Node => ({
  id: "x",
  type: "crystal",
  position: { x: 0, y: 0 },
  data: { definition: qsId(type), params },
});

describe("interactive controls", () => {
  it("finds a node's tunable settings, but never its widths", () => {
    const cs = controlsFor(
      node("grover", { n: 3, marked: ["101"], num_solutions: 1 }),
      [],
    );
    const names = cs.map((c) => c.param);
    expect(names).toContain("iterations");
    expect(names).toContain("prepare");
    expect(names).toContain("num_solutions");
    expect(names).not.toContain("n");
    expect(names).not.toContain("marked");
    const it = cs.find((c) => c.param === "iterations");
    expect(it).toMatchObject({ kind: "range", auto: true, integer: true });
  });

  it("keeps sliders over huge ranges to a useful span", () => {
    const cs = controlsFor(node("qaoa", { max_iters: 150, p: 2 }), []);
    const iters = cs.find((c) => c.param === "max_iters");
    if (iters?.kind !== "range") throw new Error();
    expect(iters.max).toBe(300);
    expect(cs.find((c) => c.param === "gradient")?.kind).toBe("choice");
  });

  it("gives a circuit's free θ angles sliders, and none for wired ones", () => {
    const params = {
      num_qubits: 1,
      ops: [],
      symbols: { theta: 2 },
      bindings: { theta: [0.5, 0] },
    };
    const free = controlsFor(node("circuit_block", params), []);
    expect(free.map((c) => c.param)).toEqual(["theta[0]", "theta[1]"]);
    expect(free[0].kind === "angle" && free[0].value).toBeCloseTo(
      snapAngle(0.5),
    );
    const wired = [{ port: "θ", portId: "theta" } as Connection];
    expect(controlsFor(node("circuit_block", params), wired)).toEqual([]);
  });

  it("applies values without touching anything else", () => {
    const params = { num_qubits: 1, ops: [], symbols: { theta: 2 } };
    const cs = controlsFor(node("circuit_block", params), []);
    const next = applyControls(params, cs, { "theta[1]": 1.5 });
    expect(next.bindings).toEqual({ theta: [0, 1.5] });
    expect(params).not.toHaveProperty("bindings");
    const g = controlsFor(node("grover", { n: 3 }), []);
    expect(applyControls({ n: 3 }, g, { iterations: 2 })).toEqual({
      n: 3,
      iterations: 2,
    });
  });
});
