import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { type Page, expect, test } from "@playwright/test";
import { SCREENS } from "./screens";

/**
 * Responsive layout (Phase 2.5 M9): the main screens at 360, 768, 1024, 1280 and 1920 px wide. At each width the
 * page itself never scrolls sideways, and no button, link or field sticks out of the window unless it sits in
 * its own scrolling container (a tab strip, a wide table). Screenshots: test-results/responsive/.
 */
const WIDTHS = [360, 768, 1024, 1280, 1920];
const MAIN = [
  "Sign-in",
  "Welcome",
  "Create project",
  "Editor, Flow view and run bar",
  "Editor, Code view",
  "Marketplace",
  "Artifacts",
  "Batteries",
  "Plans and perks",
];
const OUT = join("test-results", "responsive");

/** Controls outside the window that no scrolling container holds (what a person cannot reach). */
async function overflow(page: Page) {
  return page.evaluate(() => {
    const W = document.documentElement.clientWidth;
    const scrolls = (el: Element) => {
      for (let n = el.parentElement; n && n !== document.body; n = n.parentElement) {
        const s = getComputedStyle(n);
        if (/(auto|scroll|hidden|clip)/.test(s.overflowX) && n.scrollWidth > n.clientWidth + 1) return true;
      }
      return false;
    };
    const out: string[] = [];
    for (const el of document.querySelectorAll("button, a[href], input, select, textarea, [role=button], [role=tab]")) {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) continue;
      const st = getComputedStyle(el);
      if (st.visibility === "hidden" || st.position === "fixed") continue;
      if ((r.right > W + 1 || r.left < -1) && !scrolls(el)) {
        const name = (el.getAttribute("aria-label") || el.textContent || el.tagName).trim().slice(0, 40);
        out.push(`${name} [${Math.round(r.left)}..${Math.round(r.right)} of ${W}]`);
      }
    }
    return {
      page: document.documentElement.scrollWidth - W,
      body: document.body.scrollWidth - W,
      out,
    };
  });
}

for (const name of MAIN) {
  const screen = SCREENS.find((s) => s.name === name);
  if (!screen) throw new Error(`no screen ${name}`);
  test(`responsive: ${name}`, async ({ page }) => {
    test.setTimeout(240_000);
    await page.emulateMedia({ reducedMotion: "reduce" });
    mkdirSync(OUT, { recursive: true });
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: width < 768 ? 740 : 900 });
      await screen.setup(page);
      await page.waitForTimeout(300);
      const o = await overflow(page);
      await page.screenshot({ path: join(OUT, `${name.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}-${width}.png`) });
      expect.soft(o.page, `${name} at ${width}px: the page scrolls sideways by ${o.page}px`).toBeLessThanOrEqual(0);
      expect.soft(o.body, `${name} at ${width}px: the body scrolls sideways by ${o.body}px`).toBeLessThanOrEqual(0);
      expect.soft(o.out, `${name} at ${width}px: controls outside the window`).toEqual([]);
    }
  });
}
