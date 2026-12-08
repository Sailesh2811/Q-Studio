# Architecture: the desktop app and its extensions

Status: **Beta** (0.9.0-beta.1). This page covers the desktop app and its extension platform. The Build
Factory, run pipeline and backends are in docs/architecture/overview.md.

## Processes

```text
 Electron (desktop/main.js)
 ├─ start-up screen (desktop/splash)        reads QAULIUM_STUDIO_STAGE n/4 lines, then closes
 ├─ main window ── React app (frontend/dist)
 │    └─ extension views: <iframe sandbox="allow-scripts">, one per open view
 │         └─ postMessage bridge ─► extension-frame.tsx ─► permission check ─► /api/…
 └─ Python server (bundled CPython 3.12: python -m qstudio_api.desktop)
      ├─ /api: runs, targets (QTD), execution graphs (QEG), settings, updates, extensions
      ├─ MENOS (in-process) and the compilers
      └─ extension services: one child process per extension (qstudio_ext.service)
           └─ JSON lines over stdio; SDK calls gated by the extension's permissions
```

## Data model shared by everything

```text
 workflow graph ─► Build Factory ─► IR (qstudio-ir/v0.4) ─► compile ─► run on MENOS
                                       │                     │            │
                                       ▼                     ▼            ▼
                               QTD (qaulium-qtd/v1)    QEG (qaulium-qeg/v1): source, passes,
                               a target's description  compiled program + layout, run, results
```

Extensions read and produce only these documents, through `qaulium_sdk` (service side) or
`@qaulium/ext-sdk` (views). No extension keeps its own circuit format, target format or simulator. For a
compile in its own process, the SDK hands over Qiskit circuit objects directly; reading back the QEG's
OpenQASM is slow for large circuits (D23 in DECISIONS).

## Extension lifecycle

```text
 .qext (zip, CONTENTS.sha256, SIGNATURE)
   │  from a file, the registry (signed index) or the installation's bundled folder (bundled.json)
   ▼
 receive ─► plan (blockers, permissions) ─► consent ─► store.install
                                                        ├─ staging → os.replace, journal, previous version kept
                                                        └─ activation check in a service process
 contributions (commands, menus, views, settings, keybindings, status items) ─► the app reloads its menus
```

The trust rules: a signature from a key in `config/extension-keys.json` (empty in this build), or
developer mode (unpacked, with a banner), or the bundled route, where the installation vouches by hash
(D21). docs/extensions/SECURITY.md says what this does not protect against.

## Network

Three uses, all off until you set them:
- update checks;
- registry browsing;
- downloads you start.

They share one address setting. Nothing else in the app or its extensions connects anywhere. Extension
views have `connect-src 'none'`.
