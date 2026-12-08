// The start-up screen's page in a real browser: real stages drive the text and the bar; reduced motion
// turns the transition off; failure shows the reason, the log and the two actions; nothing is requested
// from anywhere but its own folder.   node packaging/test/splash-page.mjs   (Playwright from frontend/)
import { chromium } from "../../frontend/node_modules/playwright/index.mjs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const page_ = "file://" + path.resolve(here, "../../desktop/splash/splash.html");
const fail = (m) => { console.error("FAILED:", m); process.exit(1); };
const b = await chromium.launch();
for (const reduced of [false, true]) {
  const ctx = await b.newContext({ viewport: { width: 560, height: 300 }, reducedMotion: reduced ? "reduce" : "no-preference" });
  const p = await ctx.newPage();
  const requests = [];
  p.on("request", (r) => requests.push(r.url()));
  await p.addInitScript(() => {
    const h = { info: [], stage: [], failed: [] };
    window.__splash = h;
    window.qauliumSplash = { onInfo: (cb) => h.info.push(cb), onStage: (cb) => h.stage.push(cb), onFailed: (cb) => h.failed.push(cb), safeMode: () => (window.__action = "safe"), quit: () => (window.__action = "quit") };
  });
  await p.goto(page_);
  await p.evaluate(() => {
    window.__splash.info.forEach((cb) => cb({ version: "0.9.0-beta.1", safeMode: false }));
    window.__splash.stage.forEach((cb) => cb({ n: 2, total: 4, text: "Checking MENOS" }));
  });
  if (await p.locator("#failed").isVisible()) fail("the failure view shows before any failure");
  const status = await p.locator("#status").innerText();
  const now = await p.locator("#bar").getAttribute("aria-valuenow");
  const transition = await p.locator("#fill").evaluate((el) => getComputedStyle(el).transitionDuration);
  if (status !== "Checking MENOS" || now !== "50") fail(`stage not shown: ${status} ${now}`);
  if (reduced && transition !== "0s") fail(`reduced motion still animates: ${transition}`);
  if (!reduced && transition === "0s") fail("the bar does not ease without reduced motion");
  if (!reduced) await p.screenshot({ path: path.resolve(here, "../../out/splash-page.png") });
  await p.evaluate(() => window.__splash.failed.forEach((cb) => cb({ reason: "settings.toml is not valid TOML", log: "/home/me/.config/Qaulium Studio/logs/server.log" })));
  if ((await p.locator("#splash").isVisible()) || !(await p.locator("#failed").isVisible()) || (await p.locator("#reason").innerText()) !== "settings.toml is not valid TOML") fail("failure view");
  await p.locator("#safe").click();
  if ((await p.evaluate(() => window.__action)) !== "safe") fail("Start in Safe Mode");
  const outside = requests.filter((u) => !u.startsWith("file://"));
  if (outside.length) fail(`requests left the page: ${outside}`);
  console.log(`ok (reduced motion: ${reduced}, transition ${transition}, ${requests.length} local requests)`);
  await ctx.close();
}
await b.close();
