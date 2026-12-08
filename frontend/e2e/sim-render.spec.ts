import { expect, test } from "@playwright/test";

/**
 * The WebGL2 renderer draws exactly what the CPU reference draws (PLAN.md
 * §14: both are threshold-only, so the match must be exact): every test
 * scene, compared pixel by pixel in RGB. Where the browser has no WebGL2
 * the test says so and is skipped; the golden images (Vitest) still hold.
 */
type Parity = {
  name: string;
  webgl: boolean;
  diff: number;
  pixels: number;
  error?: string;
};

test("WebGL2 and the CPU reference agree on every pixel", async ({ page }) => {
  await page.goto("/dev/sim-render");
  await page.waitForFunction(
    () => (window as unknown as { __simParity?: unknown }).__simParity,
  );
  const results = await page.evaluate(
    () => (window as unknown as { __simParity: Parity[] }).__simParity,
  );
  expect(results).toHaveLength(12); // six 2D scenes, three isometric and three orbit 3D scenes
  test.skip(
    !results.every((r) => r.webgl),
    `WebGL2 unavailable: ${results[0]?.error}`,
  );
  for (const r of results) expect(r.diff, r.name).toBe(0);
});

test("a 128² field with 400 tracers redraws every animation frame", async ({
  page,
  browserName,
}) => {
  test.skip(browserName !== "chromium", "frame timing is measured in Chromium");
  await page.goto("/dev/sim-render?fps=3");
  await page.waitForFunction(
    () => (window as unknown as { __simFps?: unknown }).__simFps,
    null,
    { timeout: 20_000 },
  );
  const r = await page.evaluate(
    () => (window as unknown as { __simFps: { intervals: number[] } }).__simFps,
  );
  const sorted = [...r.intervals].sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)];
  // headless frame pacing: a frame per vsync (~16.7 ms); M9 records the formal 60 fps figure
  expect(median).toBeLessThan(25);
});
