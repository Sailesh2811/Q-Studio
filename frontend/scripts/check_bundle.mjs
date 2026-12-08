// Fails when a production bundle carries code that is closed in production (Phase 2.5: answer Q4, item 4).
// Usage: node scripts/check_bundle.mjs [dist]   (run after `vite build`; CI and release-check run it)
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const dist = process.argv[2] ?? "dist";
/** Strings that exist only in the in-Studio admin pages (lib/api/admin.ts, components/batteries/admin-plans.tsx). */
const FORBIDDEN = [
  ["/admin/orgs", "the in-Studio admin API (Qaulium Admin replaces it in production)"],
  ["Plans (platform admin)", "the in-Studio plan administration panel"],
];

function* files(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) yield* files(p);
    else if (/\.(js|mjs|css|html|map)$/.test(name)) yield p;
  }
}

// Templates marked `experimental` (never Verified) stay out of production bundles (Phase 2.5, item 4): their
// file names are the keys of the gallery's glob, so a bundle that carries one names its file.
const TEMPLATES_DIR = new URL("../../templates/workflows/", import.meta.url);
for (const name of readdirSync(TEMPLATES_DIR)) {
  if (!name.endsWith(".qstudio.json")) continue;
  const doc = JSON.parse(readFileSync(new URL(name, TEMPLATES_DIR), "utf8"));
  if (doc.experimental) FORBIDDEN.push([`/${name}`, `the experimental template ${name}`]);
}
/** A shipped template's file name: the bundle must name it, or the check above could not see a template at all. */
const SHIPPED_PROBE = "/mp-heated-cavity-3d.qstudio.json";
let probeFound = false;

let bad = 0;
let seen = 0;
for (const f of files(dist)) {
  seen += 1;
  const text = readFileSync(f, "utf8");
  if (text.includes(SHIPPED_PROBE)) probeFound = true;
  for (const [needle, what] of FORBIDDEN) {
    if (text.includes(needle)) {
      console.error(`${f}: contains "${needle}" (${what})`);
      bad += 1;
    }
  }
}
if (seen && !probeFound) {
  console.error(`check_bundle: no built file names ${SHIPPED_PROBE}; the template check cannot see templates`);
  bad += 1;
}
if (!seen) {
  console.error(`check_bundle: no built files under ${dist}; run vite build first`);
  process.exit(2);
}
console.log(bad ? `check_bundle: ${bad} problem(s) in ${seen} files` : `check_bundle: ${seen} files, nothing closed in production`);
process.exit(bad ? 1 : 0);
