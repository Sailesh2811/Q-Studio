import { type Page, expect, test } from "@playwright/test";
import { api, freshProject, useTemplate } from "./helpers";

/**
 * The run options wherever they are reached: folded into the run bar's "…"
 * at narrow widths, a blocked run's "Choose another backend", a hardware
 * backend without the organisation's own key (not configured, not
 * selectable), and the project Trash.
 */

const runBar = (page: Page) => page.getByRole("toolbar", { name: "Run" });

async function openRunView(page: Page) {
  await page.locator('[data-control="runbar.view"]').click();
  await page.locator('[data-control="runbar.view.run"]').click();
  await expect(page.locator('[data-control="run.backend"]')).toBeVisible();
}

test("at a narrow width, the folded fidelity target opens the Run view at its input", async ({
  page,
}) => {
  await page.setViewportSize({ width: 960, height: 800 });
  await freshProject(page, `Narrow ${Date.now()}`);
  await useTemplate(page, "Grover Search");
  // The secondary items fold; the fidelity target is one of them.
  await expect(
    runBar(page).locator('[data-control="runbar.fidelity"]'),
  ).toHaveCount(0);
  await page.locator('[data-control="runbar.overflow"]').click();
  await page.locator('[data-control="runbar.overflow.fidelity"]').click();
  const input = page.locator('[data-control="run.fidelity"]');
  await expect(input).toBeFocused();
  await input.fill("0.9");
  await input.press("Enter");
  // The same setting the bar's Run uses: the folded item now shows it.
  await page.locator('[data-control="runbar.overflow"]').click();
  await expect(
    page.locator('[data-control="runbar.overflow.fidelity"]'),
  ).toContainText("0.9");
  await page.keyboard.press("Escape");
  await page.locator('[data-control="runbar.overflow"]').click();
  await page.locator('[data-control="runbar.overflow.compiler"]').click();
  await expect(page.locator('[data-control="run.compiler"]')).toBeFocused();
});

test("a blocked run's Choose another backend goes to the backend picker", async ({
  page,
}) => {
  await freshProject(page, `Blocked ${Date.now()}`);
  await useTemplate(page, "Grover Search");
  await openRunView(page);
  // PennyLane runs circuits as built: a fidelity target cannot be compared there.
  await page
    .locator('[data-control="run.backend"]')
    .selectOption("pennylane_default");
  const fidelity = page.locator('[data-control="run.fidelity"]');
  await fidelity.fill("0.9");
  await fidelity.press("Enter");
  await page.locator('[data-control="runbar.run"]').click();
  const option = page.locator('[data-control="checks.option.change_backend"]');
  await expect(option).toBeVisible({ timeout: 60_000 });
  await option.click();
  await expect(page.locator('[data-control="run.backend"]')).toBeFocused();
  const list = await api<{ status: string }[] | { runs: { status: string }[] }>(
    page,
    "GET",
    "/runs?limit=1",
  );
  expect((Array.isArray(list) ? list : list.runs)[0]?.status).toBe("blocked");
});

/**
 * Real hardware runs on the organisation's own provider key (bring your own key, Phase 2.5 M3): with no key
 * stored, IBM is listed but "not configured" and cannot be chosen for a run, and the Run view says where the
 * key goes.
 */
test("a hardware backend without the organisation's key is listed as not configured and cannot be chosen", async ({
  page,
}) => {
  await freshProject(page, `Byok ${Date.now()}`);
  await useTemplate(page, "Grover Search");
  await openRunView(page);
  const picker = page.locator('[data-control="run.backend"]');
  const ibm = picker.locator("option", {
    hasText: "ibm_runtime (not configured)",
  });
  await expect(ibm).toHaveCount(1);
  expect(await ibm.evaluate((o) => (o as HTMLOptionElement).disabled)).toBe(
    true,
  );
  // A disabled option cannot be picked in the browser's list; the run keeps its simulator.
  await expect(picker).not.toHaveValue("ibm_runtime");
  await expect(
    page
      .getByRole("region", { name: "Real quantum computers" })
      .getByText(/credentials \(ibm_runtime\) in Secrets/),
  ).toBeVisible();
});

test("a deleted project comes back from the Trash", async ({ page }) => {
  const name = `Trash ${Date.now()}`;
  await freshProject(page, name);
  await page.locator(`header button[title="${name}"]`).click();
  await page.getByRole("menuitem", { name: "Delete project…" }).click();
  await page.getByLabel("Project name to confirm").fill(name);
  await page.getByRole("button", { name: "Delete project" }).click();
  await expect
    .poll(
      async () => (await api<unknown[]>(page, "GET", "/v1/projects")).length,
    )
    .toBe(0);
  await page.locator('[data-control="welcome-trash"]').click();
  const dialog = page.getByRole("dialog", { name: "Deleted projects" });
  await expect(dialog.getByText(name)).toBeVisible();
  await dialog.locator('[data-control="project-trash.restore"]').click();
  await expect(dialog.getByText("The Trash is empty.")).toBeVisible();
  const projects = await api<{ name: string }[]>(page, "GET", "/v1/projects");
  expect(projects.map((p) => p.name)).toEqual([name]);
});

test("a listing gets a new version with a changelog from its page", async ({
  page,
}) => {
  await freshProject(page, `Market ${Date.now()}`);
  // A dataset of this account's (the Iris sample, imported), published through the API.
  const ds = await api<{ id: string }>(
    page,
    "POST",
    "/v1/datasets/samples/iris",
  );
  const listing = await api<{ id: string; title: string }>(
    page,
    "POST",
    "/v1/marketplace",
    {
      dataset_id: ds.id,
      version: 1,
      visibility: "private",
      title: `My iris ${Date.now()}`,
      summary: "Iris, published by a test.",
      intended_use: "Tests.",
      limitations: "Three species only.",
      provenance: "The Iris sample.",
      license_spdx: "CC-BY-4.0",
      task: "classification",
    },
  );
  await page.getByRole("button", { name: "Marketplace", exact: true }).click();
  await page.getByLabel("Search datasets").fill(listing.title);
  await page.getByText(listing.title).first().click();
  await page.locator('[data-control="market-new-version"]').click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByText(`New version of ${listing.title}`),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "Next" }).click();
  // The card is prefilled; a new version needs a changelog.
  await expect(dialog.getByRole("button", { name: "Next" })).toBeDisabled();
  await dialog
    .locator('[data-control="market-changelog"]')
    .fill("Same rows; clearer limitations.");
  await dialog.getByRole("button", { name: "Next" }).click();
  await dialog.getByRole("button", { name: "Next" }).click();
  await dialog.locator('[data-control="market-publish-confirm"]').click();
  await expect(dialog).toBeHidden();
  const detail = await api<{
    versions: { version: number; changelog: string }[];
  }>(page, "GET", `/v1/marketplace/${listing.id}`);
  expect(detail.versions.map((v) => v.version).sort()).toEqual([1, 2]);
  expect(detail.versions.find((v) => v.version === 2)?.changelog).toBe(
    "Same rows; clearer limitations.",
  );
});
