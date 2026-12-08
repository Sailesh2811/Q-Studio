import { geometryProblems } from "@/lib/scenario/geometry";
import {
  type BuilderState,
  type ScenarioRecord,
  addBlock,
  blockAt,
  boxWalls,
  canonical,
  cellAt,
  commit,
  emptyState,
  fromRecord,
  history,
  mirrored,
  newBlock,
  paint,
  rectCells,
  redo,
  resize,
  setModule,
  toRecord,
  undo,
} from "@/lib/scenario/model";
import {
  TILES,
  coverage,
  rotate,
  tileFor,
  tilePath,
} from "@/lib/scenario/tiles";
import { describe, expect, it, vi } from "vitest";
import fixture from "./fixtures/scenario-roundtrip.json";

/** A channel: walls top and bottom, an inlet on the left, an outlet on the right. */
function channel(): BuilderState {
  let s = emptyState("flow", 12, 8);
  const wall = addBlock(s, { type: "solid" });
  s = paint(
    wall.state,
    [...rectCells([0, 0], [11, 0]), ...rectCells([0, 7], [11, 7])],
    wall.key,
  );
  const inlet = addBlock(s, newBlock("inlet", "flow", { s, i: 0, j: 3 }));
  s = paint(inlet.state, rectCells([0, 1], [0, 6]), inlet.key);
  const outlet = addBlock(s, newBlock("outlet", "flow"));
  return paint(outlet.state, rectCells([11, 1], [11, 6]), outlet.key);
}

describe("the builder model", () => {
  it("paints cells into legend keys, top row first, and drops empty blocks", () => {
    const s = channel();
    expect(s.rows[0]).toBe("############");
    expect(s.rows[3]).toBe("I..........O");
    expect(cellAt(s, 0, 4)).toBe("I");
    expect(blockAt(s, 0, 4)).toMatchObject({
      type: "inlet",
      direction: "+x",
      key: "I",
    });
    expect(blockAt(s, 5, 4)).toBeNull();
    const erased = paint(s, rectCells([11, 1], [11, 6]), ".");
    expect(erased.legend.O).toBeUndefined();
    expect(paint(s, [[99, 99]], "#")).toBe(s); // off the grid: no change, the same state
  });

  it("gives an inlet the inward direction of the edge it starts on", () => {
    const s = emptyState("flow", 10, 10);
    expect(newBlock("inlet", "flow", { s, i: 9, j: 4 }).direction).toBe("-x");
    expect(newBlock("inlet", "flow", { s, i: 4, j: 9 }).direction).toBe("-y");
    expect(newBlock("moving_wall", "flow", { s, i: 4, j: 9 }).direction).toBe(
      "+x",
    );
    expect(newBlock("inlet", "species").concentration).toEqual({
      value: 1,
      unit: "mol/m**3",
    });
    expect(newBlock("heater", "thermal_flow")).toEqual({
      type: "heater",
      theta: 1,
    });
  });

  it("walls the open edges, resizes and changes module", () => {
    const s = boxWalls(emptyState("thermal_flow", 8, 8));
    expect(
      s.rows.every((r, n) =>
        n === 0 || n === 7 ? r === "########" : r[0] === "#" && r[7] === "#",
      ),
    ).toBe(true);
    const big = resize(s, 10, 9);
    expect(big.rows.length).toBe(9);
    expect(big.rows[8]).toBe("########..");
    const heater = addBlock(s, newBlock("heater", "thermal_flow"));
    const withHeater = paint(heater.state, [[0, 3]], heater.key);
    const flow = setModule(withHeater, "flow");
    expect(Object.values(flow.legend).map((b) => b.type)).toEqual(["solid"]);
    expect(flow.parameters).toEqual({ Re: 20, max_steps: 20000, frames: 60 });
  });

  it("mirrors strokes and fills rectangles", () => {
    expect(rectCells([2, 1], [0, 0])).toHaveLength(6);
    const m = mirrored({ nx: 10, ny: 6 }, [[1, 1]], true, true);
    expect(m.map((c) => c.join(",")).sort()).toEqual([
      "1,1",
      "1,4",
      "8,1",
      "8,4",
    ]);
  });

  it("undo and redo walk the history", () => {
    let h = history(emptyState("flow", 8, 8));
    const walled = boxWalls(h.present);
    h = commit(h, walled);
    expect(commit(h, h.present)).toBe(h); // a no-op is no step
    h = undo(h);
    expect(h.present.rows.every((r) => r === "........")).toBe(true);
    h = redo(h);
    expect(h.present).toBe(walled);
    expect(redo(h)).toBe(h);
  });
});

describe("records: the block map both sides agree on", () => {
  it("writes a map and reads it back unchanged", () => {
    const rec = toRecord(channel());
    expect(rec.map?.rows[3]).toBe("I..........O");
    expect(Object.keys(rec.map?.legend ?? {}).sort()).toEqual(["#", "I", "O"]);
    expect(canonical(toRecord(fromRecord(rec)))).toBe(canonical(rec));
  });

  it("reads plain blocks into the same map the Python side writes (scenario_map.to_map)", () => {
    for (const pair of fixture.pairs) {
      const ts = toRecord(fromRecord(pair.blocks as unknown as ScenarioRecord));
      expect(canonical(ts), pair.name).toBe(canonical(pair.map));
    }
  });

  it("round-trips every template through .qgraph.yaml and back into the builder", () => {
    for (const [id, rec] of Object.entries(fixture.templates)) {
      const fromYaml = (fixture.qgraph as Record<string, unknown>)[id];
      // builder -> record (as the node holds it) == what qgraph.loads(dumps(...)) gives back
      const builder = fromRecord(rec as unknown as ScenarioRecord);
      expect(canonical(toRecord(builder)), id).toBe(canonical(fromYaml));
      expect(
        canonical(toRecord(fromRecord(fromYaml as ScenarioRecord))),
        id,
      ).toBe(canonical(rec));
    }
  });

  it("refuses a map whose rows do not match the grid", () => {
    const rec = toRecord(channel());
    expect(() => fromRecord({ ...rec, grid: { ...rec.grid, ny: 9 } })).toThrow(
      /rows/,
    );
  });
});

describe("geometry checks (the TypeScript port)", () => {
  it("a complete channel has no problem", () => {
    expect(geometryProblems(channel())).toEqual([]);
  });

  it("names the open edge cells, the missing outlet and the blocked inlet", () => {
    const open = paint(channel(), [[0, 0]], ".");
    const p = geometryProblems(open);
    expect(p[0].message).toMatch(/left edge has cells in no block/);
    expect(p.some((x) => x.cells.some(([i, j]) => i === 0 && j === 0))).toBe(
      true,
    );
    const noOutlet = paint(channel(), rectCells([11, 1], [11, 6]), "#");
    expect(geometryProblems(noOutlet).map((x) => x.message)).toContain(
      "an inlet needs at least one outlet",
    );
    const blocked = paint(channel(), rectCells([5, 1], [5, 6]), "#");
    const msg = geometryProblems(blocked).find((x) =>
      /not connected/.test(x.message),
    );
    expect(msg?.cells).toHaveLength(6);
  });

  it("checks directions, corners and module", () => {
    let s = channel();
    s = {
      ...s,
      legend: { ...s.legend, I: { ...s.legend.I, direction: "-x" } },
    };
    expect(geometryProblems(s)[0].message).toMatch(/flows inward, \+x/);
    const corner = paint(channel(), [[0, 0]], "I");
    expect(
      geometryProblems(corner).some((x) => /exactly one edge/.test(x.message)),
    ).toBe(true);
    const thermal = { ...channel(), module: "thermal_flow" as const };
    expect(
      geometryProblems(thermal).some((x) =>
        /not available in module 'thermal_flow'/.test(x.message),
      ),
    ).toBe(true);
  });
});

describe("tiles", () => {
  it("every block type has its own texture, so blocks read without colour", () => {
    const keys = Object.keys(TILES) as (keyof typeof TILES)[];
    const texts = keys.map((k) => TILES[k].join("\n"));
    expect(new Set(texts).size).toBe(keys.length);
    for (const k of keys) {
      expect(TILES[k]).toHaveLength(8);
      expect(TILES[k].every((r) => r.length === 8)).toBe(true);
    }
    expect(coverage(TILES.fluid)).toBeLessThan(0.05);
    expect(coverage(TILES.solid)).toBeGreaterThan(0.5);
  });

  it("arrows turn with the direction and the path draws every ink pixel", () => {
    const t = TILES.inlet;
    expect(rotate(t, "-x")).not.toEqual(t);
    expect(rotate(rotate(rotate(rotate(t, "+y"), "+y"), "+y"), "+y")).toEqual(
      t,
    );
    expect(tileFor("moving_wall", "+x")).not.toEqual(TILES.moving_wall);
    expect((tilePath(TILES.solid).match(/M/g) ?? []).length).toBe(
      Math.round(coverage(TILES.solid) * 64),
    );
  });
});

describe("the builder window", () => {
  it("knows the module of each solver node and opens with the node's scenario", async () => {
    const { moduleOfNode, openScenarioBuilder, closeScenarioBuilder } =
      await import("@/lib/scenario/window");
    expect(moduleOfNode("lbm_flow")).toBe("flow");
    expect(moduleOfNode("lbm_thermal_flow")).toBe("thermal_flow");
    expect(moduleOfNode("lbm_species")).toBe("species");
    expect(moduleOfNode("grover")).toBeNull();
    const onApply = vi.fn();
    openScenarioBuilder({ title: "t", module: "flow", value: null, onApply });
    closeScenarioBuilder();
    expect(onApply).not.toHaveBeenCalled();
  });
});
