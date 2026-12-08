import { defineConfig, devices } from "@playwright/test";

/**
 * Browser tests: Q-Orbs visual snapshots in Chromium,
 * Firefox and WebKit, and the performance checks (Chromium). `npm run test:e2e`.
 * One dev server serves the dev pages (/dev/q-orbs, see vite.config.ts); it is
 * ready when the first one answers.
 * Snapshots are per browser (anti-aliasing differs) and are made in the
 * pinned image CI uses, mcr.microsoft.com/playwright:v1.58.0-noble, so text
 * renders with its fonts. After an intended design change, regenerate them
 * there (`npx playwright test --update-snapshots` inside that image).
 */
// QSTUDIO_E2E_PORT: run beside another dev server (the default port is 4317).
const PORT = Number(process.env.QSTUDIO_E2E_PORT ?? 4317);

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  expect: { toHaveScreenshot: { maxDiffPixelRatio: 0.002 } },
  snapshotPathTemplate: "{testDir}/__snapshots__/{projectName}/{arg}{ext}",
  use: { baseURL: `http://localhost:${PORT}`, deviceScaleFactor: 2 },
  webServer: {
    command: `npx vite --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}/dev/q-orbs`,
    reuseExistingServer: !process.env.CI,
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], deviceScaleFactor: 2 },
    },
    {
      name: "firefox",
      use: { ...devices["Desktop Firefox"], deviceScaleFactor: 2 },
    },
    {
      name: "webkit",
      use: { ...devices["Desktop Safari"], deviceScaleFactor: 2 },
    },
  ],
});
