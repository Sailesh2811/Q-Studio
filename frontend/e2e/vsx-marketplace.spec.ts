import { type Page, expect, test } from "@playwright/test";
import { fakeProjectApi, fakeVsxApi } from "./fake-api";

/**
 * The VS Code extension marketplace (Extensions -> Marketplace): search -> details -> install (consent) ->
 * Installed -> disable -> uninstall, against the contract-shaped fixture in fake-api.ts (no backend).
 */

async function openMarketplace(page: Page) {
  await fakeProjectApi(page, ["grover-search"]);
  const fixture = await fakeVsxApi(page, {
    permissions: ["network", "workspace.write"],
  });
  await page.goto("/");
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await page.getByText("E2E", { exact: true }).first().click();
  await page.getByRole("button", { name: "Extensions", exact: true }).click();
  await page
    .locator('[data-studio-area="sidebar"]')
    .getByRole("button", { name: "Marketplace (VS Code)" })
    .click();
  await expect(
    page.getByRole("region", { name: "VS Code extension marketplace" }),
  ).toBeVisible();
  return fixture;
}

test("search, details, install, installed, disable, uninstall", async ({
  page,
}) => {
  const fixture = await openMarketplace(page);
  const market = page.getByRole("region", {
    name: "VS Code extension marketplace",
  });

  // search from the single query box
  await market.getByRole("searchbox").fill("lint");
  await expect(market.getByText("1 extension found, showing 1")).toBeVisible();
  const card = market
    .getByRole("listitem")
    .filter({ hasText: "Fixture Lint Helper" });
  await expect(card).toBeVisible();
  await expect(market.getByText("Fixture Base")).toHaveCount(0);

  // details: README is rendered without the script and without the http image
  await card
    .getByRole("button", { name: "Open details of Fixture Lint Helper" })
    .click();
  const article = page.getByRole("article");
  await expect(
    article.getByRole("heading", { name: "Fixture Lint Helper", level: 2 }),
  ).toBeVisible();
  await expect(
    article.getByText("This README is a test fixture."),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => (window as unknown as { __xss?: number }).__xss,
    ),
  ).toBeUndefined();
  await expect(article.locator("img[src^='http://']")).toHaveCount(0);
  await article.getByRole("tab", { name: "Compatibility" }).click();
  await expect(
    article.getByText(
      /Contributed but not displayed by this Studio version: 1 item/,
    ),
  ).toBeVisible();

  // install through the consent dialog
  await article.getByRole("button", { name: "Install", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Network access")).toBeVisible();
  await expect(dialog.getByText("Change files in the workspace")).toBeVisible();
  await expect(dialog.getByText(/Unsigned third-party package/)).toBeVisible();
  const go = dialog.getByRole("button", { name: "Install", exact: true });
  await expect(go).toBeDisabled();
  await dialog.getByRole("checkbox").check();
  await go.click();
  await expect(
    dialog.getByRole("list", { name: "Installation steps" }),
  ).toContainText("sha256");
  await expect(
    dialog.getByText(/Installed fixture.lint-helper 2.1.0/),
  ).toBeVisible();
  expect(fixture.installs).toEqual([
    {
      id: "fixture.lint-helper",
      granted: ["network", "workspace.write"],
      allowUnsigned: true,
    },
  ]);
  await dialog.getByRole("button", { name: "Done" }).click();

  // Installed tab lists it
  await article.getByRole("button", { name: "Back to the list" }).click();
  await market.getByRole("tab", { name: /^Installed/ }).click();
  const installed = market
    .getByRole("listitem")
    .filter({ hasText: "Fixture Lint Helper" });
  await expect(installed).toBeVisible();

  // disable moves it to Disabled
  await installed
    .getByRole("button", { name: "Disable Fixture Lint Helper" })
    .click();
  await expect(
    installed.getByRole("button", { name: "Enable Fixture Lint Helper" }),
  ).toBeVisible();
  await market.getByRole("tab", { name: /^Disabled/ }).click();
  const disabled = market
    .getByRole("listitem")
    .filter({ hasText: "Fixture Lint Helper" });
  await expect(disabled).toBeVisible();

  // uninstall removes it
  await disabled
    .getByRole("button", { name: "Uninstall Fixture Lint Helper" })
    .click();
  await expect(market.getByText("No extension is disabled.")).toBeVisible();
  await market.getByRole("tab", { name: /^Installed/ }).click();
  await expect(
    market.getByText(/No installed extension matches these filters/),
  ).toBeVisible();
  await market.getByRole("searchbox").fill("");
  await expect(market.getByText(/No extensions are installed yet/)).toBeVisible();
});

test("uninstalling an extension others need shows the dependents and a forced option", async ({
  page,
}) => {
  await openMarketplace(page);
  const market = page.getByRole("region", {
    name: "VS Code extension marketplace",
  });
  await market.getByRole("searchbox").fill("fixture addon");
  await market.getByRole("button", { name: "Install Fixture Addon" }).click(); // installs fixture.base too
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByRole("list", { name: "Also installed" }),
  ).toContainText("fixture.base");
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Install", exact: true }).click();
  await dialog.getByRole("button", { name: "Done" }).click();

  await market.getByRole("searchbox").fill("");
  await market.getByRole("tab", { name: /^Installed/ }).click();
  await market.getByRole("button", { name: "Uninstall Fixture Base" }).click();
  const conflict = page.getByRole("dialog");
  await expect(
    conflict.getByRole("list", { name: "Extensions that depend on it" }),
  ).toContainText("fixture.addon");
  await expect(conflict.getByRole("note")).toContainText("stop working");
  await conflict.getByRole("button", { name: "Uninstall anyway" }).click();
  await expect(
    market.getByRole("listitem").filter({ hasText: "Fixture Base" }),
  ).toHaveCount(0);
});
