import {
  CpuRenderer,
  layout3d,
  sliceDims,
  type VolumeModel,
  volumeTestScenes,
  voxelState,
  VOXEL,
} from "@qstudio/q-sim-render";
import { describe, expect, it } from "vitest";

/** The isometric 3D view (Phase 2.1): cutaway, slicing, decimation and picking. */
describe("q-sim-render volume view", () => {
  const box = (n: number): VolumeModel => {
    const cells = new Uint8Array(n * n * n);
    for (let k = 0; k < n; k++)
      for (let j = 0; j < n; j++)
        for (let i = 0; i < n; i++)
          cells[(k * n + j) * n + i] =
            i === 0 ||
            j === 0 ||
            k === 0 ||
            i === n - 1 ||
            j === n - 1 ||
            k === n - 1
              ? 1
              : 0;
    return { nx: n, ny: n, nz: n, cells, cut: { axis: "z", layer: n >> 1 } };
  };

  it("slices match the frame API's planes", () => {
    expect(sliceDims(4, 5, 6, "z")).toEqual([4, 5, 6]);
    expect(sliceDims(4, 5, 6, "y")).toEqual([4, 6, 5]);
    expect(sliceDims(4, 5, 6, "x")).toEqual([5, 6, 4]);
  });

  it("removes the viewer's side of the cut and keeps the plane's fluid as field voxels", () => {
    const v = box(8);
    const L = layout3d(8, 8, 8, 320, 180, {
      rotation: 0,
      zoom: 1,
      pan: [0, 0],
    });
    // at rotation 0, larger z is farther away (b = nz - 1 - k): the plane k = 4 faces the viewer
    expect(L.sign).toEqual([1, 1, -1]);
    const state = (i: number, j: number, k: number) =>
      voxelState(i, 7 - k, j, L, v); // display (a, b) and layer c
    expect(state(3, 3, 4)).toBe(VOXEL.field);
    expect(state(3, 3, 5)).toBe(VOXEL.clear); // fluid behind the plane is clear
    expect(state(3, 3, 3)).toBe(VOXEL.clear); // the viewer's side is removed
    expect(state(0, 3, 6)).toBe(VOXEL.solid);
  });

  it("decimates a volume too large for one pixel per half tile", () => {
    const L = layout3d(64, 64, 64, 160, 90, {
      rotation: 0,
      zoom: 1,
      pan: [0, 0],
    });
    expect(L.step).toBeGreaterThan(1);
    expect(L.s).toBe(1);
  });

  it("picks the voxel under a pixel and refuses a mismatched plane", () => {
    const s = volumeTestScenes()[0];
    const r = new CpuRenderer();
    r.init(null, { width: 160, height: 90 });
    r.setVolume(s.volume);
    r.setField(s.plane, s.scale);
    const tones = r.tones();
    const p = tones.findIndex((t) => t === 255);
    const hit = r.pick(p % 160, Math.floor(p / 160));
    expect(hit).not.toBeNull();
    expect(hit?.k).toBeGreaterThanOrEqual(0);
    expect(r.pick(0, 0)).toBeNull();
    expect(() =>
      r.setField(
        {
          nx: 3,
          ny: 3,
          nz: 1,
          values: new Float32Array(9),
          field: "T",
          unit: "K",
        },
        s.scale,
      ),
    ).toThrow(/slice of this volume/);
  });
});
