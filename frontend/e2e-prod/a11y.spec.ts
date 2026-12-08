import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";
import { freshProject } from "./helpers";
import { SCREENS } from "./screens";

/** No serious or critical axe violations on the main screens, in both themes. */
async function axe(page: Page, where: string) {
  // Measure the settled screen: no element mid fade-in.
  await page.waitForFunction(() =>
    document.getAnimations().every((a) => a.playState !== "running"),
  );
  const res = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
    .analyze();
  const bad = res.violations.filter(
    (v) => v.impact === "serious" || v.impact === "critical",
  );
  expect
    .soft(
      bad.flatMap((v) =>
        v.nodes
          .slice(0, 6)
          .map(
            (n) =>
              `${where}: ${v.id} (${v.impact}) ${n.target.join(" ")} :: ${(n.failureSummary ?? "").split("\n").slice(1, 2).join(" ").trim()}`,
          ),
      ),
    )
    .toEqual([]);
}

for (const scheme of ["dark", "light"] as const) {
  test(`main screens, ${scheme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
    await page.goto("/");
    await axe(page, "sign-in");
    await freshProject(page, `A11y ${scheme}`);
    await axe(page, "workspace, empty project");

    await page.getByRole("button", { name: "Add", exact: true }).click();
    await page.getByRole("menuitem", { name: "From a template…" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await axe(page, "templates gallery");
    await page
      .getByRole("button", { name: /^Use template/ })
      .first()
      .click();
    await expect(page.locator(".react-flow__node").first()).toBeVisible();
    await axe(page, "workspace, Flow");

    await page.getByRole("button", { name: "Code", exact: true }).click();
    await axe(page, "workspace, Code");
    for (const panel of [
      "Find and replace",
      "Snippets",
      "Variables",
      "Secrets",
      "Files",
      "Data",
    ]) {
      const icon = page.getByRole("button", { name: panel, exact: true });
      if (await icon.count()) {
        await icon.first().click();
        await axe(page, `Code, ${panel} panel`);
      }
    }

    await page
      .getByRole("button", { name: "Marketplace", exact: true })
      .click();
    await expect(page.getByText(/\d+ datasets?/)).toBeVisible();
    await axe(page, "marketplace");
    await page
      .getByRole("button", { name: /^Iris,/ })
      .first()
      .click();
    await expect(page.getByRole("tab", { name: "Overview" })).toBeVisible();
    await axe(page, "marketplace listing");

    await page.getByRole("button", { name: "Artifacts", exact: true }).click();
    await axe(page, "artifacts");
  });
}

test("welcome and create project", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await freshProject(page, "Welcome check");
  await page
    .getByRole("button", { name: /M0|Welcome check/ })
    .first()
    .click();
  await page.getByRole("menuitem", { name: "Close project" }).click();
  await expect(
    page.getByRole("button", { name: /create new project/i }),
  ).toBeVisible();
  await axe(page, "welcome");
  await page.getByRole("button", { name: /create new project/i }).click();
  await axe(page, "create project");
});

/** Every main screen of the dead-control matrix (screens.ts), in both themes: axe finds nothing serious. */
const AXE_SCREENS = [
  "Welcome",
  "Workspace chrome (top bar, rail, status bar, tabs)",
  "Components panel",
  "Files panel",
  "Datasets panel",
  "Results",
  "History",
  "Batteries",
  "Plans and perks",
];
for (const scheme of ["dark", "light"] as const) {
  test(`every main screen, ${scheme}`, async ({ page }) => {
    test.setTimeout(600_000);
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
    for (const name of AXE_SCREENS) {
      const screen = SCREENS.find((s) => s.name === name);
      if (!screen) throw new Error(`no screen ${name}`);
      await screen.setup(page);
      await axe(page, name);
    }
  });
}

/** Keyboard: Tab reaches the controls in order, and the focused one always shows it. */
for (const name of ["Sign-in", "Welcome", "Workspace chrome (top bar, rail, status bar, tabs)"]) {
  test(`keyboard focus is visible: ${name}`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    const screen = SCREENS.find((s) => s.name === name);
    if (!screen) throw new Error(`no screen ${name}`);
    await screen.setup(page);
    await page.locator("body").click({ position: { x: 1, y: 1 } }).catch(() => undefined);
    const unseen: string[] = [];
    const seen = new Set<string>();
    for (let i = 0; i < 40; i++) {
      await page.keyboard.press("Tab");
      // Under reduced motion every property gets a 0.01 ms transition (styles/index.css): read after it.
      await page.waitForTimeout(30);
      const f = await page.evaluate(() => {
        const el = document.activeElement as HTMLElement | null;
        if (!el || el === document.body) return null;
        // A ring on the element, or on a wrapper that marks focus-within (a search field's box).
        const marked = (n: Element) => {
          const s = getComputedStyle(n);
          return (s.outlineStyle !== "none" && Number.parseFloat(s.outlineWidth) > 0) || (!!s.boxShadow && s.boxShadow !== "none");
        };
        const ring =
          marked(el) ||
          (el.parentElement?.matches(":focus-within") && marked(el.parentElement)) ||
          el.matches(":focus-visible") === false;
        const r = el.getBoundingClientRect();
        return {
          id: `${el.tagName} ${(el.getAttribute("aria-label") || el.textContent || "").trim().slice(0, 40)}`,
          ring,
          visible: r.width > 0 && r.height > 0,
        };
      });
      if (!f) continue;
      if (seen.has(f.id)) continue;
      seen.add(f.id);
      if (!f.ring || !f.visible) unseen.push(f.id);
    }
    expect(seen.size, "Tab reaches controls").toBeGreaterThan(2);
    expect.soft(unseen, "focused, but nothing shows it").toEqual([]);
  });
}

test("reduced motion: nothing animates on the sign-in and welcome screens", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const name of ["Sign-in", "Welcome"]) {
    const screen = SCREENS.find((s) => s.name === name);
    if (!screen) throw new Error(`no screen ${name}`);
    await screen.setup(page);
    await page.waitForTimeout(1500);
    const running = await page.evaluate(() =>
      document
        .getAnimations()
        .filter((a) => a.playState === "running")
        .map((a) => {
          const t = (a.effect as KeyframeEffect | null)?.target as Element | null;
          return `${t?.tagName ?? "?"}.${(t?.getAttribute("class") ?? "").split(" ").slice(0, 3).join(".")}`;
        }),
    );
    expect.soft(running, `${name}: CSS animations still running with reduced motion`).toEqual([]);
  }
});
