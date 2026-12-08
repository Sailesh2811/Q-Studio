/**
 * Tracers: dots advected through the stored velocity field (PLAN.md §14):
 * bilinear interpolation of the frame's nodes, midpoint RK2, on the CPU.
 *
 * Positions are in cell units: cell i spans [i, i + 1) and its node (the
 * solver's value) sits at i + 1/2. Velocities are in the frame's unit; `h`
 * converts them to cells per step (h = Δt_display / Δx), so only the time
 * scale is chosen for display, never the direction or the relative speed.
 */

export type VelocityField = {
  nx: number;
  ny: number;
  ux: ArrayLike<number>;
  uy: ArrayLike<number>;
  /** Non-zero cells are solid (tracers there are respawned). */
  solid?: Uint8Array | null;
};

/** Bilinear interpolation of nodal values at (x, y) in cell units; clamped at the outer nodes. */
export function bilinear(
  values: ArrayLike<number>,
  nx: number,
  ny: number,
  x: number,
  y: number,
): number {
  const gx = Math.min(Math.max(x - 0.5, 0), nx - 1);
  const gy = Math.min(Math.max(y - 0.5, 0), ny - 1);
  const i0 = Math.min(Math.floor(gx), nx - 2 < 0 ? 0 : nx - 2);
  const j0 = Math.min(Math.floor(gy), ny - 2 < 0 ? 0 : ny - 2);
  const i1 = Math.min(i0 + 1, nx - 1);
  const j1 = Math.min(j0 + 1, ny - 1);
  const fx = gx - i0;
  const fy = gy - j0;
  const v00 = values[j0 * nx + i0];
  const v10 = values[j0 * nx + i1];
  const v01 = values[j1 * nx + i0];
  const v11 = values[j1 * nx + i1];
  const v =
    (1 - fx) * (1 - fy) * v00 +
    fx * (1 - fy) * v10 +
    (1 - fx) * fy * v01 +
    fx * fy * v11;
  return Number.isFinite(v) ? v : 0;
}

export function velocityAt(
  f: VelocityField,
  x: number,
  y: number,
): [number, number] {
  return [bilinear(f.ux, f.nx, f.ny, x, y), bilinear(f.uy, f.nx, f.ny, x, y)];
}

/** One midpoint RK2 step of (x, y) with step h. */
export function rk2(
  f: VelocityField,
  x: number,
  y: number,
  h: number,
): [number, number] {
  const [u1, v1] = velocityAt(f, x, y);
  const [u2, v2] = velocityAt(f, x + 0.5 * h * u1, y + 0.5 * h * v1);
  return [x + h * u2, y + h * v2];
}

/** A small, seeded PRNG (mulberry32): the same seed gives the same tracers. */
export function prng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function fluidAt(f: VelocityField, x: number, y: number): boolean {
  if (!(x >= 0 && y >= 0 && x < f.nx && y < f.ny)) return false;
  return !f.solid || f.solid[Math.floor(y) * f.nx + Math.floor(x)] === 0;
}

function spawn(f: VelocityField, rand: () => number): [number, number] {
  for (let tries = 0; tries < 64; tries++) {
    const x = rand() * f.nx;
    const y = rand() * f.ny;
    if (fluidAt(f, x, y)) return [x, y];
  }
  return [Number.NaN, Number.NaN];
}

export class TracerSet {
  readonly positions: Float32Array;
  private readonly rand: () => number;

  constructor(
    count: number,
    private field: VelocityField,
    seed = 1,
  ) {
    this.rand = prng(seed);
    this.positions = new Float32Array(2 * count);
    for (let t = 0; t < count; t++) {
      const [x, y] = spawn(field, this.rand);
      this.positions[2 * t] = x;
      this.positions[2 * t + 1] = y;
    }
  }

  setField(field: VelocityField): void {
    this.field = field;
  }

  /** Advance every tracer by one RK2 step; tracers that leave the fluid start again elsewhere. */
  step(h: number): void {
    const p = this.positions;
    for (let t = 0; t < p.length; t += 2) {
      let [x, y] = Number.isFinite(p[t])
        ? rk2(this.field, p[t], p[t + 1], h)
        : [Number.NaN, Number.NaN];
      if (!fluidAt(this.field, x, y)) [x, y] = spawn(this.field, this.rand);
      p[t] = x;
      p[t + 1] = y;
    }
  }
}

/** Largest speed in the field (frame units), for choosing a display time step. */
export function maxSpeed(f: VelocityField): number {
  let m = 0;
  for (let c = 0; c < f.nx * f.ny; c++) {
    if (f.solid?.[c]) continue;
    const s = Math.hypot(f.ux[c], f.uy[c]);
    if (Number.isFinite(s) && s > m) m = s;
  }
  return m;
}

/** The step h (cells per velocity unit) that moves the fastest tracer `cellsPerStep` cells. */
export function displayStep(f: VelocityField, cellsPerStep = 0.35): number {
  const m = maxSpeed(f);
  return m > 0 ? cellsPerStep / m : 0;
}

/**
 * How many tracers to seed for `fluidCells` fluid cells: one per 128 cells,
 * between 12 and 200 (chosen), so the sprites (4 x 4 pixels each) cover a
 * small part of the floor at about one pixel per cell and do not hide the
 * field they move through.
 */
export function tracerCount(fluidCells: number): number {
  return Math.max(12, Math.min(200, Math.round(fluidCells / 128)));
}
