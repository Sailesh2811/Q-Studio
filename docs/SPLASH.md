# The start-up screen

Status: **Linux: shipped and tested in the .deb.** The same code runs on Windows; it has not been run there
yet (see the plan below).

## What it shows

The company Q mark, *Qaulium Studio*, the version, one status line and a thin teal bar along the bottom
edge. The layout idea (emblem left, name right, bar at the bottom) is the only thing taken from the reference.

- **Window:** frameless, 560 × 300, centred, above other windows, not resizable, with no controls.
- **When:** it appears before the server is started, and closes the moment the main window is ready to show.
- **The status and the bar are real stages:**
  1. *Starting the service* (printed by the server before it loads).
  2. *Checking MENOS* (the server imports MENOS and names its version, or says it is not available).
  3. *Loading extensions: i of n (id)*, one line per active extension. Or *Safe Mode: extensions are off*,
     or *No extensions installed*.
  4. *Opening the workspace* (from the shell, while the window loads).

  Each line is `QAULIUM_STUDIO_STAGE n/4 text` on the server's standard output. The bar is set to n/4; it
  never moves without a stage and never loops.
- **If start-up fails,** the screen becomes an error view:
  - the reason in one line: the error the server ended with, e.g. a settings file that is not valid TOML;
  - where the log is (`<user config>/Qaulium Studio/logs/server.log`, the server's whole output for this
    start);
  - **Start in Safe Mode**, which relaunches with every extension off;
  - **Quit**.

  Closing the window quits too.
- **Accessibility:** the status line is a live region and the bar a `progressbar` with its value. Under
  `prefers-reduced-motion` the bar's easing is off, and the bar still advances at each stage (checked in a
  browser by `packaging/test/splash-page.mjs`).
- **No network:** the page's content policy is `default-src 'none'` with only its own files; the browser
  check finds no request outside its folder. Its bridge has three calls and two events, nothing else.

## Measured

In the `.deb`, Ubuntu 24.04 container, virtual display, 2026-11-24 (`scripts/test-deb.sh`, which checks the
budget):

| | ms after the shell started |
|---|---|
| start-up screen painted | **265** (159 after the window was created) |
| main window shown (screen closed) | **2318** |

**Budget for first paint: 1000 ms.** The container test fails above it.

## Code

- `desktop/splash/index.js`: `createSplash({version, safeMode, onSafeMode, onQuit, onFirstPaint})`, which
  returns `stage(n, total, text)`, `fail(reason, logPath)` and `close()`.
- `desktop/splash/splash.html|css|js` and `preload.js`: the page and its bridge.
- `desktop/main.js`: creates it first, reads the server's stage lines, closes it on `ready-to-show`.
- `backend/qstudio_api/qstudio_api/desktop.py`: `stage()` prints the stage lines.
- **About dialog:** reuses the same emblem (`frontend/src/assets/brand/qaulium-q-256.png`).

## The plan for Windows and macOS

The interface above stays. Underneath:

- **Windows:**
  - Frameless windows are drawn without a shadow, so the 1 px border in the CSS stays.
  - `alwaysOnTop` behaves the same.
  - Per-monitor DPI is handled by Electron, so the 256 px emblem shows sharp up to 2.66× at 96 px. An SVG of
    the Q mark is wanted for anything larger.
  - The single-instance lock is taken before the screen is created, so a second launch focuses the first
    window instead of showing a second screen (already the order in `main.js`).
  - The log goes to `%APPDATA%\Qaulium Studio\logs\server.log`.
- **macOS:**
  - `frame: false` keeps the traffic-light buttons hidden.
  - The screen should be `type: "panel"` so it doesn't take a Dock entry.
  - Retina needs the SVG emblem.
  - The single-instance and `second-instance` handling is the same.
  - There is no macOS build in this project yet.
- **Both:** measure first paint the same way (the log line) and keep the 1000 ms budget.
