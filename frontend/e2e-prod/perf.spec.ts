import { expect, test } from "@playwright/test";

/**
 * First paint and Largest Contentful Paint of the production build's first screen (sign-in), served locally
 * (Phase 2.5 M9). Local numbers are far below a real network's; the budgets catch a regression of the first
 * load (a heavy import pulled back into the entry chunk), not network speed. The byte budgets are in
 * scripts/check_budgets.mjs. Budgets: FCP 1.5 s, LCP 2.5 s (measured 2026-11-09: see BROWSER_SUPPORT.md).
 */
const FCP_MS = 1500;
const LCP_MS = 2500;

test("sign-in screen: first paint and LCP within budget", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByLabel("Email")).toBeVisible();
  const m = await page.evaluate(
    () =>
      new Promise<{ fcp: number; lcp: number }>((resolve) => {
        let fcp = -1;
        new PerformanceObserver((list) => {
          for (const e of list.getEntries()) if (e.name === "first-contentful-paint") fcp = e.startTime;
        }).observe({ type: "paint", buffered: true });
        let lcp = -1;
        new PerformanceObserver((list) => {
          for (const e of list.getEntries()) lcp = Math.max(lcp, e.startTime);
        }).observe({ type: "largest-contentful-paint", buffered: true });
        setTimeout(() => resolve({ fcp, lcp }), 1000);
      }),
  );
  test.info().annotations.push({ type: "perf", description: `FCP ${m.fcp.toFixed(0)} ms, LCP ${m.lcp.toFixed(0)} ms` });
  console.log(`perf: FCP ${m.fcp.toFixed(0)} ms, LCP ${m.lcp.toFixed(0)} ms`);
  expect(m.fcp).toBeGreaterThan(0);
  expect(m.fcp).toBeLessThan(FCP_MS);
  expect(m.lcp).toBeLessThan(LCP_MS);
});
