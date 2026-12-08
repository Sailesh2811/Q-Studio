import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig, devices } from "@playwright/test";

/**
 * The production build, end to end: `vite build` served by `vite preview`,
 * and the API with QSTUDIO_ENV=staging on a throwaway SQLite database
 * (the curated dataset catalog syncs at start-up, as in production). Runs
 * the fresh-account smoke test and the accessibility (axe) checks.
 * Staging, not production: production refuses SQLite, dev sign-in and the
 * other laptop values used here (cloud mode, Phase 1.12; staging logs them
 * as warnings). The production refusal has its own tests
 * (tests/unit/test_cloud_settings.py) and the cloud smoke test runs the real
 * production settings (tests/integration/test_cloud_smoke.py).
 * `npm run test:prod` (CI's e2e job).
 */
// Ports can be moved (QSTUDIO_E2E_UI_PORT, QSTUDIO_E2E_API_PORT) so two checkouts can run this at once.
const UI = Number(process.env.QSTUDIO_E2E_UI_PORT ?? 4318);
const API = Number(process.env.QSTUDIO_E2E_API_PORT ?? 8031);
const data = mkdtempSync(join(tmpdir(), "qstudio-e2e-"));

export default defineConfig({
  testDir: "e2e-prod",
  // The dead-control matrix (15-20 min) has its own CI job and script (`npm run test:dead-controls`, which sets
  // QSTUDIO_E2E_SUITE=dead-controls); the regular suite leaves it out.
  ...(process.env.QSTUDIO_E2E_SUITE === "dead-controls"
    ? { testMatch: "dead-controls.spec.ts" }
    : { testIgnore: "dead-controls.spec.ts" }),
  timeout: 90_000,
  workers: 1,
  use: { baseURL: `http://localhost:${UI}` },
  // Chromium by default (CI's e2e job); QSTUDIO_E2E_BROWSERS=chromium,firefox,webkit runs the same suite in more.
  projects: (process.env.QSTUDIO_E2E_BROWSERS ?? "chromium").split(",").map((name) => ({
    name,
    use: devices[{ chromium: "Desktop Chrome", firefox: "Desktop Firefox", webkit: "Desktop Safari" }[name] ?? "Desktop Chrome"],
  })),
  webServer: [
    {
      command: `uv run uvicorn qstudio_api.main:app --port ${API}`,
      cwd: "..",
      url: `http://localhost:${API}/health`,
      timeout: 180_000,
      reuseExistingServer: false,
      env: {
        QSTUDIO_ENV: "staging",
        QSTUDIO_AUTH: "dev",
        QSTUDIO_DB: join(data, "runs.db"),
        QSTUDIO_OBJECTS_DIR: join(data, "objects"),
        // 32 bytes, base64 (the vault seals secrets with it).
        QSTUDIO_SECRET_KEY: Buffer.alloc(32, 7).toString("base64"),
        // QSTUDIO_E2E_PROFILE=production: the production feature profile (platform features off, code sandbox
        // off, batteries metered), as the dead-control matrix was measured; the default keeps batteries off.
        ...(process.env.QSTUDIO_E2E_PROFILE === "production"
          ? { QSTUDIO_PLATFORM_CONFIG: "config/platform.production.yaml", QSTUDIO_SANDBOX: "off" }
          : { QSTUDIO_BATTERIES: "off" }),
        QSTUDIO_INSTANCES_DRIVER: "local-docker",
      },
    },
    {
      command: `npx vite build && npx vite preview --port ${UI} --strictPort`,
      url: `http://localhost:${UI}/`,
      timeout: 240_000,
      reuseExistingServer: false,
      env: { QSTUDIO_API_URL: `http://localhost:${API}` },
    },
  ],
});
