# Testing

Status: how the desktop edition and its extensions are tested. Every command here was run for this
release. CI on GitHub is blocked (CLAUDE.md), so the local run is what counts.

## Everyday

```text
uv run pytest -m "not slow"                       # backend unit tests (≈2,700; 7 minutes on 16 CPUs)
cd frontend && npm run type-check && npx vitest run && npx biome lint src dev ../packages/q-orbs/src ../packages/q-sim-render/src
uv run python scripts/contracts.py check          # frozen API, schemas, CLI, DB, config keys
uv run python scripts/check_naming.py --check     # also: check_mocks, check_banned_names
uv run python scripts/sync_extension_ui.py --check
```

## The extension platform (spec §9)

| What | Where |
|---|---|
| Install, update with menu changes, downgrade, uninstall, hot-loading, malformed manifest, an invalid contribution isolated, duplicate commands, engines range, dependencies, consent, activation crash with rollback, service crash and restart, Safe Mode, an install killed midway, two installs at once, user data kept, no stale menu entries after an update | `tests/unit/test_ext_store.py`, `test_ext_api.py`, `test_ext_package.py` |
| Security: bad hash, bad signature, tampered package, path traversal, oversized package, unsigned outside developer mode | `test_ext_package.py`, `test_ext_store.py` |
| Security: a view cannot reach the app, its storage or the network | probe inside a real frame (M3, recorded in DECISIONS); CSP `connect-src 'none'` checked in `test_ext_api.py` |
| Bundled extensions: real sizes, Architect pre-selected, hash checked, a changed file refused, the same bytes from a file refused | `test_bundled_extensions.py` |
| Updates: newer, skipped, later, below the minimum, tampered, foreign key, resumed download, wrong hash, no disk space, no identifying headers, apt deferral | `test_updates.py`; the whole cycle in `packaging/test/update-cycle.sh` |
| The start-up screen: stage order, failure view, Safe Mode, reduced motion, first paint | `packaging/test/splash-page.mjs`, `packaging/test/in-container.sh` |

## The extensions (spec §7, §8)

`tests/unit/test_first_party_extensions.py` installs all seven as signed `.qext` files with a throwaway
key and calls them through their own service processes. It checks:
- every command answers on the GHZ workflow;
- answers against exact computation:
  - the debugger's state;
  - noisy MENOS distributions against density-matrix evolution in Qiskit;
  - the error budget against the target's own errors;
  - T-count;
  - the surface-code distance from the cited formula;
  - Profiler metrics and Observatory passes against the compile;
  - OpenQASM round trips and both readers agreeing;
  - TKET results equal to their source;
- composite gates;
- reliability across runs on real MENOS counts;
- **the §8 chain**: Architect → Observatory → Profiler → Debugger → Reliability describe one compile.

`tests/unit/test_honesty.py`:
- the capability matrix is complete and cites only existing MENOS requests;
- every estimate is marked and rendered with the word "estimate";
- no demo data;
- technology templates without values.

No test uses mocked results.

## Installers

```text
scripts/test-deb.sh 22.04 24.04          # clean containers, network off: install, start, simulate, extensions, window, remove
packaging/test/update-cycle.sh           # publish N+1 to a local registry → notice → download → verify → install → restart
```

The container test installs the seven bundled extensions from the `.deb` and runs one command of each.
The Windows `.exe` is built but **not tested on Windows**.

## Performance (measured, this machine: 16 CPUs, Linux 7.0)

| | value |
|---|---|
| server ready, no extensions / seven installed | ≈1.72 s / ≈1.73 s (loading seven: 9 ms) |
| Profiler / Observatory / Debugger state / error budget, GHZ (8 instructions) | 0.14 / 0.03 / 0.57 / 0.07 s |
| same, qDRIFT (2 qubits, 6,002 instructions) | 0.47 / 0.42 / 0.40 / 0.41 s |
| same, Monte Carlo (9 qubits, 415 instructions) | 1.08 / 0.62 / 0.25 / 0.89 s |
| same, Shor-15 (12 qubits, 273 instructions, 151k after compiling for a 127-qubit device) | 7.69 / 3.84 / 0.53 / 5.71 s |

Timings are in-process. An extension's first command also starts its service process; the container test prints first-call times from the installed app. Targets:
`sdk:fake_brisbane`, level 1.
