import { defineConfig, devices } from "@playwright/test";

/**
 * The Deployment area against a live stack (no stand-in API): a
 * `docker compose up` web entry at QSTUDIO_LIVE_URL. Deploys the VQC → Grover
 * template by clicking through the UI until it answers a keyed call.
 * `QSTUDIO_LIVE_URL=http://127.0.0.1:8080 npx playwright test -c playwright.live.config.ts`
 * (docs/deploy/DEPLOY_DIAGNOSIS.md, "After the fixes").
 */
export default defineConfig({
  testDir: "e2e-live",
  timeout: 15 * 60_000,
  workers: 1,
  use: { baseURL: process.env.QSTUDIO_LIVE_URL ?? "http://127.0.0.1:8080", ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
  projects: [{ name: "chromium" }],
});
