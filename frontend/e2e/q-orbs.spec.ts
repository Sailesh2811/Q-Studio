import { mkdirSync, writeFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { ORB_SIZES, ORB_STATES } from "@qstudio/q-orbs";

// The clock is frozen (?t=), so every frame is deterministic.
const FROZEN = "/dev/q-orbs?t=2600";

for (const theme of ["dark", "light"] as const) {
  test(`every state at every size, ${theme} theme`, async ({ page }) => {
    await page.goto(FROZEN);
    const section = page.getByTestId(`theme-${theme}`);
    for (const state of ORB_STATES)
      for (const size of ORB_SIZES)
        await expect(
          section.getByTestId(`orb-${state}-${size}`),
        ).toHaveScreenshot(`${theme}-${state}-${size}.png`);
  });
}

test("reduced motion shows still frames that do not move", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/dev/q-orbs");
  const orb = page.getByTestId("reduced").getByTestId("orb-superposing-64");
  const a = await orb.screenshot();
  await page.waitForTimeout(700);
  expect(await orb.screenshot()).toEqual(a);
  for (const state of ORB_STATES)
    await expect(
      page.getByTestId("reduced").getByTestId(`orb-${state}-40`),
    ).toHaveScreenshot(`reduced-${state}-40.png`);
});

test("outcomes are a final frame plus a text label", async ({ page }) => {
  await page.goto(FROZEN);
  for (const [outcome, text] of [
    ["success", "Done"],
    ["failure", "Failed"],
    ["warning", "Finished with warnings"],
  ] as const) {
    const el = page.getByTestId(`outcome-${outcome}`);
    await expect(el).toContainText(text);
    await expect(el.getByRole("img")).toHaveAttribute("aria-label", text);
    await expect(el).toHaveScreenshot(`outcome-${outcome}.png`);
  }
});

test("orbs are accessible images with a per-state label", async ({ page }) => {
  await page.goto(FROZEN);
  await expect(
    page
      .getByTestId("theme-dark")
      .getByTestId("orb-compiling-40")
      .getByRole("img"),
  ).toHaveAttribute("aria-label", "Compiling circuit…");
});

test("50 orbs keep 60 fps with under 0.5 ms of drawing per orb per frame", async ({
  page,
  browserName,
}) => {
  test.skip(browserName !== "chromium", "measured in Chromium");
  await page.goto("/dev/q-orbs?bench=50");
  await expect(page.getByTestId("bench")).not.toHaveText("measuring…", {
    timeout: 20_000,
  });
  const r = (await page.evaluate(
    () => (window as unknown as { __bench: Record<string, number> }).__bench,
  )) as {
    fps_p50: number;
    draw_ms_per_orb_frame: number;
  };
  mkdirSync("../bench/q-orbs", { recursive: true });
  writeFileSync(
    "../bench/q-orbs/results.json",
    `${JSON.stringify({ when: new Date().toISOString(), browser: browserName, ...r }, null, 1)}\n`,
  );
  expect(r.draw_ms_per_orb_frame).toBeLessThan(0.5);
  expect(r.fps_p50).toBeGreaterThan(57);
});
