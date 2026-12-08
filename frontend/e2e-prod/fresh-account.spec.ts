import { expect, test } from "@playwright/test";
import { freshProject } from "./helpers";

/**
 * A brand-new account on the production stack sees no demo content: the
 * project starts empty, the only datasets on offer are the curated catalog,
 * there are no artifacts, nothing says "example", and nothing logs an error.
 */
test("a fresh account starts empty, with only the curated catalog", async ({
  page,
}) => {
  const errors = await freshProject(page);

  await expect(page.getByText("No workflows yet.")).toBeVisible();
  await expect(page.getByRole("region", { name: "Workflows" })).toHaveCount(0);

  await page.getByRole("button", { name: "Datasets", exact: true }).click();
  await expect(page.getByText(/No datasets yet/)).toBeVisible();

  await page.getByRole("button", { name: "Marketplace", exact: true }).click();
  await page.getByLabel("Layout").getByRole("button", { name: "List" }).click();
  await expect(page.getByText(/\d+ datasets?/)).toBeVisible();
  const publishers = await page
    .getByRole("button", { name: /, Qaulium Studio \(curated\)|, / })
    .evaluateAll((els) => els.map((e) => e.getAttribute("aria-label") ?? ""));
  const listed = publishers.filter((l) => l.includes(":"));
  expect(listed.length).toBeGreaterThan(0);
  for (const l of listed) expect(l).toContain("Qaulium Studio (curated)");

  await page.getByRole("button", { name: "Artifacts", exact: true }).click();
  await expect(page.getByText(/No artifacts/i).first()).toBeVisible();

  const text = await page.evaluate(() => document.body.innerText);
  expect(text).not.toMatch(/\bexamples?\b/i);
  expect(errors).toEqual([]);
});
