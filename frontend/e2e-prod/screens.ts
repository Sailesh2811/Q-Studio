import { type Page, expect } from "@playwright/test";
import type { Screen } from "./crawl";

/**
 * The screens a person reaches on the production build, each with how to get there from a fresh page load
 * (signed in as one shared account, with one project, one workflow and one run). Used by the dead-control
 * matrix (dead-controls.spec.ts), the responsive check (responsive.spec.ts) and the browser runs.
 */

// One account for every screen (the e2e database is new each run; locally, a rerun reuses it).
const EMAIL = "matrix@test.invalid";
const PROJECT = "Matrix";
export async function signIn(page: Page) {
  await page.goto("/");
  // The start screen asks once whose projects the window shows; the local choice is kept in the browser.
  const choice = page.getByRole("button", { name: /^Continue on this computer/ });
  const home = page.getByRole("button", { name: /^New project/ });
  await expect(choice.or(home).first()).toBeVisible({ timeout: 20_000 });
  if (await choice.isVisible()) {
    await choice.click();
    await expect(home).toBeVisible({ timeout: 20_000 });
  }
}

export const shell = (page: Page) => page.getByRole("navigation", { name: "Studio sections" });
export const runBar = (page: Page) => page.getByRole("toolbar", { name: "Run" });
/** The Flow / Code switch (blocks have their own "Code" buttons on the canvas). */
const viewSwitch = (page: Page) => page.getByRole("group", { name: "Workflow view: Flow or Code" });

/** Open a run-bar view; on a narrow bar it is folded into "More run options". */
async function runBarView(page: Page, view: string) {
  const direct = runBar(page).getByRole("button", { name: view, exact: true });
  if (await direct.isVisible()) return direct.click();
  await runBar(page).getByRole("button", { name: "More run options" }).click();
  await page.getByRole("menuitem", { name: view, exact: true }).click();
}

/** The template's workflow is the open one. */
export const onGrover = (page: Page) =>
  runBar(page)
    .getByRole("button", { name: /^Grover Search/ })
    .first()
    .isVisible()
    .catch(() => false);
export const content = (page: Page) => page.locator('[data-studio-area="content"]');
export const sidebar = (page: Page) => page.locator('[data-studio-area="sidebar"]');

/** The project open with its workflow (from a fresh page load); made the first time (with one run). */
export async function workspace(page: Page) {
  await signIn(page);
  const recent = page.getByRole("navigation", { name: "Recent projects" }).getByRole("button", { name: new RegExp(`^${PROJECT}\\b`) });
  // The welcome screen lists recent projects once they load.
  await recent.waitFor({ timeout: 15_000 }).catch(() => undefined);
  if (await recent.isVisible()) await recent.click();
  else await makeProject(page);
  await expect(shell(page)).toBeVisible();
  // Always the template's workflow (clicks elsewhere make new ones and open them).
  if (!(await onGrover(page))) {
    await shell(page).getByRole("button", { name: "Project", exact: true }).click();
    await page
      .getByRole("region", { name: "Workflows" })
      .getByRole("button", { name: /^Grover Search\b/ })
      .first()
      .click();
  }
  await expect(runBar(page).getByRole("button", { name: /^Grover Search/ }).first()).toBeVisible({ timeout: 20_000 });
}

async function makeProject(page: Page) {
  await page.getByRole("button", { name: /^New project/ }).click();
  await page.getByLabel("Project name").fill(PROJECT);
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(shell(page)).toBeVisible();
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByRole("menuitem", { name: "From a template…" }).click();
  await page
    .getByRole("dialog")
    .locator("li", { has: page.getByRole("heading", { name: "Grover Search", exact: true }) })
    .getByRole("button", { name: /^Use template/ })
    .click();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
  // One run, so Results and History have something to show.
  await runBar(page).getByRole("button", { name: /^Run/ }).last().click();
  await expect(page.getByText("Done: Run succeeded").first()).toBeVisible({ timeout: 120_000 });
}

async function page_(page: Page, rail: string, ready: RegExp | string) {
  await workspace(page);
  await shell(page).getByRole("button", { name: rail, exact: true }).click();
  await expect(content(page).getByText(ready).first()).toBeVisible({ timeout: 20_000 });
}

async function accountItem(page: Page, item: string) {
  await workspace(page);
  await page.getByRole("button", { name: EMAIL }).click();
  await page.getByRole("menuitem", { name: item }).click();
}

const visible = (l: ReturnType<Page["locator"]>) => l.first().isVisible();

export const SCREENS: Screen[] = [
  {
    name: "Sign-in",
    fresh: true,
    setup: async (page) => {
      await page.goto("/");
      await page.evaluate(() => localStorage.clear());
      await page.goto("/");
      await expect(page.getByLabel("Email")).toBeVisible();
    },
    ready: async (page) => visible(page.getByLabel("Email")),
    scope: (page) => page.locator("main"),
  },
  {
    name: "Welcome",
    setup: signIn,
    ready: async (page) => visible(page.getByRole("button", { name: /create new project/i })),
    scope: (page) => page.locator("main"),
    exclude: [{ match: /in a new project$/, why: "creates a project per example; one checked by hand and by a11y.spec.ts" }],
  },
  {
    name: "Create project",
    setup: async (page) => {
      await signIn(page);
      await page.getByRole("button", { name: /^New project/ }).click();
      await expect(page.getByLabel("Project name")).toBeVisible();
    },
    ready: async (page) => visible(page.getByLabel("Project name")),
    scope: (page) => page.locator("main"),
  },
  {
    name: "Workspace chrome (top bar, rail, status bar, tabs)",
    setup: workspace,
    ready: onGrover,
    scope: (page) => page.locator('header, nav[aria-label="Studio sections"], footer, nav[aria-label="Open files"]'),
  },
  {
    name: "Project panel",
    setup: async (page) => {
      await workspace(page);
      await shell(page).getByRole("button", { name: "Project", exact: true }).click();
      await expect(page.getByRole("region", { name: "Project" })).toBeVisible();
    },
    ready: async (page) => visible(page.getByRole("region", { name: "Project" })),
    scope: sidebar,
  },
  ...["Components", "Files", "Datasets"].map(
    (panel): Screen => ({
      name: `${panel} panel`,
      setup: async (page) => {
        await workspace(page);
        await shell(page).getByRole("button", { name: panel, exact: true }).click();
        await expect(sidebar(page)).toBeVisible();
      },
      ready: async (page) => visible(sidebar(page)),
      scope: sidebar,
    }),
  ),
  {
    name: "Editor, Flow view and run bar",
    setup: async (page) => {
      await workspace(page);
      await viewSwitch(page).getByRole("button", { name: "Flow", exact: true }).click();
      await expect(page.locator(".react-flow__node").first()).toBeVisible();
    },
    ready: async (page) => (await onGrover(page)) && visible(page.locator(".react-flow__node")),
    scope: content,
    exclude: [{ match: /^Close /, why: "closes the tab under test (checked in the chrome screen)" }],
  },
  {
    name: "Editor, Code view",
    setup: async (page) => {
      await workspace(page);
      await viewSwitch(page).getByRole("button", { name: "Code", exact: true }).click();
      await expect(page.locator(".cm-editor").first()).toBeVisible({ timeout: 20_000 });
    },
    ready: async (page) => (await onGrover(page)) && visible(page.locator(".cm-editor")),
    // The command palette and the node picker list every node: two "Add node …" are clicked, not ~100.
    families: [/^Add node /, /^Insert /],
    scope: content,
    exclude: [{ match: /^Close /, why: "closes the tab under test (checked in the chrome screen)" }],
  },
  {
    name: "Results",
    setup: async (page) => {
      await workspace(page);
      await viewSwitch(page).getByRole("button", { name: "Flow", exact: true }).click();
      await runBarView(page, "Results");
    },
    ready: onGrover,
    scope: content,
    exclude: [{ match: /^Close /, why: "closes the tab under test" }],
  },
  {
    name: "History",
    setup: async (page) => {
      await workspace(page);
      await viewSwitch(page).getByRole("button", { name: "Flow", exact: true }).click();
      await runBarView(page, "History");
    },
    ready: onGrover,
    scope: content,
    exclude: [{ match: /^Close /, why: "closes the tab under test" }],
  },
  {
    name: "Marketplace",
    setup: (page) => page_(page, "Marketplace", /\d+ datasets?/),
    ready: async (page) => visible(content(page).getByText(/\d+ datasets?/)),
    scope: content,
    exclude: [{ match: /^Close /, why: "closes the tab under test" }],
  },
  {
    name: "Artifacts",
    setup: (page) => page_(page, "Artifacts", /artifact/i),
    ready: async (page) => visible(content(page)),
    scope: content,
    exclude: [{ match: /^Close /, why: "closes the tab under test" }],
  },
  {
    name: "Batteries",
    setup: async (page) => {
      await accountItem(page, "Batteries and usage");
      await expect(content(page).getByRole("heading").first()).toBeVisible();
    },
    ready: async (page) => visible(content(page)),
    scope: content,
    exclude: [{ match: /^Close /, why: "closes the tab under test" }],
  },
  {
    name: "Plans and perks",
    setup: async (page) => {
      await accountItem(page, "Plans and perks");
      await expect(content(page).getByRole("heading").first()).toBeVisible();
    },
    ready: async (page) => visible(content(page)),
    scope: content,
    exclude: [{ match: /^Close /, why: "closes the tab under test" }],
  },
];
