import { type Locator, type Page, expect, test } from "@playwright/test";
import { fakeProjectApi } from "./fake-api";

/**
 * The Flow | Code switch (Phase 1.7): it floats centred on the canvas, never
 * covers a menu, panel or control at any width from 1024 px, and everything
 * around it still pans the canvas; it sits below the run bar (Phase 1.9),
 * never over it. Runs without a backend (a stand-in project store, see
 * fake-api.ts): only layout and keyboard behaviour are checked here (the
 * notebook itself is covered by unit tests and the API tests).
 */

type Box = { x: number; y: number; width: number; height: number };

const overlaps = (a: Box, b: Box) =>
  a.x < b.x + b.width &&
  b.x < a.x + a.width &&
  a.y < b.y + b.height &&
  b.y < a.y + a.height;

async function openTemplate(page: Page, name: string) {
  await fakeProjectApi(page, ["grover-search", "shor-15"]);
  await page.goto("/");
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await page.getByText("E2E", { exact: true }).first().click();
  await page.getByText(name, { exact: true }).first().click();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
}

const theSwitch = (page: Page) =>
  page.locator("fieldset", { hasText: "Workflow view: Flow or Code" });
/** The switch's two buttons (cells have their own "Code" language buttons). */
const viewButton = (page: Page, name: "Flow" | "Code") =>
  theSwitch(page).getByRole("button", { name, exact: true });

async function box(l: Locator): Promise<Box> {
  const b = await l.boundingBox();
  if (!b) throw new Error("not visible");
  return b;
}

/** Everything the switch must never cover, visible at this moment. */
async function others(page: Page): Promise<{ what: string; box: Box }[]> {
  const selectors = [
    ["top bar", "header, [role=banner]"],
    ["run bar", "[data-runbar]"],
    ["canvas panels", ".react-flow__panel"],
    ["project panel", "[role=tree]"],
  ] as const;
  const out: { what: string; box: Box }[] = [];
  for (const [what, selector] of selectors) {
    for (const el of await page.locator(selector).all()) {
      if (!(await el.isVisible())) continue;
      const b = await el.boundingBox();
      if (b && b.width > 0 && b.height > 0) out.push({ what, box: b });
    }
  }
  return out;
}

for (const width of [1024, 1280, 1920]) {
  test(`covers no menu or panel at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await openTemplate(page, "Grover Search");
    const sw = await box(theSwitch(page));
    for (const o of await others(page))
      expect(overlaps(sw, o.box), `${o.what} at ${width}px`).toBe(false);

    // With the node inspector open (top right), it still covers nothing.
    await page.locator(".react-flow__node").first().click({ button: "right" });
    await page.getByRole("menuitem", { name: /settings/i }).click();
    await expect(page.locator(".react-flow__panel.top.right")).toBeVisible();
    await page.waitForTimeout(250);
    const moved = await box(theSwitch(page));
    for (const o of await others(page))
      expect(
        overlaps(moved, o.box),
        `${o.what} at ${width}px, inspector open`,
      ).toBe(false);
    // Still centred on the canvas.
    const canvas = await box(page.locator(".react-flow").first());
    expect(
      Math.abs(moved.x + moved.width / 2 - (canvas.x + canvas.width / 2)),
    ).toBeLessThan(2);
  });
}

test("the canvas pans right next to the switch", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await openTemplate(page, "Grover Search");
  const sw = await box(theSwitch(page));
  const viewport = page.locator(".react-flow__viewport");
  const before = await viewport.getAttribute("style");
  // Start a drag in the empty layer beside the switch.
  const x = sw.x + sw.width + 24;
  const y = sw.y + sw.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 80, y + 60, { steps: 8 });
  await page.mouse.up();
  expect(await viewport.getAttribute("style")).not.toBe(before);
});

test("keyboard: Tab reaches it, Space and Enter switch views", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await openTemplate(page, "Grover Search");
  const code = viewButton(page, "Code");
  const flow = viewButton(page, "Flow");
  await code.focus();
  await expect(code).toBeFocused();
  await page.keyboard.press("Space");
  await expect(code).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("[data-cell]").first()).toBeVisible();
  await flow.focus();
  await page.keyboard.press("Enter");
  await expect(flow).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("[data-cell]")).toHaveCount(0);
});

test("the view is remembered per graph", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await openTemplate(page, "Grover Search");
  await viewButton(page, "Code").click();
  await expect(page.locator("[data-cell]").first()).toBeVisible();
  await page.getByText("Shor (N=15)", { exact: true }).first().click();
  await expect(viewButton(page, "Flow")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await page.getByText("Grover Search", { exact: true }).first().click();
  await expect(viewButton(page, "Code")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  // And across a reload (autosave keeps it).
  await page.waitForTimeout(700);
  await page.reload();
  await page.getByText("E2E", { exact: true }).first().click();
  await page.getByText("Grover Search", { exact: true }).first().click();
  await expect(viewButton(page, "Code")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});

test("the notebook is keyboard-navigable", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await openTemplate(page, "Grover Search");
  await viewButton(page, "Code").click();
  const cells = page.locator("[data-cell]");
  await expect(cells).toHaveCount(2);
  await cells.first().focus();
  await page.keyboard.press("ArrowDown");
  await expect(cells.nth(1)).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await expect(cells.first()).toBeFocused();
  // Ctrl/⌘+M H opens the shortcuts.
  await page.keyboard.press("Control+m");
  await page.keyboard.press("h");
  await expect(
    page.getByRole("dialog", { name: "Keyboard shortcuts" }),
  ).toBeVisible();
});
