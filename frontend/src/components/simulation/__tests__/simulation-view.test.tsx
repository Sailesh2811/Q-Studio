// @vitest-environment jsdom
import { FrameLoader } from "@/components/simulation/frame-loader";
import { SimulationView } from "@/components/simulation/simulation-view";
import { detect } from "@/components/notebook/viz/output-views";
import type { Manifest } from "@/lib/simulation";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const NX = 4;
const NY = 3;
const CELLS = NX * NY;
const COUNT = 5;

function manifest(extra: Partial<Manifest> = {}): Manifest {
  const field = (
    name: string,
    unit: string,
    offset: number,
    scale: number,
  ) => ({
    name,
    unit,
    description: name,
    display: {
      dtype: "uint8" as const,
      scale,
      offset,
      min: offset,
      max: offset + 255 * scale,
      range: "fixed",
    },
  });
  return {
    kind: "qstudio.frames-manifest/v1",
    module: "thermal_flow",
    grid: { nx: NX, ny: NY, nz: 1, dx: { value: 0.01, unit: "m" } },
    fields: [
      field("ux", "m/s", -0.1, 0.2 / 255),
      field("uy", "m/s", -0.1, 0.2 / 255),
      field("T", "K", 290, 20 / 255),
    ],
    frames: {
      count: COUNT,
      steps: [0, 100, 200, 300, 400],
      t_physical: [0, 1, 2, 3, 4],
      every_steps: 100,
      raw_every: 10,
      raw_indices: [0, 4],
      steady_index: 4,
    },
    time: {
      dt_lattice: 1,
      dt_physical: { value: 0.01, unit: "s" },
      final_step: 400,
      final_t_physical: 4,
    },
    solver: { version: "qstudio-physics/test", collision: "regularized" },
    scenario_sha256: "ab".repeat(32),
    ...extra,
  };
}

type Call = { url: string };
let calls: Call[];
let listBody: unknown;

function respond(url: string): Response {
  const u = new URL(url, "http://x");
  const path = u.pathname;
  if (path.endsWith("/frames"))
    return new Response(JSON.stringify(listBody), { status: 200 });
  if (path.endsWith("/frames/solid")) {
    const solid = new Uint8Array(CELLS);
    solid[0] = 1;
    return new Response(solid, { status: 200 });
  }
  if (path.endsWith("/frames/range")) {
    const start = Number(u.searchParams.get("start"));
    const stop = Number(u.searchParams.get("stop"));
    const body = new Uint8Array((stop - start) * CELLS);
    // frame f, cell c: value (f * 40 + c * 3) clipped
    for (let f = start; f < stop; f++)
      for (let c = 0; c < CELLS; c++)
        body[(f - start) * CELLS + c] = Math.min(255, f * 40 + c * 3);
    return new Response(body, { status: 200 });
  }
  if (path.endsWith("/frames/export"))
    return new Response(new Uint8Array([1, 2, 3]), {
      status: 200,
      headers: {
        "content-disposition": `attachment; filename="flow-run-${u.searchParams.get("format")}.bin"`,
      },
    });
  const m = /\/frames\/(\d+)$/.exec(path);
  if (m && u.searchParams.get("format") === "f32") {
    const v = new Float32Array(CELLS);
    v[NX + 1] = 301.25; // cell (i = 1, j = 1)
    return new Response(v.buffer, { status: 200 });
  }
  return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
}

beforeEach(() => {
  calls = [];
  listBody = {
    run_id: "run-1",
    status: "succeeded",
    sets: [
      { node: "flow", port: "field_ref", stage: "s0", manifest: manifest() },
    ],
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      calls.push({ url });
      return respond(url);
    }),
  );
  // jsdom has no canvas: both renderers run headless (the CPU path still computes every pixel).
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  vi.stubGlobal(
    "requestAnimationFrame",
    (cb: FrameRequestCallback) =>
      setTimeout(() => cb(performance.now()), 16) as unknown as number,
  );
  vi.stubGlobal("cancelAnimationFrame", (id: number) => clearTimeout(id));
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const open = (props: Partial<Parameters<typeof SimulationView>[0]> = {}) =>
  render(
    <SimulationView
      target={{ runId: "run-1" }}
      prefer="cpu-reference"
      loader={new FrameLoader(false)}
      reducedMotion
      {...props}
    />,
  );

const announcer = () => screen.getByTestId("sim-announcer");
const region = () => screen.getByTestId("simulation-canvas-region");

describe("Simulation window", () => {
  it("opens on the steady frame, paused, under reduced motion; legend, units and run info", async () => {
    open();
    await waitFor(() =>
      expect(screen.getByTestId("frame-label").textContent).toContain("5/5"),
    );
    expect(
      screen.getByRole("button", { name: "Play" }).getAttribute("aria-pressed"),
    ).toBe("false");
    // T is preferred over velocity; the legend shows its unit and the fixed range
    expect(screen.getByTestId("legend").textContent).toContain("T [K]");
    expect(screen.getByTestId("legend").textContent).toContain("310 K");
    expect(screen.getByTestId("range-mode").textContent).toContain(
      "fixed for the run",
    );
    expect(screen.getByTestId("run-info").textContent).toContain(
      "4 × 3 (nz = 1)",
    );
    expect(screen.getByTestId("run-info").textContent).toContain("regularized");
    expect(
      screen.getByText(/reduced motion: playback starts paused/),
    ).toBeTruthy();
    // only the shown field's frames were fetched, as one range
    const ranges = calls.filter((c) => c.url.includes("/frames/range"));
    expect(ranges).toHaveLength(1);
    expect(ranges[0].url).toContain("field=T");
  });

  it("plays from the first frame when motion is allowed, and stops at the end", async () => {
    open({ reducedMotion: false });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy(),
    );
    await waitFor(
      () =>
        expect(screen.getByTestId("frame-label").textContent).toContain("5/5"),
      { timeout: 3000 },
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Play" })).toBeTruthy(),
    );
  });

  it("keyboard: frames, play/pause, Night (rate-limited), precision, rotation, announced politely", async () => {
    open();
    await waitFor(() =>
      expect(screen.getByTestId("frame-label").textContent).toContain("5/5"),
    );
    expect(announcer().getAttribute("aria-live")).toBe("polite");
    region().focus();
    fireEvent.keyDown(region(), { key: "ArrowLeft" });
    await waitFor(() =>
      expect(announcer().textContent).toBe("Frame 4 of 5, step 300, t = 3 s"),
    );
    fireEvent.keyDown(region(), { key: "Home" });
    await waitFor(() =>
      expect(announcer().textContent).toBe("Frame 1 of 5, step 0, t = 0 s"),
    );
    fireEvent.keyDown(region(), { key: "s" });
    await waitFor(() =>
      expect(screen.getByTestId("frame-label").textContent).toContain("5/5"),
    );
    // Night: one swap, a second press within 500 ms is ignored (no flashing)
    const night = screen.getByRole("button", { name: "Night" });
    fireEvent.keyDown(region(), { key: "n" });
    fireEvent.keyDown(region(), { key: "n" });
    fireEvent.keyDown(region(), { key: "n" });
    expect(night.getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => expect(announcer().textContent).toBe("Night view"));
    fireEvent.keyDown(region(), { key: "p" });
    expect(
      screen
        .getByRole("button", { name: "Precision" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    await waitFor(() => expect(announcer().textContent).toBe("Precision view"));
    fireEvent.keyDown(region(), { key: "r" });
    await waitFor(() =>
      expect(announcer().textContent).toBe("Rotated to 90 degrees"),
    );
    fireEvent.keyDown(region(), { key: "+" });
    expect(screen.getByText(/90° · zoom 2×/)).toBeTruthy();
    fireEvent.keyDown(region(), { key: " " });
    await waitFor(() => expect(announcer().textContent).toBe("Playing"));
  });

  it("probe readout: position and value with units; exact float32 on a raw frame", async () => {
    open();
    await waitFor(() =>
      expect(screen.getByTestId("frame-label").textContent).toContain("5/5"),
    );
    fireEvent.change(screen.getByLabelText("Probe column i"), {
      target: { value: "1" },
    });
    fireEvent.change(screen.getByLabelText("Probe row j"), {
      target: { value: "1" },
    });
    const probe = screen.getByTestId("probe-value");
    expect(probe.textContent).toContain("x = 0.01 m, y = 0.01 m");
    await waitFor(() =>
      expect(probe.textContent).toContain("301.25 K (exact, float32 frame)"),
    );
    // a display-only frame: the 8-bit value with its error bound
    fireEvent.keyDown(region(), { key: "ArrowLeft" });
    await waitFor(() =>
      expect(probe.textContent).toContain("(8-bit display value)"),
    );
    expect(probe.textContent).toMatch(/± 0\.0392\d* K/);
    // a solid cell has no fluid value
    fireEvent.change(screen.getByLabelText("Probe row j"), {
      target: { value: "0" },
    });
    fireEvent.change(screen.getByLabelText("Probe column i"), {
      target: { value: "0" },
    });
    await waitFor(() => expect(probe.textContent).toContain("solid cell"));
  });

  it("field picker, auto range and compare divider (keyboard-movable)", async () => {
    open();
    await waitFor(() =>
      expect(screen.getByTestId("frame-label").textContent).toContain("5/5"),
    );
    fireEvent.change(screen.getByLabelText("Field"), {
      target: { value: "ux" },
    });
    await waitFor(() =>
      expect(screen.getByTestId("legend").textContent).toContain("ux [m/s]"),
    );
    fireEvent.click(screen.getByLabelText("Auto range (this frame)"));
    expect(screen.getByTestId("range-mode").textContent).toContain(
      "auto: this frame's own min to max",
    );
    fireEvent.change(screen.getByLabelText("Compare with field"), {
      target: { value: "T" },
    });
    const divider = await screen.findByTestId("compare-divider");
    expect(divider.getAttribute("aria-valuenow")).toBe("160");
    fireEvent.keyDown(divider, { key: "ArrowRight" });
    expect(divider.getAttribute("aria-valuenow")).toBe("164");
    fireEvent.keyDown(divider, { key: "ArrowLeft", shiftKey: true });
    expect(divider.getAttribute("aria-valuenow")).toBe("132");
    expect(divider.getAttribute("aria-valuetext")).toContain(
      "ux left, T right",
    );
  });

  it("exports through the frame API with the run's node", async () => {
    open();
    await waitFor(() =>
      expect(screen.getByTestId("frame-label").textContent).toContain("5/5"),
    );
    let n = 0;
    for (const name of ["npz", "VTI", "CSV", "GIF", "PNG · field"]) {
      fireEvent.click(screen.getByRole("button", { name }));
      n++;
      await waitFor(() =>
        expect(
          calls.filter((c) => c.url.includes("/frames/export")),
        ).toHaveLength(n),
      );
      await waitFor(() =>
        expect(
          screen.getByRole("button", { name }).hasAttribute("disabled"),
        ).toBe(false),
      );
    }
    const exports = calls
      .filter((c) => c.url.includes("/frames/export"))
      .map((c) => new URL(c.url, "http://x").searchParams);
    expect(exports.map((q) => q.get("format"))).toEqual([
      "npz",
      "vti",
      "csv",
      "gif",
      "png",
    ]);
    expect(exports.every((q) => q.get("node") === "flow")).toBe(true);
    expect(exports[2].get("frame")).toBe("4"); // frame 5 is a raw frame
    // WebM is not built (register X18): no control for it (Phase 2.5 removed the always-disabled button).
    expect(screen.queryByRole("button", { name: "WebM" })).toBeNull();
    // the 1-bit view as PNG, drawn by the CPU reference in the browser
    fireEvent.click(screen.getByRole("button", { name: "PNG · this view" }));
    expect(screen.getAllByText(/-view\.png$/).length).toBeGreaterThan(0);
  });

  it("falls back to the CPU renderer when WebGL2 is unavailable, and says so", async () => {
    open({ prefer: "webgl2-1bit" });
    await waitFor(() =>
      expect(screen.getByTestId("renderer-fallback").textContent).toBe(
        "WebGL2 unavailable — using CPU renderer",
      ),
    );
    expect(
      document.querySelector("canvas")?.getAttribute("data-renderer"),
    ).toBe("cpu-reference");
  });

  it("honest empty and diverged states", async () => {
    listBody = { run_id: "run-1", status: "succeeded", sets: [] };
    const first = open();
    await waitFor(() =>
      expect(screen.getByTestId("simulation-empty").textContent).toContain(
        "No frames",
      ),
    );
    first.unmount();
    listBody = {
      run_id: "run-1",
      status: "failed",
      sets: [
        {
          node: "flow",
          port: "field_ref",
          stage: "s0",
          manifest: manifest({
            diverged: {
              step: 900,
              field: "rho",
              cell: [0, 2, 3],
              message: "diverged",
            },
          }),
        },
      ],
    };
    open();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Run diverged at step 900");
    expect(alert.textContent).toContain("cell i = 3, j = 2");
    expect(alert.textContent).toContain("the last is step 400");
  });

  it("a running run says frames come when it ends", async () => {
    listBody = { run_id: "run-1", status: "running", sets: [] };
    open();
    await waitFor(() =>
      expect(screen.getByTestId("simulation-empty").textContent).toContain(
        "running",
      ),
    );
  });

  it("tracers are offered only with a velocity field and stay still under reduced motion", async () => {
    open();
    await waitFor(() =>
      expect(screen.getByTestId("frame-label").textContent).toContain("5/5"),
    );
    const tracers = screen.getByRole("button", { name: "Tracers" });
    expect(tracers.getAttribute("title")).toContain("Reduced motion");
    await act(async () => {
      fireEvent.click(tracers);
    });
    await waitFor(() =>
      expect(calls.some((c) => c.url.includes("field=ux"))).toBe(true),
    );
    expect(calls.some((c) => c.url.includes("field=uy"))).toBe(true);
  });
});

describe("notebook output detection", () => {
  it("a stored field reference is a simulation", () => {
    const ref = {
      kind: "qstudio.field-ref/v1",
      stored: true,
      frames: 3,
      fields: ["ux"],
      grid: { nx: 4, ny: 4, nz: 1 },
    };
    expect(detect(ref).view).toBe("simulation");
    expect(
      detect({
        kind: "qstudio.field-ref/v1",
        stored: false,
        reason: "no store",
      }).view,
    ).toBe("simulation");
  });

  it("3D view: drag turns the model, Shift-drag pans, the wheel zooms, keys turn and tilt, 0 resets", async () => {
    // A 4 x 3 x 4 run: z slices are 4 x 3 (the frames above); the 3D view loads the whole voxel mask.
    const NZ = 4;
    listBody = {
      run_id: "run-1",
      status: "succeeded",
      sets: [
        {
          node: "flow",
          port: "field_ref",
          stage: "s0",
          manifest: manifest({
            grid: { nx: NX, ny: NY, nz: NZ, dx: { value: 0.01, unit: "m" } },
          }),
        },
      ],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        const u = new URL(url, "http://x");
        if (u.pathname.endsWith("/frames/solid") && !u.searchParams.get("axis"))
          return new Response(new Uint8Array(CELLS * NZ), { status: 200 });
        return respond(url);
      }),
    );
    // jsdom has no PointerEvent: a MouseEvent with a pointer id carries clientX/Y and buttons.
    if (!("PointerEvent" in window))
      vi.stubGlobal(
        "PointerEvent",
        class extends MouseEvent {
          pointerId = 1;
        },
      );
    open();
    fireEvent.click(await screen.findByTestId("view3d-iso"));
    await waitFor(() =>
      expect(screen.getByText(/turned 45°, tilted 30°/)).toBeTruthy(),
    );
    const canvas = screen.getByTestId("simulation-canvas");
    expect(canvas.className).toContain("cursor-grab");
    // Drag 40 px left: half a degree per pixel turns the model 20 degrees.
    fireEvent.pointerDown(canvas, { clientX: 100, clientY: 100, button: 0 });
    fireEvent.pointerMove(canvas, { clientX: 140, clientY: 120, buttons: 1 });
    fireEvent.pointerUp(canvas, { clientX: 140, clientY: 120 });
    await waitFor(() =>
      expect(screen.getByText(/turned 25°, tilted 40°/)).toBeTruthy(),
    );
    // Shift-drag pans in whole internal pixels and leaves the angle alone.
    fireEvent.pointerDown(canvas, {
      clientX: 0,
      clientY: 0,
      button: 0,
      shiftKey: true,
    });
    fireEvent.pointerMove(canvas, { clientX: 40, clientY: 20, buttons: 1 });
    fireEvent.pointerUp(canvas);
    await waitFor(() =>
      expect(
        screen.getByText(/turned 25°, tilted 40°.*pan [1-9]/),
      ).toBeTruthy(),
    );
    // The wheel zooms (and does not scroll the page).
    const wheel = new WheelEvent("wheel", { deltaY: -100, cancelable: true });
    act(() => {
      canvas.dispatchEvent(wheel);
    });
    expect(wheel.defaultPrevented).toBe(true);
    await waitFor(() => expect(screen.getByText(/zoom 2×/)).toBeTruthy());
    region().focus();
    fireEvent.keyDown(region(), { key: "." });
    await waitFor(() =>
      expect(announcer().textContent).toBe(
        "Turned to 40 degrees around, 40 degrees above",
      ),
    );
    fireEvent.keyDown(region(), { key: "PageDown" });
    await waitFor(() =>
      expect(announcer().textContent).toBe(
        "Turned to 40 degrees around, 30 degrees above",
      ),
    );
    fireEvent.keyDown(region(), { key: "0" });
    await waitFor(() =>
      expect(
        screen.getByText(/turned 45°, tilted 30° · zoom 1× · pan 0, 0 px/),
      ).toBeTruthy(),
    );
    expect(region().getAttribute("aria-label")).toContain(
      "Drag to turn the model",
    );
  });
});
