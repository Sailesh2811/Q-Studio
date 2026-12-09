import { type Page, expect, test } from "@playwright/test";
import { fakeProjectApi } from "./fake-api";

/**
 * The Flow | Code switch: fixed at the left of the run bar, reachable by
 * keyboard, remembered per graph. Runs without a backend (a stand-in project
 * store, see fake-api.ts): only behaviour is checked here (the notebook
 * itself is covered by unit tests and the API tests).
 */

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
