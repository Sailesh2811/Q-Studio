import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

/**
 * The Simulation window against a stand-in frame API (no backend, no Docker):
 * a 32 x 24 run with an obstacle, 12 frames of a drifting temperature field
 * and a uniform velocity. Covers opening, the renderer in use, playback,
 * keyboard control with polite announcements, Night, reduced motion and the
 * dialog's accessibility (axe).
 */
const NX = 32;
const NY = 24;
const N = 12;
const RUN = "run-e2e";

function manifest() {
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
      dtype: "uint8",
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
    grid: { nx: NX, ny: NY, nz: 1, dx: { value: 0.001, unit: "m" } },
    fields: [
      field("ux", "m/s", 0, 0.01 / 255),
      field("uy", "m/s", -0.005, 0.01 / 255),
      field("T", "K", 290, 20 / 255),
    ],
    frames: {
      count: N,
      steps: Array.from({ length: N }, (_, i) => i * 100),
      t_physical: Array.from({ length: N }, (_, i) => i * 0.1),
      every_steps: 100,
      raw_every: 10,
      raw_indices: [0, 10, 11],
      steady_index: N - 1,
    },
    time: {
      dt_lattice: 1,
      dt_physical: { value: 0.001, unit: "s" },
      final_step: (N - 1) * 100,
      final_t_physical: 1.1,
    },
    solver: { version: "qstudio-physics/e2e", collision: "regularized" },
    scenario_sha256: "0".repeat(64),
  };
}

const solid = (i: number, j: number) => (i - 10) ** 2 + (j - 12) ** 2 <= 9;

function frame(field: string, f: number): number[] {
  const out: number[] = [];
  for (let j = 0; j < NY; j++)
    for (let i = 0; i < NX; i++) {
      if (field === "T")
        out.push(Math.round(255 * (((i + f * 2) % NX) / (NX - 1))));
      else if (field === "ux") out.push(200);
      else out.push(128);
    }
  return out;
}

async function fakeFrames(page: Page) {
  await page.route(`**/v1/runs/${RUN}/frames**`, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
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
      for (let j = 0; j < NY; j++)
        for (let i = 0; i < NX; i++) body.push(solid(i, j) ? 1 : 0);
      return route.fulfill({
        body: Buffer.from(body),
        contentType: "application/octet-stream",
      });
    }
    if (path.endsWith("/range")) {
      const start = Number(url.searchParams.get("start"));
      const stop = Number(url.searchParams.get("stop"));
      const field = url.searchParams.get("field") ?? "T";
      const body: number[] = [];
      for (let f = start; f < stop; f++) body.push(...frame(field, f));
      return route.fulfill({
        body: Buffer.from(body),
        contentType: "application/octet-stream",
      });
    }
    return route.fulfill({ status: 404, json: { detail: "not in this test" } });
  });
}

test.beforeEach(async ({ page }) => {
  await fakeFrames(page);
});

test("opens, plays, and is driven from the keyboard with polite announcements", async ({
  page,
}) => {
  await page.goto(`/dev/simulation?run=${RUN}`);
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(page.getByTestId("legend")).toContainText("T [K]");
  // it plays on its own (motion allowed) to the last frame
  await expect(page.getByTestId("frame-label")).toContainText(`${N}/${N}`, {
    timeout: 10_000,
  });
  const renderer = await page
    .locator("canvas[data-renderer]")
    .getAttribute("data-renderer");
  if (renderer === "cpu-reference")
    await expect(page.getByTestId("renderer-fallback")).toBeVisible();
  const region = page.getByTestId("simulation-canvas-region");
  await region.focus();
  await page.keyboard.press("Home");
  await expect(page.getByTestId("sim-announcer")).toHaveText(
    "Frame 1 of 12, step 0, t = 0 s",
  );
  await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("sim-announcer")).toHaveText(
    "Frame 2 of 12, step 100, t = 0.1 s",
  );
  // Night: three presses within 500 ms swap once
  await page.keyboard.press("n");
  await page.keyboard.press("n");
  await page.keyboard.press("n");
  await expect(page.getByRole("button", { name: "Night" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.getByTestId("sim-announcer")).toHaveText("Night view");
  await expect(page.getByTestId("sim-announcer")).toHaveAttribute(
    "aria-live",
    "polite",
  );
  // the compare divider moves with the arrow keys
  await page.getByLabel("Compare with field").selectOption("ux");
  const divider = page.getByTestId("compare-divider");
  await divider.focus();
  await page.keyboard.press("ArrowLeft");
  await expect(divider).toHaveAttribute("aria-valuenow", "156");
  // a click on a fluid cell places the probe, read out with units
  const box = await page.locator("canvas[data-renderer]").boundingBox();
  if (!box) throw new Error("no canvas");
  await page.mouse.click(box.x + box.width * 0.62, box.y + box.height * 0.5);
  await expect(page.getByTestId("probe-value")).toContainText("K");
});

test("reduced motion: opens paused on the steady frame and nothing moves", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(`/dev/simulation?run=${RUN}`);
  await expect(page.getByTestId("frame-label")).toContainText(`${N}/${N}`);
  await expect(page.getByRole("button", { name: "Play" })).toHaveAttribute(
    "aria-pressed",
    "false",
  );
  await page.getByRole("button", { name: "Tracers" }).click();
  const canvas = page.locator("canvas[data-renderer]");
  await page.waitForTimeout(500);
  const a = await canvas.screenshot();
  await page.waitForTimeout(700);
  expect(await canvas.screenshot()).toEqual(a);
});

for (const theme of ["dark", "light"])
  test(`the dialog has no serious accessibility violations (${theme} theme)`, async ({
    page,
  }) => {
    await page.goto(`/dev/simulation?run=${RUN}&theme=${theme}`);
    await expect(page.getByTestId("legend")).toBeVisible();
    const results = await new AxeBuilder({ page })
      .include('[role="dialog"]')
      .analyze();
    const serious = results.violations.filter(
      (v) => v.impact === "serious" || v.impact === "critical",
    );
    expect(
      serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`),
    ).toEqual([]);
  });

// Phase 2.0 M9 accessibility pass: every axe violation at WCAG 2.2 A/AA (not only serious ones), in both
// themes, with motion and with reduced motion; focus on opening and closing; keyboard-only operation.
const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

for (const theme of ["dark", "light"])
  for (const motion of ["no-preference", "reduce"] as const)
    test(`M9: no WCAG 2.2 AA violations at any impact (${theme} theme, motion ${motion})`, async ({
      page,
    }) => {
      await page.emulateMedia({ reducedMotion: motion });
      await page.goto(`/dev/simulation?run=${RUN}&theme=${theme}`);
      await expect(page.getByTestId("legend")).toBeVisible();
      await expect(page.getByTestId("frame-label")).toContainText(`${N}/${N}`, {
        timeout: 10_000,
      });
      // settled: the shown frame is loaded (a disabled button is dimmed, and axe would read it mid-change)
      await expect(
        page.getByRole("button", { name: "PNG · this view" }),
      ).toBeEnabled();
      await page.waitForLoadState("networkidle");
      const results = await new AxeBuilder({ page })
        .include('[role="dialog"]')
        .withTags(WCAG)
        .analyze();
      expect(
        results.violations.map(
          (v) =>
            `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target).join(" ")}`,
        ),
      ).toEqual([]);
    });

test("M9: focus moves into the window on open and back to the opener on close", async ({
  page,
}) => {
  await page.goto(`/dev/simulation?run=${RUN}`);
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  const opener = page.getByRole("button", { name: "Open simulation" });
  await opener.focus();
  await page.keyboard.press("Enter");
  await expect(dialog).toBeVisible();
  // focus is inside the dialog, and Tab keeps it there
  await expect
    .poll(() =>
      page.evaluate(() =>
        Boolean(document.activeElement?.closest('[role="dialog"]')),
      ),
    )
    .toBe(true);
  for (let i = 0; i < 40; i++) {
    await page.keyboard.press("Tab");
    expect(
      await page.evaluate(() =>
        Boolean(document.activeElement?.closest('[role="dialog"]')),
      ),
    ).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
});

test("M9: every control is reachable by Tab, with a visible focus indicator", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(`/dev/simulation?run=${RUN}`);
  await expect(page.getByTestId("legend")).toBeVisible();
  const seen = new Map<string, boolean>();
  for (let i = 0; i < 60; i++) {
    await page.keyboard.press("Tab");
    const info = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      if (!el || !el.closest('[role="dialog"]')) return null;
      const s = getComputedStyle(el);
      const ring =
        (s.outlineStyle !== "none" && Number.parseFloat(s.outlineWidth) > 0) ||
        s.boxShadow !== "none";
      const name =
        el.getAttribute("aria-label") ||
        el.getAttribute("data-testid") ||
        el.textContent?.trim().slice(0, 30) ||
        el.tagName;
      return { name: `${el.tagName}:${name}`, ring };
    });
    if (info) seen.set(info.name, info.ring);
  }
  const missing = [...seen].filter(([, ring]) => !ring).map(([n]) => n);
  expect(missing).toEqual([]);
  const names = [...seen.keys()].join(" | ");
  for (const control of ["Play", "Night", "Tracers"])
    expect(names).toContain(control);
});

test("without WebGL2 the CPU reference draws, and the window says so", async ({
  page,
}) => {
  // A browser (or a GPU blocklist) that gives no WebGL2 context.
  await page.addInitScript(() => {
    const get = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (
      this: HTMLCanvasElement,
      kind: string,
      ...rest: unknown[]
    ) {
      if (kind === "webgl2") return null;
      return (get as (...a: unknown[]) => unknown).call(this, kind, ...rest);
    } as typeof get;
  });
  await page.goto(`/dev/simulation?run=${RUN}`);
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.locator("canvas[data-renderer]")).toHaveAttribute(
    "data-renderer",
    "cpu-reference",
  );
  await expect(page.getByTestId("renderer-fallback")).toBeVisible();
  await expect(page.getByTestId("frame-label")).toContainText(`${N}/${N}`, {
    timeout: 10_000,
  });
  // The CPU path really drew: the canvas is not blank.
  const lit = await page.locator("canvas[data-renderer]").evaluate((c) => {
    const ctx = (c as HTMLCanvasElement).getContext("2d");
    if (!ctx) return 0;
    const d = ctx.getImageData(0, 0, (c as HTMLCanvasElement).width, (c as HTMLCanvasElement).height).data;
    const first = d.slice(0, 4).join();
    let other = 0;
    for (let i = 0; i < d.length; i += 4) if (`${d[i]},${d[i + 1]},${d[i + 2]},${d[i + 3]}` !== first) other++;
    return other;
  });
  expect(lit).toBeGreaterThan(0);
});
