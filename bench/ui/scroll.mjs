// UI measurements (Phase 1.9 M9): welcome first paint, Project panel and
// Artifacts scrolling, artifact filter latency. Run against a production
// build (`vite preview`) and an API whose database `seed-dev` filled:
//   uv run python -m qstudio_api.seed_dev --projects 1 --workflows 500 --artifacts 5000
//   node bench/ui/scroll.mjs http://localhost:3032 > bench/ui/results.json
// Frame intervals come from requestAnimationFrame while the list scrolls by a
// fixed step per frame; headless Chromium, 1440×900, device pixel ratio 1.
import { chromium } from "../../frontend/node_modules/playwright/index.mjs";

const base = process.argv[2] ?? "http://localhost:3032";
const pct = (xs, p) => {
  const s = [...xs].sort((a, b) => a - b);
  return +s[Math.min(s.length - 1, Math.floor((p / 100) * s.length))].toFixed(1);
};
const stats = (xs) => ({
  frames: xs.length,
  median_ms: pct(xs, 50),
  p95_ms: pct(xs, 95),
  max_ms: +Math.max(...xs).toFixed(1),
  over_20ms: xs.filter((x) => x > 20).length,
});

/** Scroll `el` from top to bottom by `step` px per frame; returns frame intervals (ms). */
async function scrollFrames(page, selector, step = 60) {
  return page.evaluate(
    async ([sel, step]) => {
      const el = document.querySelector(sel);
      if (!el) throw new Error(`no ${sel}`);
      el.scrollTop = 0;
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      const out = [];
      let last = performance.now();
      while (el.scrollTop + el.clientHeight < el.scrollHeight - 1) {
        el.scrollTop += step;
        await new Promise((r) => requestAnimationFrame(r));
        const now = performance.now();
        out.push(now - last);
        last = now;
      }
      return { intervals: out, height: el.scrollHeight };
    },
    [selector, step],
  );
}

const b = await chromium.launch();
const result = { base, date: new Date().toISOString() };

// Welcome screen first paint (cold page load, 5 runs).
const fcp = [];
for (let i = 0; i < 5; i++) {
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 } });
  const p = await ctx.newPage();
  await p.goto(base, { waitUntil: "load" });
  await p.getByRole("button", { name: /create new project/i }).waitFor();
  const t = await p.evaluate(() => performance.getEntriesByName("first-contentful-paint")[0]?.startTime);
  if (typeof t === "number") fcp.push(t); // the entry is occasionally not recorded headless
  await ctx.close();
}
result.welcome_first_contentful_paint_ms = { runs: fcp.map((x) => +x.toFixed(1)), median: pct(fcp, 50) };

const ctx = await b.newContext({ viewport: { width: 1440, height: 900 } });
const page = await ctx.newPage();
await page.goto(base);
await page.locator("[aria-label='Recent projects'] button").first().click();
const list = page.getByRole("region", { name: "Workflows" });
await list.waitFor();
await page.waitForTimeout(1000);
const wf = await scrollFrames(page, 'section[aria-label="Workflows"]');
result.project_panel_500_workflows = { ...stats(wf.intervals), scroll_height_px: wf.height };

await page.getByRole("button", { name: "Artifacts", exact: true }).first().click();
await page.getByText(/Seeded /).first().waitFor({ timeout: 30000 });
await page.waitForTimeout(1000);
const scroller = await page.locator('[aria-label="Artifacts"][tabindex="0"]').count();
if (scroller) {
  // The browser pages in more as it nears the end; scroll what is loaded, twice.
  const a1 = await scrollFrames(page, '[aria-label="Artifacts"][tabindex="0"]', 80);
  const a2 = await scrollFrames(page, '[aria-label="Artifacts"][tabindex="0"]', 80);
  result.artifacts_5000 = { ...stats([...a1.intervals, ...a2.intervals]), scroll_height_px: a2.height };
}
// Filter latency: type a query, until the list shows it (5 queries). Includes the
// browser's 200 ms pause after typing before it asks the server.
const search = page.getByRole("textbox", { name: /search artifacts/i }).first();
if (await search.count()) {
  const lat = [];
  for (const q of ["Seeded plot 7", "Seeded table 12", "Seeded model 3", "Seeded code 99", "Seeded report 5"]) {
    await search.fill("");
    await page.waitForTimeout(400);
    const t0 = await page.evaluate(() => performance.now());
    await search.fill(q);
    await page.waitForFunction((q) => document.body.innerText.includes(q), q, { timeout: 15000 });
    lat.push((await page.evaluate(() => performance.now())) - t0);
  }
  result.artifacts_filter_ms = { runs: lat.map((x) => +x.toFixed(1)), median: pct(lat, 50), p95: pct(lat, 95) };
}
console.log(JSON.stringify(result, null, 2));
await b.close();
