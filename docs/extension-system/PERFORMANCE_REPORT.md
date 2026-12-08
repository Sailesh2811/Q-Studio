# Performance report

Machine: Windows 11, 8 logical CPUs (Intel Core i5-10300H), Node v22.18.0, with other work running on it. Numbers are from
`tests/extension-system/test-results/node-performance.json` (synthetic fixtures, `npm run test:perf` in `vscode-host/`) and
`tests/extension-system/test-results/real-extension-performance.json` (the real packages, produced by
`tests/extension-system/performance/measure_real_extensions.py`). They describe this machine on one day, not a guarantee.

## 1. The real extensions (Open VSX, through REST, in the sandboxed host)

| Measure | Result |
|---|---|
| Marketplace search (live Open VSX, 11 results) | 322 ms |
| Extension details (live, with README/versions) | 1.10 s |
| Install, per extension (download + sha256 + validate + extract + register) | markdownlint 1.37 s, ESLint 2.12 s, npm IntelliSense 1.03 s, .NET Install Tool 2.98 s, Firefox Debug 0.94 s, C/C++ Themes 0.85 s |
| Host start with six real extensions installed | 508 ms |
| markdownlint, first diagnostics (includes activation) | 276 ms |
| markdownlint, repeat diagnostics (40 documents) | median 11.7 ms, p95 16.5 ms, max 20.0 ms |
| Host memory with six real extensions loaded | 98 MB |
| Disable / enable / uninstall | 12 ms / 193 ms / 13 ms |

Install time is dominated by the network and by Open VSX. The first call for a language pays for activation once.

## 2. The host in isolation (synthetic CommonJS fixtures)

| Measure | Result |
|---|---|
| Cold start (7 runs) | median 100 ms, max 117 ms |
| Activation per extension | 13.0 ms (1 loaded), 5.3 ms mean / 12.5 ms p95 (10), 4.6 ms mean / 6.0 ms p95 (50) |
| Command round trip, 2000 calls | p50 0.14 ms, p95 0.30 ms, p99 0.55 ms, max 3.3 ms, about 5,800 calls per second |
| 10,000 diagnostic `set` calls | 43 ms (10,102 notifications) |
| 10,000 document change requests | 411 ms; heap 8.5 MB to 15.0 MB, RSS 65 MB to 85 MB |
| 2,000 open documents with 10 extensions | 0.19 ms per open, completion 2 ms, close 265 ms total, 0 left open |
| RSS with 1 / 10 / 50 loaded extensions | 64 / 72 / 74 MB |

## 3. Overhead on the rest of Studio
* No extension code runs in the API process. The API's added cost is the router and, only while a host runs, one pipe reader.
* The regression suite (`tests/extension-system/regression/`, 18 tests) shows the Build Factory produces byte-identical IR for
  every fixture graph with the host running, and that existing routes answer identically before and after the whole lifecycle.
* The frontend adds a polling bridge for contributions (no revision field in the contract; recorded as CG-6) only while the
  Extensions UI or the editor needs it.

## 4. Not measured
* Large workspaces (thousands of files) with a real language server: not measured; ESLint was tested on a one-file workspace.
* CPU use of a busy real extension over time (a single CPU sample reading of about 100% appeared while a language server was
  starting; not analysed).
* Linux and macOS.
