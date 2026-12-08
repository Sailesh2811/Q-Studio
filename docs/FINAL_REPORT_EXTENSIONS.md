# Final report: the extension platform (M0–M9)

Status: done for Linux and verified there; the Windows installer is built but not tested on Windows.
Version 0.9.0-beta.1, 2026-11-24.

## What was built

| Milestone | Commit | What |
|---|---|---|
| M0 | e73763d, 0525a4f | Deployments panel and the platform backend removed (602 contract breaks recorded) |
| M1 | faf7015, 9101600 | Settings, About, View menu, bottom panel (Problems, Output with the run and server logs), contribution slots |
| M2 | 07c1ff7 | QTD and QEG documents, per-pass compile records, the Python and TypeScript SDKs |
| M3 | f7a44fb | `.qext` packages, consent, install/update/rollback, one service process per extension, sandboxed views, Safe Mode, bisect, developer mode |
| M4, M5 | 9d70269 | Signed registry, publishing tools, Studio update service and prompt, extension updates, Extensions view |
| M6 | c70ba5a | Start-up screen with real stages and a failure view with Safe Mode |
| M8 | 6028284 | The five first-party extensions, OpenQASM and TKET; capability matrix; MENOS requests |
| M7 | b4045c2 | First-run Extensions step with the bundled extensions; workbench counters |
| M9 | 493002a, 4624596 | Performance fix for large workloads, honesty tests, design review, docs |

## Measured

All on this machine (16 CPUs, Linux 7.0) or in clean Ubuntu containers with the network off.

**Installers** (built from 4624596):
- `.deb`: 440,590,728 bytes;
- `.exe`: 418,432,731 bytes;
- the seven bundled extensions: 107,446 bytes together.

**`scripts/test-deb.sh 22.04 24.04`: PASSED on both.**

| | 22.04 | 24.04 |
|---|---|---|
| server ready | 2,632 ms | 2,709 ms |
| start-up screen painted (budget 1,000 ms) | 203 ms | 350 ms |
| window shown | 2,412 ms | 2,370 ms |
| first command of each bundled extension, including starting its service | 1,342–2,282 ms | 1,315–2,171 ms |

Both containers:
- installed all seven bundled extensions;
- ran one command of each;
- reported 7 active and 0 unsigned;
- refused an unsigned package from a file.

**Update cycle** (`packaging/test/update-cycle.sh 24.04`): PASSED. 0.9.0-beta.1 installed → data and a registry extension added → the running app found 0.9.0-beta.2 → downloaded and verified against the signed manifest → installed through the app → restarted → data and extension intact.

**Tests:**
- backend unit (not slow): 2,657 passed, 2 failed:
  - generated docs: now regenerated and passing;
  - the marketplace fetch-cap test: it failed before this work;
- then 85 extension, SDK and bundled tests and 6 honesty tests, all passing;
- frontend: 473 vitest tests, type-check and Biome clean;
- contracts, naming, mock and banned-name gates clean.

**Performance:** docs/TESTING.md.
- Seven extensions add 9 ms to start-up.
- Profiler, Observatory, Debugger and error budget run in under 1.1 s on templates up to 6,002
  instructions.
- Shor-15 compiled for a 127-qubit device takes 3.8–7.7 s (it was 34 s before D23).

## Commands

```text
# build
uv run python scripts/build_studio.py linux win
(cd desktop && npx electron-builder --linux deb --x64 && npx electron-builder --win nsis --x64)
# one extension package
uv run python scripts/build_qext.py extensions/quantum-architect --key /secure/publisher.pem
# publish Studio and extensions into a registry folder (the key is read from the path only)
uv run python scripts/publish.py --key /secure/publisher.pem --out out/registry --channel stable \
  --version 0.9.0-beta.2 --notes notes.md --installer out/qaulium-studio_0.9.0-beta.2_amd64.deb \
  --extension extensions/quantum-architect --extension extensions/compiler-observatory
# serve it on this computer, then set Settings → Network → address to http://127.0.0.1:8765/
uv run python scripts/serve_registry.py out/registry --port 8765
# install and update tests
scripts/test-deb.sh 22.04 24.04
packaging/test/update-cycle.sh 24.04
```

## Open, and what is needed from you

- **Publisher key.** None was made, as instructed. `config/extension-keys.json` is empty, so registry
  packages and updates are refused until you make a key and put its public half there (docs/UPDATES.md).
- **Licence text.** No licence file is in the extension packages; supply one.
- **Emblem.** The start-up screen and About use the app icon's Q mark (raster, 256 px). You decided on
  2026-11-24 to keep it for now; an SVG would only matter above 2.66× display scaling.
- **Windows.** The `.exe` is built but not run on Windows: the installer, start-up and updates there are
  untested.
- **Blocked capabilities**: docs/extensions/CAPABILITY_MATRIX.md and docs/MENOS_REQUESTS.md. The main ones:
  - checkpoints and per-gate stepping;
  - density-matrix output;
  - dynamic circuits;
  - per-shot memory;
  - leakage and crosstalk;
  - `workflow.write` and custom editors in Studio;
  - Cirq and QIR, which need on-demand dependency installs.
- **The spec's sample numbers.** The specification text given here has no illustrative numbers or tables.
  The honesty test therefore checks demo markers, estimate labels and value-free templates instead of a
  list of the spec's numbers.
- **Design review.** It covered accessibility, writing and UI for the extension flow. Layout, typography,
  colours and motion, the start-up screen and the update prompt were not reviewed (docs/DESIGN_REVIEW.md).
- **The PDF user guide** (`docs/user-guide/`) is still uncommitted, awaiting your word.
