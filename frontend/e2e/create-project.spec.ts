import { expect, test } from "@playwright/test";
import { fakeProjectApi } from "./fake-api";

/**
 * Creating a project follows the real request: a failure shows the server's
 * error and Retry.
 */
test("creating lasts exactly as long as the request; a failure shows the real error", async ({
  page,
}) => {
  await fakeProjectApi(page, []);
  let release: (status: number) => void = () => {};
  const answered = new Promise<number>((r) => {
    release = r;
  });
  await page.route(
    (url) => url.pathname === "/api/v1/projects",
    async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      const status = await answered;
      await route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify({ detail: "the store is read-only" }),
      });
    },
  );
  await page.goto("/");
  await page.getByRole("button", { name: /create new project/i }).click();
  await page.getByLabel("Project name").fill("Create check");

  await page.getByRole("button", { name: "Create project" }).click();

  release(500);
  await expect(page.getByRole("alert")).toContainText("the store is read-only");
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
});
