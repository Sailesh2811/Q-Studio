# Decisions

Judgement calls made while building the desktop edition and its extension platform, with the reason.
Owner instructions are quoted as such; everything else is a choice that can be revisited.

## D1. Base: the old qstudio, not the 2026-11-22 rebuild (owner, 2026-11-22 and 2026-11-23)

The interface stays the old qstudio's. Parts of the rebuild (tag `rebuild-2026-11-22`) are ported where the
extension spec needs them: the key-chord helpers (`frontend/src/lib/keys.ts`), and later the component
installer and the simulator workbench counters. Its Tauri shell and its own service are not used.

## D2. Deployments removed with the platform behind it (owner, 2026-11-23)

The Deployments rail entry and `qstudio_api/platform/` went (docs/CHANGES_FROM_QSTUDIO.md). Two pieces were
in use elsewhere and moved instead: `migrations_ns.py` and `audit.py`, on their existing tables, so
existing databases need nothing. The audit namespace is now applied at API start (it used to be applied
when the platform started).

## D3. App settings are lower-case tables in the same settings.toml

The desktop edition already reads `QSTUDIO_*` pairs from `settings.toml` (no environment variables). The
settings a person changes in the app (`[network]`, `[updates]`, `[extensions]`, and one table per
extension) live in the same file as typed fields (`qstudio_config/app_settings.py`), so there is one file
to back up or delete. The `QSTUDIO_*` reader ignores tables, so the two never collide.

- Writes are all-or-nothing and atomic (temporary file in the same folder, `fsync`, `os.replace`).
- The standard library has no TOML writer; a small one is in `app_settings.py` (tested round-trip). It
  keeps every key it does not own but not comments; the file's first line says so.
- A value in the file a field does not accept is reported and the default is used: a hand edit can never
  stop the app from starting.

## D4. No update address unless one is configured (spec §0.2, §12 answer: none)

`network.update_url` is empty by default. With it empty, update checks and registry browsing do nothing and
Settings says "Off: no update address is set". The address may be `https://`, `file://`, or `http://` on
the loopback only (for `scripts/serve-registry`); anything else is refused with the reason.

## D5. Registry key bindings beside the existing hand-written keys

The old app handles its keys in place (Ctrl+Enter in the run bar, undo in the shell) and shows them as text.
Moving them all would change behaviour the owner asked to keep, so commands gain a separate `keybinding`
(a chord like `Mod+,`) that the command registry binds itself; `shortcut` stays a display string. New
commands and extension keybindings use `keybinding`.

## D6. Contribution slots in the shell

Menus, the status bar and the bottom panel read from slots (`frontend/src/lib/contributions.ts`). The core
registers its own entries the same way extensions will. An id is unique in its slot; a taken id is refused
with the owner's name; disposing removes the entry everywhere at once, which is what keeps menus free of
stale or duplicate entries after an extension update.

## D7. The desktop bridge is two calls

`desktop/preload.js` exposes `window.qauliumDesktop` with two calls, `info()` and `restart()`, and nothing else (no
Node, no file system, no generic IPC). The handlers in `main.js` answer only the local window. Later work
(splash, updates, Safe Mode) adds named calls the same way.

## D8. The bottom panel is hidden until asked for

It adds nothing to the old layout unless opened (View → Bottom panel, Ctrl+J), and remembers per window.
The core's tab is Output; extensions add tabs (a Problems tab among them) through the `panel` slot.

Output has two channels with real content: **Runs** (each run started from this window: the pipeline steps
and messages it streams, then its final status) and **Server** (the local server's own log: Qaulium
Studio's INFO lines and everyone's warnings, kept in memory, last 2000, redacted like the text logs, read
with `GET /v1/log?after=` only while the tab is open). Extensions get their own channels in M3.

## D9. QTD and QEG are views, built on demand, not new stores

Target descriptions are built from backends, recorded device profiles and imported files each time they
are asked for; execution graphs from the run record or from a compile observed on request. Nothing is
copied into a second store that could drift from the first. Only imported QTDs are files of their own
(`<data folder>/targets/<name>.qtd.json`).

## D10. Per-pass records are on for every compile; snapshots only on request

Recording a pass (its counts, depth and time) costs little beside the pass, so every compile records,
and run records keep it. The circuit after each pass (OpenQASM 3) can be large, so snapshots are taken
only when asked (`pass_snapshots`, `POST /v1/qeg/observe`). Only small circuits (up to 2,000 operations)
get them, and the compile runs afresh so the snapshots are real. A compile served from the cache carries
the original compile's record and says it was cached.

## D11. MENOS's description says what MENOS runs

`TargetSpec` for the `menos` route claims mid-circuit measurement, because Studio sends such stages to Aer.
The QTD of `backend:menos` describes MENOS itself (`mid_circuit_measure: false`) and states the fallback in
`notes`. For the same reason the SDK's `engine.run` refuses what MENOS cannot run instead of falling back.

## D12. SDK snapshots are labelled as recordings

The 68 device snapshots shipped with `qiskit-ibm-runtime` are real calibration data of real devices on one
date, so they are a legitimate target source. Each one is marked `sdk-snapshot`, carries its calibration
date and hash, and says it does not run jobs. None is presented as a live device.

## D13. The extension store: one operation at a time, journaled, switched by one rename

`state.json` lists what is installed. An install or update:
1. unpacks into `staging/`;
2. moves the result into a **new** `packages/<id>/<version>/` folder;
3. activates it in a throwaway process;
4. only then rewrites `state.json` (temporary file, `fsync`, `os.replace`).

Until step 4 the old version is what runs. A journal records the operation, and `recover()` at start undoes a
half-done one (tested by killing the process between steps 2 and 4).

Operations are serialised by an OS file lock (`flock` / `msvcrt.locking`), which the OS releases if the
process dies, so a crash never leaves a stale lock. The current and previous versions stay on disk for
rollback. The extension's `data/<id>/` is never touched by an update.

## D14. One service process per extension, started on first use

Lazy activation keeps start-up free of extension cost: no process starts until a service command runs (or
`onStartup` is declared). Separate processes keep one extension's crash from reaching another, or the server.
- A hang is stopped at the call's timeout (120 s by default).
- Three failures in ten minutes mark the extension `crashed` until the person enables or updates it.

Python is not sandboxable in-process, and this is said in SECURITY.md rather than implied otherwise.

## D15. Views in `allow-scripts` frames, their files served with their own policy

The frame has no `allow-same-origin`, so it gets an opaque origin: it cannot read the app, its storage or its
cookies (checked from inside the frame in the running app). Its files carry `connect-src 'none'` and allow
scripts only from the extension's own folder.

Two consequences, both found in the running app:
- The policy must name the address the browser used, so the desktop server passes the `/api` prefix it
  strips (`qaulium_prefix`).
- The files must allow cross-origin embedding (`Cross-Origin-Resource-Policy: cross-origin`), because to an
  opaque-origin frame its own scripts are cross-origin.

## D16. The host's start-up budget: 500 ms with 20 extensions; measured 10 ms

Recovering the store and computing every contribution of 20 installed extensions (7 contributions each), cold,
is a test (`test_startup_cost_with_twenty_extensions_is_within_budget`).
- It measured 285 ms at first.
- Caching the manifest schema's validator and reading `state.json` once per pass brought it to **10.4 ms** on
  this machine.

## D17. Updates: signed static manifests, the system installs, and the whole cycle is a test

The update manifest (`<channel>/studio.json`) and the extension index (`<channel>/index.json`) are signed
documents on any static host. The signature covers a fixed prefix plus canonical JSON, with the same trusted
keys as packages. Checking, downloading and verifying happen in Studio; installing is the system's job:
- `pkexec apt-get install` of the verified `.deb`, with the system's own password prompt;
- deferring to apt when the package came from a repository;
- on Windows, the installer's own wizard.

Studio never writes into its own installation folder.

`packaging/test/update-cycle.sh` builds N and N+1 from the current build, both trusting a throwaway key made
in `out/` and deleted after publishing. It publishes N+1, and in a networkless Ubuntu container: installs
N, makes a run, installs a signed extension from the registry, checks, downloads, verifies, installs N+1
through the app's own route (as root, the container having no password prompt), restarts, and checks that
the version is N+1 and the run and the extension are still there. It passed on Ubuntu 24.04 (2026-11-24).
The repository's key file and the normal build are not changed by it.

## D18. A registry document is refused rather than half-believed

Each of these is refused with its reason, never treated as "no update":
- a document that is unsigned, signed by an unknown key, changed after signing, or written for another
  channel;
- an artifact whose size or sha256 differs from the signed listing (the partial file is deleted);
- an address that is not https, file or loopback http.

An interrupted download resumes with a Range request. A download is refused before it starts when the disk
lacks its size plus 64 MB.

## D19. SDK 0.2: analysis modules, and noise on MENOS through Kraus channels

The five extensions need circuit metrics, schedules, exact state analysis, verification and noisy
simulation. They get them from the SDK (`circuit`, `verify`, `noise`), so no extension keeps its own copy.

Noisy runs use MENOS directly (gate unitaries, `append_channel` with Kraus operators, row-stochastic readout
matrices, `NoiseMethod.Exact`), not Aer. Every supported channel matches the exact density matrix within
TVD 0.015 at 40,000 shots (`tests/unit/test_sdk_analysis.py`). Leakage and crosstalk on qubits a gate does
not touch are refused with the reason.

The SDK went from 0.1.0 to 0.2.0 by additions only. For 0.x, compatibility ranges are written `>=0.1 <1`,
because `^0.1` would exclude 0.2.

## D20. The start-up screen shows only stages the server reports

The bar moves only when a stage line arrives (four stages, one per extension within stage 3), never on a
timer, and it has no looping animation. A failure keeps the screen open as an error view with the one-line
reason, the log path, Safe Mode and Quit, instead of a modal error box that disappears.

The emblem is the app icon's Q mark at 256 px. No SVG exists; the owner decided on 2026-11-24 to keep the
raster mark for now.

First paint was measured at 265 ms, against a 1000 ms budget (checked in the container test).

## D21. Bundled extensions are vouched for by the installation, not a signature

The first-run Extensions step offers the first-party extensions without a network. `scripts/build_studio.py`
puts their packages in `<installation>/extensions-bundled/`, next to `bundled.json`, which lists each
package's size and sha256. A bundled package is installed only through
`POST /v1/extensions/bundled/{id}/install`, and only when:
- its bytes match `bundled.json`;
- every file matches the package's own contents hash.

The store then records it with source `bundled`. That is the one way an unsigned package is installed
outside developer mode. The same bytes offered as a file are refused (`tests/unit/test_bundled_extensions.py`).

Why not sign them? No production key exists (owner decision), and `config/extension-keys.json` ships empty.
The files come with the installer, so whoever could change them could also change Studio's own code.

The step is offered once (`first-run.json` in the extensions folder). It is a dialog in the app, not an
installer page: a `.deb` has no interactive pages. It lists the seven bundled extensions (the five
first-party ones, then OpenQASM and TKET), with Quantum Architect pre-selected. The same list stays under
Extensions → Included. Before installing, the step checks for free space: 4× the package size plus 16 MB.

## D22. Workbench counters around a MENOS run, not during it

MENOS holds the interpreter lock for a whole run, so a thread cannot sample its process during the run.
`qaulium_sdk.engine.run` reads the process (psutil) just before and just after, and reports:
- wall time;
- CPU time and CPU time per wall second;
- resident memory and its change;
- threads;
- I/O.

Peak memory is the process's peak so far, labelled as such: Linux `ru_maxrss`, Windows peak working set.
MENOS's own figures (engine, reason, execute and sample time, state bytes) are shown beside them.

## D23. The SDK hands over circuit objects; composite gates are expanded for MENOS

Qiskit's OpenQASM 3 reader is a Python ANTLR parser. Reading back a compiled Shor-15 for a 127-qubit device
(151,527 operations) took about 30 s, while the compile itself took 0.63 s. So `qstudio_api.qeg.observe`
also returns the Qiskit circuit objects to a caller in the same process, and `workload.stages` uses them.
The QEG document, which keeps its OpenQASM and the layout, is unchanged. Measured on this machine (16
CPUs), Profiler on Shor-15: 34 s before, 7.7 s after.

Studio's composite gates (oracles, modular multipliers) carry a definition but no matrix, and MENOS's
converter needs one of the two. `engine.run` expands definitions, which is exact, until the circuit
converts, at most 8 levels, and reports how many it expanded. The Debugger now steps the Monte Carlo and
Shor templates. Its state agrees with exact linear algebra to a fidelity of 1 − 10⁻¹².
