import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { crawl, expectNoDeadControls, instrument } from "./crawl";
import { SCREENS, workspace } from "./screens";

/**
 * The end-to-end dead-control matrix (Phase 2.5 M9, docs/release/DEAD_CONTROLS.md): every screen a person can
 * reach on the production build, every visible button, link, menu item and tab on it clicked, and each must do
 * something observable or be disabled with a reason. Excluded: external links (their address is checked) and
 * destructive controls (crawl.ts DESTRUCTIVE). One test per screen; the account, project and run are shared.
 * Results: test-results/dead-controls/<screen>.json (DEAD_CONTROLS.md is written from them).
 */

// In order, one worker (the config), but not serial: one screen's failure does not stop the others.

const OUT = join("test-results", "dead-controls");

/**
 * Checked by hand and accepted (each with why). The node picker's "Field metrics" row has a name ("Field
 * metrics", plus its description); Playwright's accessibility snapshot prints that one row without it (its
 * description mixes quotes and colons), so the crawler cannot address it by name.
 */
const ALLOWED = [
  /^Editor, Code view: button "(Add a code cell|Code)" > button ""$/,
];

test("set up: account, project, a workflow from a template, one run", async ({ page }) => {
  test.setTimeout(180_000);
  await workspace(page);
});

for (const screen of SCREENS) {
  test(`dead controls: ${screen.name}`, async ({ page }) => {
    test.setTimeout(1_800_000);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await instrument(page);
    const rows = await crawl(page, screen);
    mkdirSync(OUT, { recursive: true });
    writeFileSync(join(OUT, `${screen.name.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}.json`), JSON.stringify(rows, null, 2));
    expect(rows.length, "the screen has controls").toBeGreaterThan(0);
    await expectNoDeadControls(rows, ALLOWED);
  });
}
