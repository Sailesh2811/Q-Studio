// Performance budgets for the production bundle (Phase 2.5 M9; docs/release/BROWSER_SUPPORT.md, "Performance").
// Usage: node scripts/check_budgets.mjs [dist]   (after `vite build`; CI's frontend job and release_check.sh run it)
// Sizes are gzip (level 9) bytes. Budgets sit a little above the sizes measured on 2026-11-09; raise one only
// with a reason in the commit (a new dependency in the first load usually belongs in a lazy chunk instead).
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { gzipSync } from "node:zlib";

const dist = process.argv[2] ?? "dist";
const KB = 1024;
const BUDGETS = {
  /** JS the browser must load before the first screen (the entry chunk and what index.html preloads). */
  initialJs: 400 * KB,
  /** CSS of the first screen. */
  initialCss: 18 * KB,
  /** The largest chunk loaded later (the Code view's editor). */
  largestLazyChunk: 235 * KB,
  /** Every JS chunk together. */
  totalJs: 960 * KB,
};

const gz = (p) => gzipSync(readFileSync(p), { level: 9 }).length;
let html;
try {
  html = readFileSync(join(dist, "index.html"), "utf8");
} catch {
  console.error(`check_budgets: no ${dist}/index.html; run vite build first`);
  process.exit(2);
}
const refs = [...html.matchAll(/(?:src|href)="\/?(assets\/[^"]+\.(?:js|css))"/g)].map((m) => m[1]);
const initial = new Set(refs);
const assets = readdirSync(join(dist, "assets"));
const sizes = Object.fromEntries(assets.filter((a) => /\.(js|css)$/.test(a)).map((a) => [`assets/${a}`, gz(join(dist, "assets", a))]));
const sum = (pred) => Object.entries(sizes).filter(([k]) => pred(k)).reduce((n, [, v]) => n + v, 0);
const measured = {
  initialJs: sum((k) => initial.has(k) && k.endsWith(".js")),
  initialCss: sum((k) => initial.has(k) && k.endsWith(".css")),
  largestLazyChunk: Math.max(0, ...Object.entries(sizes).filter(([k]) => !initial.has(k) && k.endsWith(".js")).map(([, v]) => v)),
  totalJs: sum((k) => k.endsWith(".js")),
};
const largest = Object.entries(sizes)
  .sort((a, b) => b[1] - a[1])
  .slice(0, 6)
  .map(([k, v]) => `${k.replace(/-[A-Za-z0-9_-]{8}\./, ".")} ${(v / KB).toFixed(1)} kB`);
let bad = 0;
for (const [k, limit] of Object.entries(BUDGETS)) {
  const v = measured[k];
  const ok = v <= limit;
  if (!ok) bad += 1;
  console.log(`${ok ? "ok  " : "OVER"} ${k}: ${(v / KB).toFixed(1)} kB gzip (budget ${(limit / KB).toFixed(0)} kB)`);
}
console.log(`largest: ${largest.join(", ")}`);
if (!measured.initialJs) {
  console.error("check_budgets: index.html names no JS; the check cannot see the first load");
  process.exit(2);
}
process.exit(bad ? 1 : 0);
