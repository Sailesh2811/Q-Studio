# Browser support (Phase 2.5 M9)

What Qaulium Studio's web app supports in this release, what was run to check it, and the performance budgets
the production bundle is held to. Measured on 2026-11-09 and 10 on branch `rh-polish`.

## Support matrix

| Browser | Supported | Checked with | Result |
|---|---|---|---|
| Chrome / Edge (Chromium), current and previous major | **Yes** | Playwright Chromium 145.0.7632.6 | Full production suite (`e2e-prod`): sign-in, new project, templates, editor, run, results, history, Code view, marketplace, artifacts, batteries, plans, Aiden; dead-control matrix; axe; responsive; perf |
| Firefox, current and ESR | **Yes** | Playwright Firefox 146.0.1 | Main flows on the production build (`fresh-account`, `run-options`, `csp`, `perf` in `e2e-prod`); the simulation window and the WebGL2 / CPU renderer parity (`e2e/simulation-window.spec.ts`, `e2e/sim-render.spec.ts`) |
| Safari (macOS, iPadOS), current major | **Yes, not run here** | Playwright WebKit 26 (build 2248) | Could not start on this host: the WebKit build needs system libraries that are not installed (`libicu74`, `libxml2`, `libevent-2.1`, `libflite`, …; no network to install them). CI's `orbs` job runs WebKit in the pinned image `mcr.microsoft.com/playwright:v1.58.0-noble`; the production suite in WebKit is a **release-day manual check** (see below) |
| Mobile browsers | Layout only | Chromium at 360 px | The screens fit (see `responsive.spec.ts`); editing workflows on a phone is not a goal of this release |
| Internet Explorer, legacy Edge | No | | |

The bundle targets Vite's default "baseline widely available" browsers (Chrome/Edge 111+, Firefox 114+,
Safari 16.4+). Nothing in the app needs a newer feature than those.

### What was run, exactly

The production build (`vite build` + `vite preview`) against local APIs started by hand with the same settings as
`playwright.prod.config.ts` (`QSTUDIO_ENV=staging`, dev sign-in, a throwaway SQLite database, no model key), once
with the production feature profile (`QSTUDIO_PLATFORM_CONFIG=config/platform.production.yaml`,
`QSTUDIO_SANDBOX=off`, batteries metered; `QSTUDIO_E2E_PROFILE=production` in the config) and once with the
config's default profile; Playwright pointed at them with `--project=<browser>`. In CI the same specs run through
`npm run test:prod` (Chromium; `QSTUDIO_E2E_BROWSERS=chromium,firefox,webkit` selects more).

```
# Chromium: dead-controls, a11y, responsive, perf, fresh-account, csp, run-options, notebook-matrix (e2e-prod)
# Firefox:  fresh-account, csp, perf, run-options, notebook-matrix (e2e-prod)
# Simulation window and renderers (dev server), per browser:
npx playwright test simulation-window.spec.ts sim-render.spec.ts --project=chromium   # 13 passed
npx playwright test simulation-window.spec.ts sim-render.spec.ts --project=firefox    # 12 passed, 1 skipped (frame timing is Chromium-only)
npx playwright test simulation-window.spec.ts sim-render.spec.ts --project=webkit     # could not launch (missing host libraries)
```

Firefox (production feature profile): `fresh-account`, `csp`, `perf`, `run-options` and `notebook-matrix` pass.
No failure was Firefox-specific. One `notebook-matrix` case ("find and replace … one undo restores it") failed
once in Firefox in three full runs of that spec and passed alone and in the other two: a flaky test, not a
browser gap (not seen in Chromium).

Three e2e-prod tests that also failed on the base of this branch (they had not run since the sign-in bug kept every
e2e-prod test from signing in) expected behaviour that changed on purpose. They were updated to the current
behaviour, not the product: Run all from the Code view opens the Run page, so `notebook-matrix` checks the run
there (its status, its counts in Results, and Stop to cancel); and IBM without the organisation's key is listed as
`ibm_runtime (not configured)` and cannot be chosen (`run-options`). Both specs pass in Chromium and Firefox.

### Release-day manual check (WebKit / Safari)

On a Mac with the current Safari: sign in, create a project from a template, run it, open Results and History,
switch to Code, open the Marketplace and a listing, open Batteries, open a simulation run's 3D window. Or, on a
Linux host with the Playwright dependencies (`npx playwright install-deps webkit`):
`QSTUDIO_E2E_BROWSERS=webkit npm run test:prod`.

## WebGL2 fallback (simulation renderer)

`packages/q-sim-render` has two renderers behind one interface: `webgl2-1bit` and the CPU reference
(`cpu.ts`, also the source of the golden images). The simulation view tries WebGL2 and falls back to the CPU
renderer when WebGL2 cannot start or its context is lost, and says so in the window
(`data-testid="renderer-fallback"`).

Verified by `e2e/simulation-window.spec.ts` › "without WebGL2 the CPU reference draws, and the window says so":
the page's `getContext("webgl2")` returns `null` (as on a browser or GPU blocklist without WebGL2); the canvas
reports `data-renderer="cpu-reference"`, the fallback note is shown, playback reaches the last frame, and the
canvas is not blank. Passed in Chromium and Firefox. The pixel parity of the two renderers is
`e2e/sim-render.spec.ts` (exact match on 12 scenes).

## Performance budgets

The production build is held to these budgets by `frontend/scripts/check_budgets.mjs` (CI's frontend job and
`scripts/release_check.sh`, after `vite build`) and `frontend/e2e-prod/perf.spec.ts` (CI's e2e job). Sizes are
gzip -9.

| Measure | Before M9 | After M9 | Budget |
|---|---|---|---|
| JS loaded for the first screen (sign-in) | 929.7 kB (one 3.06 MB chunk) | 378.8 kB | 400 kB |
| CSS for the first screen | 16.4 kB | 16.0 kB | 18 kB |
| Largest chunk loaded later (the Code view's editor, CodeMirror) | n/a | 218.3 kB | 235 kB |
| All JS | 929.7 kB | 918.5 kB | 960 kB |
| First Contentful Paint, sign-in, local production build | n/a | 300–660 ms (Chromium and Firefox; the higher figure with other test runs on the machine) | 1.5 s |
| Largest Contentful Paint, same | n/a | 300–660 ms | 2.5 s |

What changed: the studio shell, the chat screen, the Code view (CodeMirror), the code preview, the Deployments
area, the simulation view and the scenario builder are loaded when first opened (`React.lazy`, each with a
loading state). No behaviour changed. The local paint times measure the app's own work (no network latency);
they catch a heavy import pulled back into the first load, not network speed.

Largest chunks after M9: `index` 378.8 kB, `code-editor` 218.3 kB, `studio-shell` 144.9 kB, `platform-area`
58.9 kB, `notebook-view` 38.8 kB, `use-assistant-chat` 35.3 kB.
