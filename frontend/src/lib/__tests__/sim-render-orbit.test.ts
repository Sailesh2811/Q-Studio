import {
  CpuRenderer,
  classifyOrbit,
  DEFAULT_ORBIT,
  FP,
  layoutOrbit,
  normalizeOrbit,
  orbitState,
  orbitTestScenes,
  PITCH_LIMIT,
  rayRange,
  type View,
  type VolumeModel,
  VOXEL,
} from "@qstudio/q-sim-render";
import { describe, expect, it } from "vitest";

/** The 3D view's orbit camera (orbit.ts): any yaw and pitch, integer rays, the same cutaway rules. */
describe("q-sim-render orbit camera", () => {
  const solidCube = (n: number): VolumeModel => ({
    nx: n,
    ny: n,
    nz: n,
    cells: new Uint8Array(n * n * n).fill(1),
    cut: { axis: "z", layer: n - 1 },
  });
  const at = (
    yaw: number,
    pitch: number,
    zoom = 1,
  ): View & {
    orbit: { yaw: number; pitch: number };
  } => ({ rotation: 0, zoom, pan: [0, 0], orbit: { yaw, pitch } });

  it("wraps yaw and never tips over the top", () => {
    expect(normalizeOrbit({ yaw: -30, pitch: 200 })).toEqual({
      yaw: 330,
      pitch: PITCH_LIMIT,
    });
    expect(normalizeOrbit({ yaw: 725, pitch: -400 })).toEqual({
      yaw: 5,
      pitch: -PITCH_LIMIT,
    });
  });

  it("hands the shader whole numbers only", () => {
    for (const [y, p] of [
      [0, 0],
      [45, 30],
      [133.7, -61.2],
      [359.9, 85],
    ]) {
      const L = layoutOrbit(14, 10, 12, 320, 180, at(y, p, 3));
      for (const v of [...L.O0, ...L.R, ...L.U, ...L.D])
        expect(Number.isInteger(v)).toBe(true);
      expect(L.D.some((d) => d !== 0)).toBe(true);
    }
  });

  it("sees the face toward the camera: looking down shows the hatched top", () => {
    const v = solidCube(8);
    const L = layoutOrbit(8, 8, 8, 320, 180, at(0, 80));
    const hit = classifyOrbit(160, 90, L, v);
    expect(hit?.state).toBe(VOXEL.solid);
    expect(hit?.axis).toBe(1); // entered through a y face
    expect(hit?.voxel[1]).toBe(7); // the top layer
    const below = layoutOrbit(8, 8, 8, 320, 180, at(0, -80));
    expect(classifyOrbit(160, 90, below, v)?.voxel[1]).toBe(0);
  });

  it("misses outside the volume and keeps every ray inside the grid", () => {
    const v = solidCube(6);
    const L = layoutOrbit(6, 6, 6, 320, 180, at(30, 20));
    expect(classifyOrbit(0, 0, L, v)).toBeNull();
    for (let py = 0; py < 180; py += 7)
      for (let px = 0; px < 320; px += 7) {
        const o: [number, number, number] = [
          L.O0[0] + px * L.R[0] + py * L.U[0],
          L.O0[1] + px * L.R[1] + py * L.U[1],
          L.O0[2] + px * L.R[2] + py * L.U[2],
        ];
        const r = rayRange(o, L);
        if (!r) continue;
        for (const t of [r.tIn, r.tOut])
          for (let a = 0; a < 3; a++) {
            const p = o[a] + t * L.D[a];
            expect(p).toBeGreaterThanOrEqual(0);
            expect(p).toBeLessThan(6 * FP);
          }
      }
  });

  it("clears the viewer's side of the cut and keeps the plane as field voxels", () => {
    const n = 8;
    const v: VolumeModel = {
      nx: n,
      ny: n,
      nz: n,
      cells: new Uint8Array(n * n * n),
      cut: { axis: "z", layer: 4 },
    };
    // Camera on the +z side (yaw 0): voxels with z > 4 are cut away.
    const front = layoutOrbit(n, n, n, 320, 180, at(0, 10));
    expect(front.sign[2]).toBe(1);
    expect(orbitState([3, 3, 5], front, v)).toBe(VOXEL.clear);
    expect(orbitState([3, 3, 4], front, v)).toBe(VOXEL.field);
    expect(orbitState([3, 3, 2], front, v)).toBe(VOXEL.clear);
    // From behind (yaw 180) the other side goes.
    const back = layoutOrbit(n, n, n, 320, 180, at(180, 10));
    expect(back.sign[2]).toBe(-1);
    expect(orbitState([3, 3, 3], back, v)).toBe(VOXEL.clear);
    expect(orbitState([3, 3, 5], back, v)).toBe(VOXEL.clear);
  });

  it("draws, picks and redraws the same pixels through the CPU reference", () => {
    for (const s of orbitTestScenes()) {
      const r = new CpuRenderer();
      r.init(null, { width: 160, height: 90 });
      r.setVolume(s.volume);
      r.setView(s.view);
      r.setOverlay({ mode: s.mode, compare: null, divider: 0 });
      r.setField(s.plane, s.scale);
      const a = r.tones();
      expect(a.some((x) => x !== 0)).toBe(true);
      expect(r.tones()).toEqual(a);
      expect(r.pick(80, 45)).not.toBeNull();
      expect(r.pick(0, 0)).toBeNull();
    }
  });

  it("turning the camera changes the picture; the default is a three-quarter view from above", () => {
    expect(DEFAULT_ORBIT.pitch).toBeGreaterThan(0);
    const [s] = orbitTestScenes();
    const draw = (yaw: number) => {
      const r = new CpuRenderer();
      r.init(null, { width: 160, height: 90 });
      r.setVolume(s.volume);
      r.setView({ ...s.view, orbit: { yaw, pitch: 30 } });
      r.setOverlay({ mode: "dither", compare: null, divider: 0 });
      r.setField(s.plane, s.scale);
      return r.tones();
    };
    expect(draw(10)).not.toEqual(draw(100));
  });
});
