import { blochVectors, polar } from "@/lib/notebook/bloch";
import { describe, expect, it } from "vitest";

const s = Math.SQRT1_2;

describe("Bloch vectors", () => {
  it("puts the six single-qubit states on their axes", () => {
    const cases: [
      string,
      [number, number, number, number],
      [number, number, number],
    ][] = [
      ["|0>", [1, 0, 0, 0], [0, 0, 1]],
      ["|1>", [0, 0, 1, 0], [0, 0, -1]],
      ["|+>", [s, 0, s, 0], [1, 0, 0]],
      ["|->", [s, 0, -s, 0], [-1, 0, 0]],
      ["|+i>", [s, 0, 0, s], [0, 1, 0]],
      ["|-i>", [s, 0, 0, -s], [0, -1, 0]],
    ];
    for (const [name, [r0, i0, r1, i1], [x, y, z]] of cases) {
      const [b] = blochVectors(
        [
          { state: "0", re: r0, im: i0 },
          { state: "1", re: r1, im: i1 },
        ],
        1,
      );
      expect(
        [b.x, b.y, b.z].map((v) => Math.round(v * 1e9) / 1e9 + 0),
        name,
      ).toEqual([x, y, z]);
      expect(b.length).toBeCloseTo(1);
    }
  });

  it("reads qubit 0 from the rightmost bit", () => {
    // |01> : qubit 0 is 1, qubit 1 is 0.
    const [q0, q1] = blochVectors([{ state: "01", re: 1, im: 0 }], 2);
    expect(q0.z).toBeCloseTo(-1);
    expect(q1.z).toBeCloseTo(1);
  });

  it("shrinks to the centre for a Bell pair (each qubit is mixed)", () => {
    const bell = blochVectors(
      [
        { state: "00", re: s, im: 0 },
        { state: "11", re: s, im: 0 },
      ],
      2,
    );
    for (const b of bell) expect(b.length).toBeCloseTo(0);
  });

  it("gives magnitude and phase", () => {
    const p = polar({ state: "1", re: 0, im: -0.5 });
    expect(p.magnitude).toBeCloseTo(0.5);
    expect(p.phase).toBeCloseTo(-Math.PI / 2);
  });
});
