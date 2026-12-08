// The docs site (VitePress, ../docs, hosted edition: no self-host pages) for a host that builds only frontend/
// (Vercel): built with base /docs/, as the
// Railway web image does (deploy/railway/web.Dockerfile), then copied into dist/docs so it is served at /docs/.
// Run after `npm run build` (the `build:vercel` script). Its locked dependencies come from docs/package-lock.json.
import { execSync } from "node:child_process";
import { cpSync, existsSync, rmSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const docs = resolve(frontend, "..", "docs");
const dist = resolve(frontend, "dist");
if (!existsSync(resolve(dist, "index.html"))) {
  throw new Error(
    "build the app first (npm run build): dist/index.html is missing",
  );
}
const run = (cmd, env = {}) =>
  execSync(cmd, {
    cwd: docs,
    stdio: "inherit",
    env: { ...process.env, ...env },
  });
run("npm ci --no-audit --no-fund");
run("npx vitepress build", { DOCS_BASE: "/docs/", DOCS_EDITION: "hosted" });
rmSync(resolve(dist, "docs"), { recursive: true, force: true });
cpSync(resolve(docs, ".vitepress", "dist"), resolve(dist, "docs"), {
  recursive: true,
});
console.log("docs site copied to dist/docs (served at /docs/)");
