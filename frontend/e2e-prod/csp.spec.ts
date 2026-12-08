import { expect, test } from "@playwright/test";
import { freshProject } from "./helpers";

/**
 * The built app under the enforcing Content-Security-Policy the edge sends
 * (deploy/csp.json; `vite preview` sends the same, vite.config.ts): the
 * headers are there and walking through the main screens violates nothing.
 */
test("the production build runs under the enforcing CSP", async ({ page }) => {
  const violations: string[] = [];
  await page.exposeFunction("__cspViolation", (v: string) =>
    violations.push(v),
  );
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) =>
      (
        window as unknown as { __cspViolation: (v: string) => void }
      ).__cspViolation(`${e.violatedDirective} ${e.blockedURI}`),
    );
  });

  const res = await page.request.get("/");
  const csp = res.headers()["content-security-policy"] ?? "";
  expect(csp).toContain("default-src 'self'");
  expect(csp).toContain("frame-ancestors 'none'");
  expect(res.headers()["x-frame-options"]).toBe("DENY");

  const errors = await freshProject(page, "CSP check");
  for (const section of ["Datasets", "Marketplace", "Artifacts"]) {
    await page.getByRole("button", { name: section, exact: true }).click();
  }
  await page.waitForTimeout(500);
  expect(violations).toEqual([]);
  expect(errors).toEqual([]);
});
