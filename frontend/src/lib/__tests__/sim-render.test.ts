import {
  BAYER_SIZES,
  bayerAt,
  bayerMatrix,
  bilinear,
  blockTest,
  CpuRenderer,
  classify,
  DEFAULT_THEME,
  dataToDisplay,
  dataToPixel,
  displayToData,
  ditherInk,
  encodePng,
  inkCoverage,
  layout,
  legendSteps,
  levels,
  MASK,
  lightness,
  luminance,
  parseColor,
  project,
  rk2,
  SURFACE,
  SwapGate,
  swapTheme,
  TRACER_CORE,
  TRACER_HALO,
  TracerSet,
  toneLut,
  tracerCount,
  crc32,
} from "@qstudio/q-sim-render";
import { describe, expect, it } from "vitest";

const VIEW = { rotation: 0 as const, zoom: 1, pan: [0, 0] as [number, number] };

describe("Bayer thresholds", () => {
  it("follows the recursive construction (2 x 2 base)", () => {
    expect([...bayerMatrix(2)]).toEqual([0, 2, 3, 1]);
    expect([...bayerMatrix(4)]).toEqual([
      0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5,
    ]);
  });
  it("is a permutation of 0..n²-1 and the bit formula agrees with the recursion", () => {
    for (const n of BAYER_SIZES) {
      const m = bayerMatrix(n);
      expect([...m].sort((a, b) => a - b)).toEqual(
        Array.from({ length: n * n }, (_, k) => k),
      );
      for (let y = 0; y < n; y++)
        for (let x = 0; x < n; x++) expect(bayerAt(x, y, n)).toBe(m[y * n + x]);
    }
  });
  it("is static in screen space: the threshold depends only on (x mod n, y mod n)", () => {
    const m = bayerMatrix(8);
    for (let level = 0; level < 256; level += 17)
      for (let y = 0; y < 8; y++)
        for (let x = 0; x < 8; x++)
          expect(ditherInk(level, x + 8 * 5, y + 8 * 3, 8, m)).toBe(
            ditherInk(level, x, y, 8, m),
          );
  });
  it("0 is paper, 255 ink, and ink density never falls as the level rises", () => {
    expect(inkCoverage(0, 8)).toBe(0);
    expect(inkCoverage(255, 8)).toBe(1);
    let prev = 0;
    for (let level = 0; level < 256; level++) {
      const c = inkCoverage(level, 8);
      expect(c).toBeGreaterThanOrEqual(prev);
      expect(Math.abs(c - level / 255)).toBeLessThanOrEqual(1 / 64 + 1e-12);
      prev = c;
    }
  });
});

describe("isometric projection", () => {
  it("round-trips display cells through data cells for every rotation", () => {
    for (const rotation of [0, 1, 2, 3] as const) {
      const L = layout(7, 5, 320, 180, { ...VIEW, rotation });
      const seen = new Set<number>();
      for (let b = 0; b < L.NY; b++)
        for (let a = 0; a < L.NX; a++) {
          const [i, j] = displayToData(a, b, L);
          expect(i >= 0 && i < 7 && j >= 0 && j < 5).toBe(true);
          seen.add(j * 7 + i);
          // the continuous map sends the cell centre into the same display cell
          const [ca, cb] = dataToDisplay(i + 0.5, j + 0.5, L);
          expect([Math.floor(ca), Math.floor(cb)]).toEqual([a, b]);
        }
      expect(seen.size).toBe(35);
    }
  });
  it("each 90° step turns the grid: rotations are proper (no mirror) relative to each other", () => {
    const det = (rotation: 0 | 1 | 2 | 3) => {
      const L = layout(9, 9, 320, 180, { ...VIEW, rotation });
      const [i0, j0] = displayToData(0, 0, L);
      const [i1, j1] = displayToData(1, 0, L);
      const [i2, j2] = displayToData(0, 1, L);
      return (i1 - i0) * (j2 - j0) - (j1 - j0) * (i2 - i0);
    };
    expect(new Set([0, 1, 2, 3].map((r) => det(r as 0 | 1 | 2 | 3)))).toEqual(
      new Set([-1]),
    );
  });
  it("picks the cell a ground point projects from, at every pixel centre (integer inverse)", () => {
    const L = layout(16, 12, 320, 180, VIEW);
    const none = () => false;
    let checked = 0;
    for (let b = 0; b < L.NY; b++)
      for (let a = 0; a < L.NX; a++) {
        const [sx, sy] = project(a + 0.5, b + 0.5, L);
        const hit = classify(Math.floor(sx), Math.floor(sy), L, none);
        expect([hit.a, hit.b]).toEqual([a, b]);
        checked++;
      }
    expect(checked).toBe(192);
  });
  it("fits the grid: whole scale up for small grids, whole reduction for large ones", () => {
    const small = layout(16, 16, 320, 180, VIEW);
    expect(small.den).toBe(1);
    expect(small.num).toBeGreaterThan(1);
    expect(layout(128, 128, 320, 180, VIEW)).toMatchObject({
      num: 1,
      den: 1,
      h: 1,
    });
    const big = layout(256, 256, 320, 180, VIEW);
    expect(big.num).toBe(1);
    expect(big.den).toBe(2);
    expect(big.h).toBe(0);
    expect(() => layout(8, 8, 320, 180, { ...VIEW, zoom: 1.5 })).toThrow(
      /whole/,
    );
    expect(() => layout(8, 8, 320, 180, { ...VIEW, pan: [0.5, 0] })).toThrow(
      /whole/,
    );
  });
  it("pan moves the image by whole pixels and the cell under a moved pixel is unchanged", () => {
    const L0 = layout(10, 10, 320, 180, VIEW);
    const L1 = layout(10, 10, 320, 180, { ...VIEW, pan: [7, -3] });
    const t = blockTest(new Uint8Array(100), L0);
    for (let p = 0; p < 300; p += 7) {
      const px = 100 + (p % 120);
      const py = 40 + (p % 90);
      const h0 = classify(px, py, L0, t);
      const h1 = classify(px + 7, py - 3, L1, t);
      expect([h1.surface, h1.a, h1.b]).toEqual([h0.surface, h0.a, h0.b]);
    }
  });
  it("draws blocks: a solid cell shows its top above its footprint and its side faces in front", () => {
    const cells = new Uint8Array(25);
    cells[2 * 5 + 2] = 1;
    const L = layout(5, 5, 320, 180, VIEW);
    const t = blockTest(cells, L);
    const [a, b] = dataToDisplay(2.5, 2.5, L);
    const [sx, sy] = project(a, b, L);
    expect(classify(Math.floor(sx), Math.floor(sy) - L.h, L, t).surface).toBe(
      SURFACE.top,
    );
    const surfaces = new Set<number>();
    for (let py = 0; py < 180; py++)
      for (let px = 0; px < 320; px++)
        surfaces.add(classify(px, py, L, t).surface);
    expect(surfaces).toEqual(
      new Set([
        SURFACE.background,
        SURFACE.floor,
        SURFACE.top,
        SURFACE.left,
        SURFACE.right,
      ]),
    );
  });
  it("refuses 3D scenes it cannot draw", () => {
    const r = new CpuRenderer();
    r.init(null, {});
    expect(() =>
      r.setScene({
        nx: 4,
        ny: 4,
        nz: 2,
        cells: new Uint8Array(32),
        probes: [],
      }),
    ).toThrow(/nz = 2/);
  });
  it("picks the data cell under a pixel, with k = 0", () => {
    const r = new CpuRenderer();
    r.init(null, {});
    r.setScene({ nx: 8, ny: 6, nz: 1, cells: new Uint8Array(48), probes: [] });
    const L = r.state.layout();
    if (!L) throw new Error("no layout");
    const [px, py] = dataToPixel(5.5, 1.5, L);
    expect(r.pick(px, py)).toEqual({ i: 5, j: 1, k: 0 });
    expect(r.pick(0, 0)).toBeNull();
  });
});

describe("levels, legend and palette", () => {
  it("copies stored display values exactly under the run's fixed range", () => {
    const values = new Uint8Array([0, 7, 128, 255]);
    const frame = {
      nx: 2,
      ny: 2,
      nz: 1,
      values,
      field: "T",
      unit: "K",
      encoding: { scale: 0.5, offset: 300 },
    };
    expect([
      ...levels(frame, { offset: 300, scale: 0.5, mode: "fixed" }),
    ]).toEqual([0, 7, 128, 255]);
    // an explicit auto range re-maps the same values (offset 300 + q * 0.5)
    expect([...levels(frame, { offset: 300, scale: 1, mode: "auto" })]).toEqual(
      [0, 4, 64, 128],
    );
  });
  it("maps float frames into the range and gives non-finite values level 0", () => {
    const frame = {
      nx: 3,
      ny: 1,
      nz: 1,
      values: new Float32Array([-1, 0.5, Number.NaN]),
      field: "ux",
      unit: "m/s",
    };
    expect([
      ...levels(frame, { offset: 0, scale: 1 / 255, mode: "fixed" }),
    ]).toEqual([0, 128, 0]);
  });
  it("legend steps cover the range with units' values and rising ink", () => {
    const steps = legendSteps({ offset: 290, scale: 0.1, mode: "fixed" }, 5);
    expect(steps[0].levels[0]).toBe(0);
    expect(steps[4].levels[1]).toBe(255);
    expect(steps[0].values[0]).toBeCloseTo(290);
    expect(steps[4].values[1]).toBeCloseTo(315.5);
    for (let k = 1; k < 5; k++) {
      expect(steps[k].levels[0]).toBe(steps[k - 1].levels[1] + 1);
      expect(steps[k].coverage).toBeGreaterThan(steps[k - 1].coverage);
    }
  });
  it("the palette has exactly ink and paper at the ends and L*-even greys between", () => {
    const lut = toneLut("#141414", "#f4f1ea");
    expect([...lut.subarray(0, 4)]).toEqual([0xf4, 0xf1, 0xea, 255]);
    expect([...lut.subarray(255 * 4, 256 * 4)]).toEqual([
      0x14, 0x14, 0x14, 255,
    ]);
    const L = (t: number) =>
      lightness(luminance([lut[t * 4], lut[t * 4 + 1], lut[t * 4 + 2]]));
    let prev = L(1);
    for (let t = 2; t < 255; t++) {
      expect(L(t)).toBeLessThanOrEqual(prev + 1e-9);
      prev = L(t);
    }
    expect(Math.abs(L(128) - (L(0) + L(255)) / 2)).toBeLessThan(1);
  });
  it("Night swaps ink and paper exactly, and swapping twice restores Day", () => {
    const day = { ink: "#141414", paper: "#f4f1ea" };
    const night = swapTheme(day);
    expect(night).toEqual({ ink: "#f4f1ea", paper: "#141414" });
    expect(swapTheme(night)).toEqual(day);
    expect(parseColor("rgb(1, 2, 3)")).toEqual([1, 2, 3]);
    expect(parseColor("#abc")).toEqual([0xaa, 0xbb, 0xcc]);
  });
  it("Night inverts every pixel of a dithered image (a palette swap, nothing redrawn)", () => {
    const r = new CpuRenderer();
    r.init(null, { width: 64, height: 36 });
    r.setScene({ nx: 6, ny: 6, nz: 1, cells: new Uint8Array(36), probes: [] });
    r.setField(
      {
        nx: 6,
        ny: 6,
        nz: 1,
        values: new Float32Array(36).map((_, k) => k / 35),
        field: "T",
        unit: "K",
      },
      { offset: 0, scale: 1 / 255, mode: "fixed" },
    );
    const tones = r.tones();
    const day = toneLut("#141414", "#f4f1ea");
    const night = toneLut("#f4f1ea", "#141414");
    for (let p = 0; p < tones.length; p++) {
      const t = tones[p];
      expect([...night.subarray(t * 4, t * 4 + 3)]).toEqual([
        ...day.subarray((255 - t) * 4, (255 - t) * 4 + 3),
      ]);
    }
  });
  it("the swap gate allows at most one Day/Night change per 500 ms", () => {
    let now = 0;
    const gate = new SwapGate(500, () => now);
    const allowed: number[] = [];
    for (now = 0; now <= 3000; now += 50) if (gate.request()) allowed.push(now);
    expect(allowed).toEqual([0, 500, 1000, 1500, 2000, 2500, 3000]);
    // never more than three changes in any one second (WCAG 2.3.1)
    for (const t of allowed)
      expect(
        allowed.filter((x) => x >= t && x < t + 1000).length,
      ).toBeLessThanOrEqual(2);
  });
});

describe("tracers", () => {
  it("bilinear interpolation is exact for a linear field", () => {
    const nx = 8;
    const ny = 6;
    const v = new Float64Array(nx * ny);
    for (let j = 0; j < ny; j++)
      for (let i = 0; i < nx; i++)
        v[j * nx + i] = 2 * (i + 0.5) - 3 * (j + 0.5) + 1;
    for (const [x, y] of [
      [1.2, 2.7],
      [3.5, 3.5],
      [6.9, 0.6],
    ])
      expect(bilinear(v, nx, ny, x, y)).toBeCloseTo(2 * x - 3 * y + 1, 12);
  });
  it("a uniform flow moves a tracer exactly u · h per step", () => {
    const f = {
      nx: 10,
      ny: 10,
      ux: new Float64Array(100).fill(0.3),
      uy: new Float64Array(100).fill(-0.1),
    };
    const [x, y] = rk2(f, 5, 5, 2);
    expect(x).toBeCloseTo(5.6, 12);
    expect(y).toBeCloseTo(4.8, 12);
  });
  it("solid-body rotation: RK2 matches its analytic amplification and phase", () => {
    const n = 64;
    const c = n / 2;
    const w = 0.01;
    const ux = new Float64Array(n * n);
    const uy = new Float64Array(n * n);
    for (let j = 0; j < n; j++)
      for (let i = 0; i < n; i++) {
        ux[j * n + i] = -w * (j + 0.5 - c);
        uy[j * n + i] = w * (i + 0.5 - c);
      }
    const f = { nx: n, ny: n, ux, uy };
    const h = 1;
    const steps = Math.round((2 * Math.PI) / (w * h));
    let x = c + 10;
    let y = c;
    for (let s = 0; s < steps; s++) [x, y] = rk2(f, x, y, h);
    // midpoint RK2 on rotation: radius grows by sqrt(1 + (wh)^4 / 4) per step,
    // and the angle advances atan2(wh, 1 - (wh)^2 / 2) per step
    const wh = w * h;
    const r = 10 * Math.sqrt(1 + wh ** 4 / 4) ** steps;
    const theta = steps * Math.atan2(wh, 1 - wh ** 2 / 2);
    expect(Math.hypot(x - c, y - c)).toBeCloseTo(r, 9);
    expect(x - c).toBeCloseTo(r * Math.cos(theta), 9);
    expect(y - c).toBeCloseTo(r * Math.sin(theta), 9);
    // and it is back near its start after one period (628 whole steps of 2π/0.01 = 628.3)
    expect(Math.hypot(x - c - 10, y - c)).toBeLessThan(0.04);
  });
  it("tracers that leave the fluid start again inside it, deterministically", () => {
    const solid = new Uint8Array(16 * 16);
    for (let i = 0; i < 16; i++) solid[8 * 16 + i] = i < 15 ? 1 : 0;
    const f = {
      nx: 16,
      ny: 16,
      ux: new Float64Array(256).fill(1),
      uy: new Float64Array(256),
      solid,
    };
    const a = new TracerSet(50, f, 7);
    const b = new TracerSet(50, f, 7);
    for (let s = 0; s < 40; s++) {
      a.step(0.9);
      b.step(0.9);
    }
    expect([...a.positions]).toEqual([...b.positions]);
    for (let t = 0; t < 100; t += 2) {
      const x = a.positions[t];
      const y = a.positions[t + 1];
      expect(x >= 0 && x < 16 && y >= 0 && y < 16).toBe(true);
      expect(solid[Math.floor(y) * 16 + Math.floor(x)]).toBe(0);
    }
  });
});

describe("PNG encoder", () => {
  it("writes a valid two-colour indexed PNG with correct CRCs", () => {
    const tones = new Uint8Array([0, 255, 255, 0, 0, 255]);
    const png = encodePng(3, 2, tones, toneLut("#000000", "#ffffff"), {
      "qstudio:field": "T",
    });
    expect([...png.subarray(0, 8)]).toEqual([137, 80, 78, 71, 13, 10, 26, 10]);
    const dv = new DataView(png.buffer);
    let o = 8;
    const types: string[] = [];
    while (o < png.length) {
      const len = dv.getUint32(o);
      const type = String.fromCharCode(...png.subarray(o + 4, o + 8));
      types.push(type);
      expect(dv.getUint32(o + 8 + len)).toBe(crc32(png, o + 4, o + 8 + len));
      if (type === "IHDR") expect([png[o + 16], png[o + 17]]).toEqual([1, 3]);
      o += 12 + len;
    }
    expect(types).toEqual(["IHDR", "PLTE", "tEXt", "IDAT", "IEND"]);
  });
});

describe("tracers are visible (M6 fix)", () => {
  // The M5 screenshot: a 130 x 130 heated cavity, a smooth 0..1 field dithered at
  // about one pixel per cell, Tracers on, and no tracer to be seen. A tracer was one
  // inverted pixel, which inside an ordered dither looks like the dither itself.
  const n = 130;
  const cells = new Uint8Array(n * n);
  for (let j = 0; j < n; j++)
    for (let i = 0; i < n; i++)
      if (i === 0 || j === 0 || i === n - 1 || j === n - 1)
        cells[j * n + i] = 1;
  const scene = { nx: n, ny: n, nz: 1, cells, probes: [] };
  const values = new Uint8Array(n * n);
  for (let j = 0; j < n; j++)
    for (let i = 0; i < n; i++)
      values[j * n + i] = Math.round((255 * (i + j)) / (2 * n - 2));
  const frame = { nx: n, ny: n, nz: 1, values, field: "theta", unit: null };
  const scale = { offset: 0, scale: 1, mode: "fixed" as const };
  const flow = {
    nx: n,
    ny: n,
    ux: new Float64Array(n * n).fill(0.2),
    uy: new Float64Array(n * n).fill(0.1),
    solid: cells,
  };

  const render = (
    tracers: Float32Array | null,
    mode: "dither" | "precision",
    theme = DEFAULT_THEME,
  ) => {
    const r = new CpuRenderer();
    r.setScene(scene);
    r.setTheme(theme);
    r.setView(VIEW);
    r.setField(frame, scale);
    r.setOverlay({ mode, compare: null, divider: 0 });
    if (tracers) r.setTracers(tracers);
    return { tones: r.tones(), L: r.state.layout() };
  };

  const sprite = [...TRACER_CORE, ...TRACER_HALO];

  for (const [mode, theme] of [
    ["dither", DEFAULT_THEME],
    ["precision", DEFAULT_THEME],
    ["dither", swapTheme(DEFAULT_THEME)],
  ] as const)
    it(`every tracer draws an ink core in a paper ring (${mode}, ${theme === DEFAULT_THEME ? "day" : "night"})`, () => {
      const set = new TracerSet(tracerCount(128 * 128), flow, 3);
      for (let s = 0; s < 5; s++) set.step(1);
      const { tones, L } = render(set.positions, mode, theme);
      const { tones: bare } = render(null, mode, theme);
      if (!L) throw new Error("no layout");
      const w = L.width;
      const pixels: [number, number][] = [];
      for (let t = 0; t < set.positions.length; t += 2)
        pixels.push(dataToPixel(set.positions[t], set.positions[t + 1], L));
      let checked = 0;
      pixels.forEach(([px, py], k) => {
        // a sprite another sprite overlaps is not checked (the core wins there)
        const overlapped = pixels.some(
          ([qx, qy], o) =>
            o !== k && Math.abs(qx - px) < 4 && Math.abs(qy - py) < 4,
        );
        if (overlapped) return;
        checked++;
        for (const [dx, dy] of TRACER_CORE)
          expect(tones[(py + dy) * w + px + dx]).toBe(255);
        for (const [dx, dy] of TRACER_HALO)
          expect(tones[(py + dy) * w + px + dx]).toBe(0);
        // and it differs from the field under it
        expect(
          sprite.some(
            ([dx, dy]) =>
              tones[(py + dy) * w + px + dx] !== bare[(py + dy) * w + px + dx],
          ),
        ).toBe(true);
      });
      expect(checked).toBeGreaterThan(pixels.length / 2);
    });

  it("no dither level of the field makes the tracer sprite", () => {
    const m = bayerMatrix(8);
    for (let level = 0; level < 256; level++)
      for (let y = 0; y < 8; y++)
        for (let x = 0; x < 8; x++) {
          const core = TRACER_CORE.every(([dx, dy]) =>
            ditherInk(level, x + 8 + dx, y + 8 + dy, 8, m),
          );
          const ring = TRACER_HALO.every(
            ([dx, dy]) => !ditherInk(level, x + 8 + dx, y + 8 + dy, 8, m),
          );
          expect(core && ring).toBe(false);
        }
  });

  it("overlays keep their precedence, and tracerCount stays in range", () => {
    expect(MASK.core).toBeGreaterThan(MASK.halo);
    expect(MASK.halo).toBeGreaterThan(MASK.invert);
    expect(tracerCount(0)).toBe(12);
    expect(tracerCount(128 * 100)).toBe(100);
    expect(tracerCount(1e6)).toBe(200);
  });
});
