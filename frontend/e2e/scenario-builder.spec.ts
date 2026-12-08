import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

/**
 * The scenario builder (Phase 2.0 M6) against a stand-in multiphysics API (no
 * backend): keyboard placement with polite announcements, undo/redo, the
 * geometry checks with their fixes, a server guard refusal, templates, and
 * the page's accessibility (axe).
 */

const CATALOG = {
  modules: ["flow", "thermal_flow", "species"],
  node_of: {
    flow: "lbm_flow",
    thermal_flow: "lbm_thermal_flow",
    species: "lbm_species",
  },
  block_types: {
    flow: ["solid", "inlet", "outlet", "moving_wall"],
    thermal_flow: ["solid", "heater", "cooler"],
    species: ["solid", "inlet", "outlet", "moving_wall", "emitter"],
  },
  block_properties: {
    solid: [],
    inlet: [
      {
        name: "velocity",
        kind: "velocity",
        unit: "m/s",
        units: ["m/s", "cm/s", "mm/s"],
      },
      { name: "direction", kind: "choice", options: ["+x", "-x", "+y", "-y"] },
      { name: "profile", kind: "choice", options: ["uniform", "parabolic"] },
    ],
    outlet: [],
    moving_wall: [],
    heater: [],
    cooler: [],
    emitter: [],
  },
  parameters: {
    flow: [
      { name: "Re", kind: "number" },
      { name: "max_steps", kind: "integer" },
    ],
    thermal_flow: [],
    species: [],
  },
  limits: {
    max_grid_cells: 262144,
    max_steps: 5000000,
    max_frames: 1000,
    grid: { min: 8, max: 1024 },
  },
  capabilities: { supported: {}, not_supported: [] },
};

const row = (s: string) => s;
const CHANNEL = {
  module: "flow",
  grid: { nx: 16, ny: 10, length: { value: 0.1, unit: "m" } },
  map: {
    legend: {
      "#": { type: "solid" },
      I: {
        type: "inlet",
        velocity: { value: 0.01, unit: "m/s" },
        direction: "+x",
        profile: "parabolic",
      },
      O: { type: "outlet" },
    },
    rows: [
      row("################"),
      ...Array.from({ length: 8 }, () => row("I..............O")),
      row("################"),
    ],
  },
  parameters: { Re: 20, max_steps: 1000 },
};

async function fakeApi(page: Page) {
  await page.route("**/v1/multiphysics/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/catalog")) return route.fulfill({ json: CATALOG });
    if (path.endsWith("/templates"))
      return route.fulfill({
        json: {
          templates: [
            {
              id: "channel",
              title: "Channel flow",
              statement: "",
              module: "flow",
              status: "experimental",
              scenario: CHANNEL,
            },
          ],
        },
      });
    if (path.endsWith("/validate")) {
      const { scenario } = route.request().postDataJSON() as {
        scenario: { parameters?: { Re?: number } };
      };
      const re = Number(scenario.parameters?.Re ?? 0);
      const refused = re > 1000;
      return route.fulfill({
        json: {
          valid: !refused,
          module: "flow",
          errors: refused
            ? [
                {
                  code: "guard_refused",
                  path: "guards.reynolds_supported",
                  guard: "reynolds_supported",
                  message: `Re = ${re} is not supported: only laminar flow up to Re = 1000 is.`,
                  fix: "lower Re to 1000 or below",
                },
              ]
            : [],
          warnings: [],
          guards: [
            {
              name: "mach",
              level: "ok",
              value: 0.087,
              limit: "<= 0.1",
              source: "chosen",
              reason: "",
              fix: "",
            },
          ],
          mapping: {
            rows: [
              {
                symbol: "tau",
                value: 0.56,
                unit: null,
                relation: "tau = 3 nu + 1/2",
                source: "L1",
              },
            ],
          },
          fields: [{ name: "ux", unit: "m/s" }],
          sha256: "x",
          node: "lbm_flow",
        },
      });
    }
    return route.fulfill({ status: 404, json: { detail: "not in this test" } });
  });
}

test.beforeEach(async ({ page }) => {
  await fakeApi(page);
});

const said = (page: Page) => page.getByTestId("builder-announcer");

test("builds from the keyboard with polite announcements, undo and redo", async ({
  page,
}) => {
  await page.goto("/dev/scenario?module=flow");
  const grid = page.getByTestId("scenario-grid");
  await grid.focus();
  await page.keyboard.press("2");
  await expect(said(page)).toContainText("Inlet selected");
  await page.keyboard.press("ArrowUp");
  await expect(said(page)).toHaveText("Column 0, row 1: wall (block #)");
  await page.keyboard.press("Enter");
  await expect(said(page)).toHaveText("Inlet placed at column 0, row 1");
  await expect(page.getByTestId("verdict")).toContainText("Refused");
  await expect(page.getByTestId("problems")).toContainText(
    "an inlet needs at least one outlet",
  );
  await expect(page.getByTestId("problems")).toContainText(
    "Fix: add an outlet block on another edge",
  );
  await page.keyboard.press("Control+z");
  await expect(said(page)).toHaveText("Undone");
  await page.keyboard.press("Control+y");
  await expect(said(page)).toHaveText("Redone");
  await page.keyboard.press("Delete");
  await expect(said(page)).toHaveText("Erased column 0, row 1");
  await expect(page.getByTestId("problems")).toContainText(
    "left edge has cells in no block",
  );
});

test("a template validates; a guard refusal shows its reason and fix", async ({
  page,
}) => {
  await page.goto("/dev/scenario?module=flow");
  await page.getByLabel("Start from a template").selectOption("channel");
  await expect(said(page)).toContainText("Template Channel flow loaded");
  await expect(page.getByTestId("verdict")).toContainText(
    "Valid: every guard passed",
    { timeout: 10_000 },
  );
  await expect(page.getByTestId("mapping")).toContainText("tau = 0.56");
  const re = page.locator("#param-Re");
  await re.fill("5000");
  await re.press("Enter");
  await expect(page.getByTestId("problems")).toContainText(
    "reynolds_supported: Re = 5000 is not supported",
    { timeout: 10_000 },
  );
  await expect(page.getByTestId("problems")).toContainText(
    "Fix: lower Re to 1000 or below",
  );
});

test("has no accessibility violations (axe)", async ({ page }) => {
  await page.goto("/dev/scenario?module=flow");
  await expect(page.getByTestId("scenario-builder")).toBeVisible();
  const results = await new AxeBuilder({ page })
    .include('[data-testid="scenario-builder"]')
    .analyze();
  expect(results.violations.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual(
    [],
  );
});

// Phase 2.0 M9 accessibility pass: WCAG 2.2 A/AA at any impact, both themes, with the problem list showing.
for (const theme of ["dark", "light"])
  test(`M9: no WCAG 2.2 AA violations at any impact (${theme} theme, with problems listed)`, async ({
    page,
  }) => {
    await page.goto(`/dev/scenario?module=flow&theme=${theme}`);
    await expect(page.getByTestId("scenario-builder")).toBeVisible();
    const grid = page.getByTestId("scenario-grid");
    await grid.focus();
    await page.keyboard.press("2");
    await page.keyboard.press("ArrowUp");
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("problems")).toContainText("Fix:");
    const results = await new AxeBuilder({ page })
      .include('[data-testid="scenario-builder"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(
      results.violations.map(
        (v) =>
          `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target).join(" ")}`,
      ),
    ).toEqual([]);
  });

test("M9: the builder works from the keyboard alone, with a visible focus indicator", async ({
  page,
}) => {
  await page.goto("/dev/scenario?module=flow");
  await expect(page.getByTestId("scenario-builder")).toBeVisible();
  const seen = new Map<string, boolean>();
  for (let i = 0; i < 80; i++) {
    await page.keyboard.press("Tab");
    const info = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      if (!el || !el.closest('[data-testid="scenario-builder"]')) return null;
      const s = getComputedStyle(el);
      const ring =
        (s.outlineStyle !== "none" && Number.parseFloat(s.outlineWidth) > 0) ||
        s.boxShadow !== "none";
      const name =
        el.getAttribute("aria-label") ||
        el.id ||
        el.getAttribute("data-testid") ||
        el.textContent?.trim().slice(0, 30) ||
        el.tagName;
      return { name: `${el.tagName}:${name}`, ring };
    });
    if (info) seen.set(info.name, info.ring);
  }
  const missing = [...seen].filter(([, ring]) => !ring).map(([n]) => n);
  expect(missing).toEqual([]);
  expect([...seen.keys()].join(" | ")).toContain("Scenario grid");
});
