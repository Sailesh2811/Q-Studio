/**
 * The geometry checks of `qstudio_physics.scenario` (PLAN.md §15: "a
 * TypeScript port of the geometry checks"), run on every edit so the builder
 * answers at once; the API's `validate` (debounced) adds the unit and guard
 * checks. Each problem names its cells, a reason and a fix, with the same
 * wording as the server.
 */

import {
  BLOCK_TYPES,
  type BlockSpec,
  type BuilderState,
  FLUID,
  cellAt,
  edgeOf,
  INWARD,
} from "./model";

export type Problem = {
  level: "error" | "warning";
  path: string;
  message: string;
  fix?: string;
  cells: [number, number][];
  /** Where it came from: this port ("local") or the server's validation. */
  source: "local" | "server";
  guard?: string;
};

const SOLID = new Set(["solid", "heater", "cooler", "emitter"]);
const MAX_CELLS = 512;

function cellsOf(s: BuilderState): Map<string, [number, number][]> {
  const out = new Map<string, [number, number][]>();
  for (let r = 0; r < s.ny; r++) {
    const row = s.rows[r];
    const j = s.ny - 1 - r;
    for (let i = 0; i < s.nx; i++) {
      const ch = row[i];
      if (ch === FLUID) continue;
      let list = out.get(ch);
      if (!list) {
        list = [];
        out.set(ch, list);
      }
      list.push([i, j]);
    }
  }
  return out;
}

function name(b: BlockSpec): string {
  return b.type.replace("_", " ");
}

export function geometryProblems(s: BuilderState): Problem[] {
  const problems: Problem[] = [];
  const add = (
    path: string,
    message: string,
    fix: string,
    cells: [number, number][],
    level: "error" | "warning" = "error",
  ) =>
    problems.push({
      level,
      path,
      message,
      fix,
      cells: cells.slice(0, MAX_CELLS),
      source: "local",
    });
  const blocks = cellsOf(s);
  const allowed = new Set(BLOCK_TYPES[s.module]);

  for (const [key, cells] of blocks) {
    const b = s.legend[key];
    const path = `scenario.map.legend['${key}']`;
    if (!b) {
      add(
        path,
        `character '${key}' is not in the legend`,
        "erase these cells or place a block",
        cells,
      );
      continue;
    }
    if (!allowed.has(b.type)) {
      add(
        path,
        `block type '${b.type}' is not available in module '${s.module}'`,
        `use one of ${BLOCK_TYPES[s.module].join(", ")}`,
        cells,
      );
      continue;
    }
    if (!SOLID.has(b.type)) {
      const edges = new Set(cells.map(([i, j]) => edgeOf(s, i, j)));
      if (edges.size !== 1 || edges.has(null)) {
        add(
          path,
          `an ${name(b)} must lie on exactly one edge of the domain`,
          "place it along one edge (corner cells belong to two edges)",
          cells,
        );
        continue;
      }
      const edge = [...edges][0] as string;
      if (
        (s.periodic.x && (edge === "left" || edge === "right")) ||
        (s.periodic.y && (edge === "top" || edge === "bottom"))
      )
        add(
          path,
          `lies on the ${edge} edge, which is periodic`,
          "make that axis non-periodic or move the block",
          cells,
        );
      if (b.type === "inlet" && b.direction !== INWARD[edge])
        add(
          `${path}.direction`,
          `an inlet on the ${edge} edge flows inward, ${INWARD[edge]}`,
          `set direction ${INWARD[edge]} (R rotates it)`,
          cells,
        );
      if (b.type === "moving_wall") {
        const along =
          edge === "left" || edge === "right" ? ["+y", "-y"] : ["+x", "-x"];
        if (!along.includes(String(b.direction)))
          add(
            `${path}.direction`,
            `a moving wall on the ${edge} edge moves along it, not ${b.direction}`,
            `set direction ${along.join(" or ")}`,
            cells,
          );
      }
    }
  }

  // every cell of a non-periodic edge belongs to a block
  const open = (cells: [number, number][]) =>
    cells.filter(([i, j]) => cellAt(s, i, j) === FLUID);
  const edges: [string, [number, number][]][] = [];
  if (!s.periodic.x) {
    edges.push([
      "left",
      Array.from({ length: s.ny }, (_, j) => [0, j] as [number, number]),
    ]);
    edges.push([
      "right",
      Array.from({ length: s.ny }, (_, j) => [s.nx - 1, j] as [number, number]),
    ]);
  }
  if (!s.periodic.y) {
    edges.push([
      "bottom",
      Array.from({ length: s.nx }, (_, i) => [i, 0] as [number, number]),
    ]);
    edges.push([
      "top",
      Array.from({ length: s.nx }, (_, i) => [i, s.ny - 1] as [number, number]),
    ]);
  }
  for (const [edge, cells] of edges) {
    const gaps = open(cells);
    if (gaps.length)
      add(
        "scenario.blocks",
        `the ${edge} edge has cells in no block; a non-periodic edge needs a wall, inlet, outlet or moving wall`,
        `add a wall along the ${edge} edge (B boxes the domain), or make that axis periodic`,
        gaps,
      );
  }

  const ofType = (t: string) =>
    [...blocks].filter(([k]) => s.legend[k]?.type === t);
  const inlets = ofType("inlet");
  const outlets = ofType("outlet");
  if (inlets.length && !outlets.length)
    add(
      "scenario.blocks",
      "an inlet needs at least one outlet",
      "add an outlet block on another edge",
      inlets.flatMap(([, c]) => c),
    );
  if (inlets.length && outlets.length) {
    const targets = new Set(
      outlets.flatMap(([, c]) => c.map(([i, j]) => `${i},${j}`)),
    );
    for (const [key, cells] of inlets)
      if (!connected(s, cells, targets))
        add(
          `scenario.map.legend['${key}']`,
          "an inlet is not connected to any outlet through fluid cells",
          "open a path of fluid cells from the inlet to an outlet",
          cells,
        );
  }
  if (
    s.module === "thermal_flow" &&
    !ofType("heater").length &&
    !ofType("cooler").length
  )
    add(
      "scenario.blocks",
      "a thermal scenario needs heater and/or cooler blocks with temperatures",
      "add a heater and a cooler",
      [],
    );
  return problems;
}

/** Is a target reachable from `starts` through fluid cells (4-neighbour, periodic axes wrap)? */
function connected(
  s: BuilderState,
  starts: [number, number][],
  targets: Set<string>,
): boolean {
  const seen = new Uint8Array(s.nx * s.ny);
  const queue: [number, number][] = [];
  for (const [i, j] of starts) {
    seen[j * s.nx + i] = 1;
    queue.push([i, j]);
  }
  const solid = (i: number, j: number) => {
    const k = cellAt(s, i, j);
    return k !== FLUID && SOLID.has(String(s.legend[k]?.type));
  };
  while (queue.length) {
    const [i, j] = queue.shift() as [number, number];
    if (targets.has(`${i},${j}`)) return true;
    for (const [di, dj] of [
      [1, 0],
      [-1, 0],
      [0, 1],
      [0, -1],
    ]) {
      let a = i + di;
      let b = j + dj;
      if (s.periodic.x) a = (a + s.nx) % s.nx;
      if (s.periodic.y) b = (b + s.ny) % s.ny;
      if (a < 0 || b < 0 || a >= s.nx || b >= s.ny) continue;
      if (seen[b * s.nx + a] || solid(a, b)) continue;
      seen[b * s.nx + a] = 1;
      queue.push([a, b]);
    }
  }
  return false;
}
