/**
 * The scenario builder's model (Phase 2.0 M6, PLAN.md §15): a grid of block
 * keys and a legend, exactly the scenario record's **block map**
 * (`qstudio_physics.scenario_map`): rows of characters, top row first, one
 * legend entry per block, "." for fluid. `toRecord` writes the record an
 * `lbm_*` node takes as its `scenario` parameter; `fromRecord` reads one
 * back (a map, or plain blocks with `rect`/`cells`, as the SDK or a person
 * may write them). Pure functions, so undo/redo is a stack of states.
 *
 * 3D (Phase 2.1): `nz > 1`. Each legend block is its footprint extruded over
 * its layers `z: [k0, k1]` (default: all). Blocks stacked in z over mapped
 * cells (the front and back walls) are kept beside the map as `extra` blocks
 * (`rect` + `z`), as `scenario_map.to_map` does, so a record round-trips and a
 * change stays a one-line diff. "Front and back walls" adds or removes the two
 * face blocks; without them the z axis is periodic.
 */

export const FLUID = ".";

export type Module = "flow" | "thermal_flow" | "species";
export const MODULES: Module[] = ["flow", "thermal_flow", "species"];

export type BlockType =
  | "solid"
  | "inlet"
  | "outlet"
  | "moving_wall"
  | "heater"
  | "cooler"
  | "emitter";

export const BLOCK_TYPES: Record<Module, BlockType[]> = {
  flow: ["solid", "inlet", "outlet", "moving_wall"],
  thermal_flow: ["solid", "heater", "cooler"],
  species: ["solid", "inlet", "outlet", "moving_wall", "emitter"],
};

/** 3D (nz > 1): closed or periodic boxes; the species module is 2D only (`scenario.BLOCK_TYPES_3D`). */
export const BLOCK_TYPES_3D: Record<Module, BlockType[]> = {
  flow: ["solid", "moving_wall"],
  thermal_flow: ["solid", "heater", "cooler"],
  species: [],
};

export function blockTypes(
  s: Pick<BuilderState, "module" | "nz">,
): BlockType[] {
  return s.nz > 1 ? BLOCK_TYPES_3D[s.module] : BLOCK_TYPES[s.module];
}

/** Node type that runs each module. */
export const NODE_OF: Record<Module, string> = {
  flow: "lbm_flow",
  thermal_flow: "lbm_thermal_flow",
  species: "lbm_species",
};

export const BLOCK_LABEL: Record<BlockType, string> = {
  solid: "Wall",
  inlet: "Inlet",
  outlet: "Outlet",
  moving_wall: "Moving wall",
  heater: "Heater",
  cooler: "Cooler",
  emitter: "Emitter",
};

export type Quantity = { value: number; unit: string };
export type Direction = "+x" | "-x" | "+y" | "-y" | "+z" | "-z";
export type BlockSpec = { type: BlockType } & Record<string, unknown>;
/** A 3D block kept beside the map: a rectangle footprint over layers z. */
export type ExtraBlock = BlockSpec & { rect: number[]; z?: number[] };

export type ScenarioRecord = {
  module: Module;
  grid: { nx: number; ny: number; nz?: number; length: Quantity };
  periodic?: { x?: boolean; y?: boolean; z?: boolean };
  map?: { legend: Record<string, BlockSpec>; rows: string[] };
  blocks?: (BlockSpec & { rect?: number[]; cells?: number[][] })[];
  parameters?: Record<string, unknown>;
};

export type BuilderState = {
  module: Module;
  nx: number;
  ny: number;
  /** Layers: 1 is 2D. */
  nz: number;
  length: Quantity;
  periodic: { x: boolean; y: boolean; z?: boolean };
  /** 3D blocks stacked in z over mapped cells (front and back walls), kept as plain blocks. */
  extra: ExtraBlock[];
  /** One string per row, **top row first** (j = ny - 1), as in the record. */
  rows: string[];
  legend: Record<string, BlockSpec>;
  parameters: Record<string, unknown>;
};

/** Preferred legend characters per type, then a shared fallback (as scenario_map.py). */
const PREFERRED: Record<BlockType, string> = {
  solid: "#",
  inlet: "IJKL",
  outlet: "OPQ",
  moving_wall: "MN",
  heater: "HGF",
  cooler: "CDB",
  emitter: "EXY",
};
const FALLBACK = "123456789abcdefghijklmnopqrstuvwxyzAZRSTUVW@%&*+=?!$";

export function emptyState(
  module: Module = "flow",
  nx = 64,
  ny = 34,
  length: Quantity = { value: 0.1, unit: "m" },
): BuilderState {
  return {
    module,
    nx,
    ny,
    nz: 1,
    extra: [],
    length,
    periodic: { x: false, y: false },
    rows: Array.from({ length: ny }, () => FLUID.repeat(nx)),
    legend: {},
    parameters: defaultParameters(module),
  };
}

export function defaultParameters(module: Module): Record<string, unknown> {
  if (module === "thermal_flow")
    return { Ra: 10000, Pr: 0.71, max_steps: 30000, frames: 60 };
  if (module === "species")
    return { Re: 10, Sc: 1, Da: 0.5, max_steps: 30000, frames: 60 };
  return { Re: 20, max_steps: 20000, frames: 60 };
}

/** The cell (i, j) of the grid; j counts from the bottom, as in the solver. */
export function cellAt(s: BuilderState, i: number, j: number): string {
  return s.rows[s.ny - 1 - j]?.[i] ?? FLUID;
}

export function blockAt(
  s: BuilderState,
  i: number,
  j: number,
): (BlockSpec & { key: string }) | null {
  const k = cellAt(s, i, j);
  return k === FLUID || !s.legend[k] ? null : { ...s.legend[k], key: k };
}

export function inGrid(s: BuilderState, i: number, j: number): boolean {
  return i >= 0 && j >= 0 && i < s.nx && j < s.ny;
}

/** Which domain edge a cell lies on (one edge only; corners are ambiguous). */
export function edgeOf(
  s: Pick<BuilderState, "nx" | "ny">,
  i: number,
  j: number,
): "left" | "right" | "bottom" | "top" | null {
  const sides = [
    i === 0 && "left",
    i === s.nx - 1 && "right",
    j === 0 && "bottom",
    j === s.ny - 1 && "top",
  ].filter(Boolean) as ("left" | "right" | "bottom" | "top")[];
  return sides.length === 1 ? sides[0] : null;
}

/** The inward normal of an edge (an inlet's direction). */
export const INWARD: Record<string, Direction> = {
  left: "+x",
  right: "-x",
  bottom: "+y",
  top: "-y",
};

/** A new block of `type` with settings that make sense where it is placed. */
export function newBlock(
  type: BlockType,
  module: Module,
  at?: { s: BuilderState; i: number; j: number },
): BlockSpec {
  const edge = at ? edgeOf(at.s, at.i, at.j) : null;
  switch (type) {
    case "inlet":
      return {
        type,
        velocity: { value: 0.01, unit: "m/s" },
        direction: INWARD[edge ?? "left"],
        profile: "parabolic",
        ...(module === "species"
          ? { concentration: { value: 1, unit: "mol/m**3" } }
          : {}),
      };
    case "moving_wall":
      return {
        type,
        velocity: { value: 0.01, unit: "m/s" },
        direction: edge === "left" || edge === "right" ? "+y" : "+x",
      };
    case "heater":
      return { type, theta: 1 };
    case "cooler":
      return { type, theta: 0 };
    case "emitter":
      return { type, concentration: { value: 1, unit: "mol/m**3" } };
    default:
      return { type };
  }
}

function usedKeys(s: BuilderState): Set<string> {
  const used = new Set<string>();
  for (const r of s.rows) for (const ch of r) if (ch !== FLUID) used.add(ch);
  return used;
}

/** Drop legend entries no cell uses (the record has none: the parser refuses them). */
export function prune(s: BuilderState): BuilderState {
  const used = usedKeys(s);
  const legend = Object.fromEntries(
    Object.entries(s.legend).filter(([k]) => used.has(k)),
  );
  return Object.keys(legend).length === Object.keys(s.legend).length
    ? s
    : { ...s, legend };
}

/** A free legend key for a new block of `type` (solid blocks share one key). */
export function freeKey(s: BuilderState, type: BlockType): string {
  if (type === "solid") {
    const k = Object.entries(s.legend).find(
      ([, b]) => b.type === "solid" && Object.keys(b).length === 1,
    )?.[0];
    if (k) return k;
  }
  const taken = new Set([...Object.keys(s.legend), ...usedKeys(s)]);
  for (const ch of PREFERRED[type] + FALLBACK) if (!taken.has(ch)) return ch;
  throw new Error("too many distinct blocks");
}

/** Add a legend entry (the block that strokes paint into). */
export function addBlock(
  s: BuilderState,
  spec: BlockSpec,
): { state: BuilderState; key: string } {
  const key = freeKey(s, spec.type);
  if (s.legend[key]) return { state: s, key };
  return { state: { ...s, legend: { ...s.legend, [key]: spec } }, key };
}

/**
 * Paint cells with `key` (a legend key, or "." to erase). Cells outside the
 * grid are skipped; legend entries left without cells are dropped.
 */
export function paint(
  s: BuilderState,
  cells: [number, number][],
  key: string,
): BuilderState {
  const rows = s.rows.map((r) => r.split(""));
  let changed = false;
  for (const [i, j] of cells) {
    if (!inGrid(s, i, j)) continue;
    const r = rows[s.ny - 1 - j];
    if (r[i] !== key) {
      r[i] = key;
      changed = true;
    }
  }
  if (!changed) return s;
  return prune({ ...s, rows: rows.map((r) => r.join("")) });
}

export function updateBlock(
  s: BuilderState,
  key: string,
  spec: BlockSpec,
): BuilderState {
  if (!s.legend[key]) return s;
  return { ...s, legend: { ...s.legend, [key]: spec } };
}

/** Cells of the rectangle with corners a and b (inclusive). */
export function rectCells(
  a: [number, number],
  b: [number, number],
): [number, number][] {
  const out: [number, number][] = [];
  for (let j = Math.min(a[1], b[1]); j <= Math.max(a[1], b[1]); j++)
    for (let i = Math.min(a[0], b[0]); i <= Math.max(a[0], b[0]); i++)
      out.push([i, j]);
  return out;
}

/** The mirrored copies of a cell (symmetry painting). */
export function mirrored(
  s: Pick<BuilderState, "nx" | "ny">,
  cells: [number, number][],
  mx: boolean,
  my: boolean,
): [number, number][] {
  const out = new Map<string, [number, number]>();
  for (const [i, j] of cells) {
    const all: [number, number][] = [[i, j]];
    if (mx) all.push([s.nx - 1 - i, j]);
    if (my) all.push([i, s.ny - 1 - j]);
    if (mx && my) all.push([s.nx - 1 - i, s.ny - 1 - j]);
    for (const c of all) out.set(`${c[0]},${c[1]}`, c);
  }
  return [...out.values()];
}

/** Walls along every non-periodic edge (fills only fluid cells). */
export function boxWalls(s: BuilderState): BuilderState {
  const { state, key } = addBlock(s, { type: "solid" });
  const cells: [number, number][] = [];
  for (let i = 0; i < s.nx; i++) {
    if (!s.periodic.y) cells.push([i, 0], [i, s.ny - 1]);
  }
  for (let j = 0; j < s.ny; j++) {
    if (!s.periodic.x) cells.push([0, j], [s.nx - 1, j]);
  }
  const free = cells.filter(([i, j]) => cellAt(state, i, j) === FLUID);
  return paint(state, free, key);
}

/** A new grid size: cells keep their (i, j); cells outside are dropped, new ones are fluid. */
export function resize(s: BuilderState, nx: number, ny: number): BuilderState {
  const rows: string[] = [];
  for (let r = 0; r < ny; r++) {
    const j = ny - 1 - r;
    let row = "";
    for (let i = 0; i < nx; i++)
      row += j < s.ny && i < s.nx ? cellAt(s, i, j) : FLUID;
    rows.push(row);
  }
  if (s.nz > 1 && hasFaceWalls(s)) {
    const kept = s.extra.filter((b) => !isFace(b, s.nx, s.ny, s.nz));
    return prune({
      ...s,
      nx,
      ny,
      rows,
      extra: [...kept, ...faceWalls(nx, ny, s.nz)],
    });
  }
  return prune({ ...s, nx, ny, rows });
}

/** The two face walls of a closed 3D box (layers 0 and nz - 1, the whole face). */
export function faceWalls(nx: number, ny: number, nz: number): ExtraBlock[] {
  return [
    { type: "solid", rect: [0, 0, nx - 1, ny - 1], z: [0, 0] },
    { type: "solid", rect: [0, 0, nx - 1, ny - 1], z: [nz - 1, nz - 1] },
  ];
}

const isFace = (b: ExtraBlock, nx: number, ny: number, nz: number) =>
  b.type === "solid" &&
  Object.keys(b).length === 3 &&
  b.rect.join() === [0, 0, nx - 1, ny - 1].join() &&
  !!b.z &&
  b.z[0] === b.z[1] &&
  (b.z[0] === 0 || b.z[0] === nz - 1);

/** Are the front and back of a 3D box walled (the two face blocks present)? */
export function hasFaceWalls(s: BuilderState): boolean {
  return (
    s.nz > 1 && s.extra.filter((b) => isFace(b, s.nx, s.ny, s.nz)).length === 2
  );
}

/**
 * The depth: 1 is 2D. Going 3D walls the front and back and puts every mapped
 * block on the inner layers; going back to 2D drops the layers and the extra blocks.
 */
export function setDepth(s: BuilderState, nz: number): BuilderState {
  if (nz === s.nz) return s;
  const strip = (b: BlockSpec) => {
    const { z: _z, ...rest } = b;
    return rest as BlockSpec;
  };
  if (nz <= 1) {
    const legend = Object.fromEntries(
      Object.entries(s.legend).map(([k, b]) => [k, strip(b)]),
    );
    const periodic = { x: s.periodic.x, y: s.periodic.y };
    return { ...s, nz: 1, extra: [], legend, periodic };
  }
  const allowed = new Set(BLOCK_TYPES_3D[s.module]);
  const closed = s.nz === 1 || hasFaceWalls(s);
  const inner = closed ? [1, nz - 2] : [0, nz - 1];
  const legend = Object.fromEntries(
    Object.entries(s.legend).map(([k, b]) => [
      k,
      { ...strip(b), z: [...inner] } as BlockSpec,
    ]),
  );
  const drop = new Set(
    Object.entries(legend)
      .filter(([, b]) => !allowed.has(b.type))
      .map(([k]) => k),
  );
  const rows = s.rows.map((r) =>
    r
      .split("")
      .map((ch) => (drop.has(ch) ? FLUID : ch))
      .join(""),
  );
  const kept = s.extra.filter((b) => !isFace(b, s.nx, s.ny, s.nz));
  return prune({
    ...s,
    nz,
    rows,
    legend,
    extra: closed ? [...kept, ...faceWalls(s.nx, s.ny, nz)] : kept,
    periodic: { ...s.periodic, z: !closed },
  });
}

/** 3D: wall the front and back (z faces), or make z periodic. */
export function setFaceWalls(s: BuilderState, on: boolean): BuilderState {
  if (s.nz <= 1 || on === hasFaceWalls(s)) return s;
  const kept = s.extra.filter((b) => !isFace(b, s.nx, s.ny, s.nz));
  const layers = on ? [1, s.nz - 2] : [0, s.nz - 1];
  const legend = Object.fromEntries(
    Object.entries(s.legend).map(([k, b]) => [k, { ...b, z: [...layers] }]),
  );
  return {
    ...s,
    legend,
    extra: on ? [...kept, ...faceWalls(s.nx, s.ny, s.nz)] : kept,
    periodic: { ...s.periodic, z: !on },
  };
}

/** Change the module: blocks the module has no use for are erased, parameters reset. */
export function setModule(s0: BuilderState, module: Module): BuilderState {
  // the species module is 2D only
  const s = module === "species" && s0.nz > 1 ? setDepth(s0, 1) : s0;
  const allowed = new Set(
    s.nz > 1 ? BLOCK_TYPES_3D[module] : BLOCK_TYPES[module],
  );
  const drop = new Set(
    Object.entries(s.legend)
      .filter(([, b]) => !allowed.has(b.type))
      .map(([k]) => k),
  );
  const rows = s.rows.map((r) =>
    r
      .split("")
      .map((ch) => (drop.has(ch) ? FLUID : ch))
      .join(""),
  );
  return prune({
    ...s,
    module,
    rows,
    parameters: defaultParameters(module),
  });
}

// -- records ------------------------------------------------------------------------------------

export function toRecord(s0: BuilderState): ScenarioRecord {
  const s = prune(s0);
  const rec: ScenarioRecord = {
    module: s.module,
    grid:
      s.nz > 1
        ? { nx: s.nx, ny: s.ny, nz: s.nz, length: { ...s.length } }
        : { nx: s.nx, ny: s.ny, length: { ...s.length } },
  };
  if (s.nz > 1 && (s.periodic.x || s.periodic.y || s.periodic.z))
    rec.periodic = { x: s.periodic.x, y: s.periodic.y, z: !!s.periodic.z };
  else if (s.periodic.x || s.periodic.y)
    rec.periodic = { x: s.periodic.x, y: s.periodic.y };
  rec.map = { legend: structuredClone(s.legend), rows: [...s.rows] };
  if (s.nz > 1 && s.extra.length) rec.blocks = structuredClone(s.extra);
  rec.parameters = structuredClone(s.parameters);
  return rec;
}

/** A builder state from a record: a block map, or plain blocks (`rect` or `cells`). */
export function fromRecord(rec: ScenarioRecord): BuilderState {
  const { nx, ny, length } = rec.grid;
  const nz = rec.grid.nz ?? 1;
  const module = (rec.module ?? "flow") as Module;
  let s: BuilderState = {
    module,
    nx,
    ny,
    nz,
    extra: [],
    length: { ...length },
    periodic:
      nz > 1
        ? { x: !!rec.periodic?.x, y: !!rec.periodic?.y, z: !!rec.periodic?.z }
        : { x: !!rec.periodic?.x, y: !!rec.periodic?.y },
    rows: Array.from({ length: ny }, () => FLUID.repeat(nx)),
    legend: {},
    parameters: structuredClone(rec.parameters ?? {}),
  };
  if (rec.map) {
    if (rec.map.rows.length !== ny)
      throw new Error(`map has ${rec.map.rows.length} rows; grid.ny is ${ny}`);
    s = {
      ...s,
      legend: structuredClone(rec.map.legend),
      rows: rec.map.rows.map((r) => {
        if (r.length !== nx)
          throw new Error(`a map row has ${r.length} cells; grid.nx is ${nx}`);
        return r;
      }),
    };
  }
  for (const b of rec.blocks ?? []) {
    const { rect, cells, ...spec } = b;
    const plain = spec as BlockSpec;
    const added = addBlock(s, plain);
    let list: [number, number][] = [];
    if (rect && rect.length === 4)
      list = rectCells([rect[0], rect[1]], [rect[2], rect[3]]);
    else if (cells) list = cells.map((c) => [c[0], c[1]] as [number, number]);
    if (nz > 1 && list.some(([i, j]) => cellAt(s, i, j) !== FLUID)) {
      // stacked in z over mapped cells: kept as a plain block (scenario_map.to_map's rule)
      s = {
        ...s,
        extra: [
          ...s.extra,
          structuredClone({ ...plain, rect: rect ?? [] }) as ExtraBlock,
        ],
      };
      continue;
    }
    s = paint(added.state, list, added.key);
  }
  return prune(s);
}

/** A stable text of a record, for comparing round trips (keys sorted, as .qgraph.yaml writes them). */
export function canonical(value: unknown): string {
  const sort = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(sort);
    if (v && typeof v === "object")
      return Object.fromEntries(
        Object.keys(v as Record<string, unknown>)
          .sort()
          .map((k) => [k, sort((v as Record<string, unknown>)[k])]),
      );
    return v;
  };
  return JSON.stringify(sort(value));
}

// -- history ------------------------------------------------------------------------------------

export type History = {
  past: BuilderState[];
  present: BuilderState;
  future: BuilderState[];
};

const MAX_HISTORY = 200;

export function history(present: BuilderState): History {
  return { past: [], present, future: [] };
}

/** Record a new present (a no-op change is not an undo step). */
export function commit(h: History, next: BuilderState): History {
  if (next === h.present) return h;
  return {
    past: [...h.past, h.present].slice(-MAX_HISTORY),
    present: next,
    future: [],
  };
}

export function undo(h: History): History {
  const prev = h.past[h.past.length - 1];
  if (!prev) return h;
  return {
    past: h.past.slice(0, -1),
    present: prev,
    future: [h.present, ...h.future],
  };
}

export function redo(h: History): History {
  const next = h.future[0];
  if (!next) return h;
  return {
    past: [...h.past, h.present],
    present: next,
    future: h.future.slice(1),
  };
}
