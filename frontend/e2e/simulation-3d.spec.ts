import { type Page, expect, test } from "@playwright/test";

/**
 * The 3D view in a real browser against a stand-in frame API: a 16 x 12 x 10
 * closed box. Dragging turns the model like a 3D model viewer (the picture
 * changes and the angle readout follows), and the expand button grows the
 * window to the whole screen and the canvas with it.
 */
const NX = 16;
const NY = 12;
const NZ = 10;
const N = 3;
const RUN = "run-e2e-3d";

function manifest() {
  return {
    kind: "qstudio.frames-manifest/v1",
    module: "thermal_flow",
    grid: { nx: NX, ny: NY, nz: NZ, dx: { value: 0.001, unit: "m" } },
    fields: [
      {
        name: "T",
        unit: "K",
        description: "T",
        display: {
          dtype: "uint8",
          scale: 20 / 255,
          offset: 290,
          min: 290,
          max: 310,
          range: "fixed",
        },
      },
    ],
    frames: {
      count: N,
      steps: [0, 100, 200],
      t_physical: [0, 0.1, 0.2],
      every_steps: 100,
      raw_every: 10,
      raw_indices: [0],
      steady_index: N - 1,
    },
    time: {
      dt_lattice: 1,
      dt_physical: { value: 0.001, unit: "s" },
      final_step: 200,
      final_t_physical: 0.2,
    },
    solver: { version: "qstudio-physics/e2e", collision: "regularized" },
    scenario_sha256: "0".repeat(64),
  };
}

const wall = (i: number, j: number, k: number) =>
  i === 0 || j === 0 || k === 0 || i === NX - 1 || j === NY - 1 || k === NZ - 1;

/** Slice (width, height) of an axis, as the frame API serves it. */
const dims = (axis: string | null): [number, number] =>
  axis === "x" ? [NY, NZ] : axis === "y" ? [NX, NZ] : [NX, NY];

async function fakeFrames(page: Page) {
  await page.route(`**/v1/runs/${RUN}/frames**`, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const axis = url.searchParams.get("axis");
    if (path.endsWith("/frames"))
      return route.fulfill({
        json: {
          run_id: RUN,
          status: "succeeded",
          sets: [
            {
              node: "flow",
              port: "field_ref",
              stage: "s0",
              manifest: manifest(),
            },
          ],
        },
      });
    if (path.endsWith("/solid")) {
      const body: number[] = [];
      if (!axis) {
        for (let k = 0; k < NZ; k++)
          for (let j = 0; j < NY; j++)
            for (let i = 0; i < NX; i++) body.push(wall(i, j, k) ? 1 : 0);
      } else {
        const [w, h] = dims(axis);
        for (let n = 0; n < w * h; n++) body.push(0);
      }
      return route.fulfill({
        body: Buffer.from(body),
        contentType: "application/octet-stream",
      });
    }
    if (path.endsWith("/range")) {
      const start = Number(url.searchParams.get("start"));
      const stop = Number(url.searchParams.get("stop"));
      const [w, h] = dims(axis);
      const body: number[] = [];
      for (let f = start; f < stop; f++)
        for (let j = 0; j < h; j++)
          for (let i = 0; i < w; i++)
            body.push(Math.round((255 * ((i + f) % w)) / (w - 1)));
      return route.fulfill({
        body: Buffer.from(body),
        contentType: "application/octet-stream",
      });
    }
    return route.fulfill({ status: 404, json: { detail: "not in this test" } });
  });
}

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await fakeFrames(page);
});

const canvasShot = async (page: Page) =>
  (await page.locator("canvas[data-renderer]").screenshot()).toString("base64");

test("the 3D view turns, pans and zooms with the cursor", async ({ page }) => {
  await page.goto(`/dev/simulation?run=${RUN}`);
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.getByTestId("view3d-iso").click();
  await expect(page.getByText(/turned 45°, tilted 30°/)).toBeVisible();
  const canvas = page.locator("canvas[data-renderer]");
  await expect(canvas).toHaveClass(/cursor-grab/);
  const before = await canvasShot(page);
  const box = await canvas.boundingBox();
  if (!box) throw new Error("no canvas");
  const cx = box.x + box.width / 2;
  const cy = box.y + box.height / 2;
  // Drag 60 px right and 20 px down: 30 degrees around, 10 degrees more from above.
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  await page.mouse.move(cx + 30, cy + 10, { steps: 3 });
  await page.mouse.move(cx + 60, cy + 20, { steps: 3 });
  await page.mouse.up();
  await expect(page.getByText(/turned 15°, tilted 40°/)).toBeVisible();
  expect(await canvasShot(page)).not.toBe(before);
  // The wheel zooms in without scrolling anything.
  await page.mouse.wheel(0, -100);
  await expect(page.getByText(/zoom 2×/)).toBeVisible();
  // Shift-drag pans.
  await page.keyboard.down("Shift");
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  await page.mouse.move(cx + 40, cy + 30, { steps: 4 });
  await page.mouse.up();
  await page.keyboard.up("Shift");
  await expect(
    page.getByText(/turned 15°, tilted 40°.*pan [1-9]/),
  ).toBeVisible();
  // Reset brings the starting view back.
  await page.getByRole("button", { name: "Reset" }).click();
  await expect(
    page.getByText(/turned 45°, tilted 30° · zoom 1× · pan 0, 0 px/),
  ).toBeVisible();
});

test("the expand button fills the screen and grows the canvas", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto(`/dev/simulation?run=${RUN}`);
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await page.getByTestId("view3d-iso").click();
  const canvas = page.locator("canvas[data-renderer]");
  const small = await canvas.boundingBox();
  const expand = page.getByTestId("simulation-expand");
  await expect(expand).toHaveAccessibleName("Expand to full screen");
  await expand.click();
  await expect(dialog).toHaveAttribute("data-expanded", "true");
  await expect(expand).toHaveAccessibleName("Restore the window size");
  const full = await dialog.boundingBox();
  expect(full?.width).toBeGreaterThanOrEqual(1599);
  expect(full?.height).toBeGreaterThanOrEqual(999);
  await expect
    .poll(async () => (await canvas.boundingBox())?.width ?? 0)
    .toBeGreaterThan(small?.width ?? 0);
  // The whole canvas stays on screen.
  const big = await canvas.boundingBox();
  expect((big?.y ?? 0) + (big?.height ?? 0)).toBeLessThanOrEqual(1000);
  await expand.click();
  await expect(dialog).toHaveAttribute("data-expanded", "false");
  await expect
    .poll(async () => (await canvas.boundingBox())?.width ?? 0)
    .toBe(small?.width ?? 0);
});
