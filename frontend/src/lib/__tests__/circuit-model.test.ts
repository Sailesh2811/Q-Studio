import {
  type Op,
  controlledName,
  decompose,
  depth,
  gateCounts,
  layout,
  makeOp,
  symbolsOf,
  toQasm,
} from "@/lib/circuit-model";
import { simulate } from "@/lib/statevector";
import { describe, expect, it } from "vitest";
import fixture from "../../../../tests/fixtures/graphs/custom_oracle_grover.json";

const oracleOps = (
  fixture.nodes.find((n) => n.id === "oracle")?.params as { ops: Op[] }
).ops;

describe("controlled gates", () => {
  it("names controlled forms like the fragment model", () => {
    expect(controlledName("x", 1)).toBe("cx");
    expect(controlledName("x", 2)).toBe("ccx");
    expect(controlledName("x", 4)).toBe("mcx");
    expect(controlledName("z", 3)).toBe("mcz");
    expect(controlledName("p", 2)).toBe("mcp");
    expect(controlledName("rx", 1)).toBe("crx");
    expect(controlledName("rx", 2)).toBeNull();
    expect(decompose({ op: "mcz", q: [0, 1, 2, 3] })).toEqual({
      base: "z",
      controls: 3,
    });
  });
});

describe("composer → acceptance-test-3 fixture", () => {
  it("building the 1011 oracle in the composer yields exactly the fixture ops", () => {
    const ops = [makeOp("x", 2, 4), makeOp("z", 3, 4, 3), makeOp("x", 2, 4)];
    expect(ops).toEqual(oracleOps);
  });

  it("the oracle flips only |1011⟩ (checked through H·oracle·H on |0000⟩ is not enough, so use phase kickback)", () => {
    // Prepare uniform superposition, apply oracle and diffusion once:
    // marked amplitude grows from 1/16 to ~0.47 probability.
    const h: Op[] = [0, 1, 2, 3].map((q) => ({ op: "h", q: [q] }));
    const oracle = oracleOps;
    const diffuser: Op[] = [
      ...h,
      ...[0, 1, 2, 3].map((q) => ({ op: "x", q: [q] })),
      { op: "mcz", q: [0, 1, 2, 3] },
      ...[0, 1, 2, 3].map((q) => ({ op: "x", q: [q] })),
      ...h,
    ];
    const { probabilities } = simulate([...h, ...oracle, ...diffuser], 4);
    expect(probabilities["1011"]).toBeCloseTo(0.47265625, 6);
  });
});

describe("layout and metrics", () => {
  const ops: Op[] = [
    { op: "h", q: [0] },
    { op: "cx", q: [0, 2] },
    { op: "x", q: [1] }, // blocked by the cx span → next column
    { op: "h", q: [3] }, // free wire → column 0
  ];
  it("places ops ASAP without crossing multi-qubit spans", () => {
    expect(layout(ops, 4).placed.map((p) => p.column)).toEqual([0, 1, 2, 0]);
    expect(depth(ops, 4)).toBe(2);
    expect(gateCounts(ops)).toEqual({ cx: 1, h: 2, x: 1 });
  });
});

describe("OpenQASM 3 emitter", () => {
  it("emits stdgates, ctrl(k) @, θ inputs and measurements", () => {
    const ops: Op[] = [
      { op: "h", q: [0] },
      { op: "rz", q: [1], p: [{ sym: "theta", i: 1, mul: 2, add: 0.25 }] },
      { op: "mcz", q: [0, 1, 2] },
      { op: "ccz", q: [0, 1, 2] },
      { op: "u", q: [2], p: [Math.PI / 2, 0, Math.PI] },
      { op: "measure", q: [2], c: "c", b: [2] },
    ];
    expect(symbolsOf(ops)).toEqual({ theta: 2 });
    expect(toQasm(ops, 3)).toBe(
      [
        "OPENQASM 3.0;",
        'include "stdgates.inc";',
        "input float[64] theta_0;",
        "input float[64] theta_1;",
        "qubit[3] q;",
        "bit[3] c;",
        "h q[0];",
        "rz(2.0*theta_1 + 0.25) q[1];",
        "ctrl(2) @ z q[0], q[1], q[2];",
        "ctrl(2) @ z q[0], q[1], q[2];",
        "U(pi/2, 0.0, pi) q[2];",
        "c[2] = measure q[2];",
        "",
      ].join("\n"),
    );
  });
});

describe("statevector preview", () => {
  it("Bell state", () => {
    const p = simulate(
      [
        { op: "h", q: [0] },
        { op: "cx", q: [0, 1] },
      ],
      2,
    ).probabilities;
    expect(p["00"]).toBeCloseTo(0.5);
    expect(p["11"]).toBeCloseTo(0.5);
    expect(Object.keys(p)).toHaveLength(2);
  });
  it("bit order: X on qubit 0 of 3 is 001", () => {
    expect(simulate([{ op: "x", q: [0] }], 3).probabilities).toEqual({
      "001": 1,
    });
  });
  it("symbols use preview bindings", () => {
    const op: Op = {
      op: "ry",
      q: [0],
      p: [{ sym: "theta", i: 0, mul: 1, add: 0 }],
    };
    expect(
      simulate([op], 1, { theta: [Math.PI] }).probabilities["1"],
    ).toBeCloseTo(1);
    expect(simulate([op], 1).probabilities["0"]).toBeCloseTo(1);
  });
  it("rotations, swap and Toffoli", () => {
    const p = simulate(
      [
        { op: "x", q: [0] },
        { op: "x", q: [1] },
        { op: "ccx", q: [0, 1, 2] },
        { op: "swap", q: [0, 2] },
        { op: "u", q: [1], p: [Math.PI, 0, Math.PI] },
      ],
      3,
    ).probabilities;
    expect(
      Object.entries(p).map(([k, v]) => [k, Number(v.toFixed(6))]),
    ).toEqual([["101", 1]]);
  });
});
