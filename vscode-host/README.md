# Qaulium Studio Node.js extension host

Runs VS Code extensions (CommonJS) in a separate Node process and gives them a real implementation of the `vscode`
API. Zero npm dependencies; Node 22 standard library only. Protocol and error codes: `docs/extension-system/CONTRACTS.md`
section B. The compatibility table: `lib/vscode/support.js` (contract E).

## How it runs

```text
node --permission \
  --allow-fs-read=<host dir> --allow-fs-read=<extension dir> ... --allow-fs-read=<workspace> --allow-fs-read=<storage> \
  --allow-fs-write=<workspace> --allow-fs-write=<storage> \
  [--allow-child-process] --allow-worker --max-old-space-size=<MB> vscode-host/host.js
```

* Node 22.18 takes ONE path per `--allow-fs-*` flag. A comma separated list is not split and the host fails to start.
* `--allow-worker` is needed for the watchdog thread (see below). Without it the host runs and `init` reports
  `watchdog: false`.
* stdin/stdout carry newline-delimited JSON. stdout is reserved for the protocol: `console.*` and stray
  `process.stdout.write` calls from extensions become `log` notifications.
* Requests are processed concurrently; `document` requests are serialised (order matters). Every request has a
  timeout (`init.timeoutMs`, default 10 s, or `params.timeoutMs`); activation uses `activationTimeoutMs`.
* `init` also accepts (all optional): `settings` (backend setting values), `timeoutMs`, `activationTimeoutMs`,
  `uiTimeoutMs` (how long a prompt waits for the UI, default 30 s), `slowMs` (default 200), `hardBlockMs`.

Protocol additions beyond contract B (all additive): requests `setConfiguration {settings}`, `startupFinished`, `stats`,
`uiReply {requestId, value}` (also accepted as a notification), `provideHover|Definition|References|DocumentSymbols`;
`document` ops `save`; notification `slow {extension, what, ms, fatal?}`; `notification` messages carry a `kind`
(`quickPick`, `inputBox`, `progress`, `configuration`, `applyEdit`, `openExternal`, `revealRange`, `decorations`) and, for
prompts, a `requestId` the UI answers with `uiReply`. Completion `kind` is the VS Code enum name (`kindValue` holds the number).

## Layout

| File | Purpose |
|---|---|
| `host.js` | entry: stdio loop, console redirection, process-level error handlers |
| `lib/host-core.js` | request handlers, activation, activation events, providers, commands, stats |
| `lib/extension.js` | per-extension record, `ExtensionContext`, Mementos, disposal of every registration |
| `lib/loader.js` | `require('vscode')` per extension, gated built-ins, ESM detection |
| `lib/sandbox.js` | permission gates, env filter, security model (read the header comment) |
| `lib/watchdog*.js` | worker thread that kills a host whose event loop is blocked |
| `lib/vscode/*.js` | the API: `types`, `uri`, `documents`, `ns-*` namespaces, `support` table |

## Support table (summary)

`lib/vscode/support.js` lists 261 members: 143 `full`, 28 `partial`, 90 `unsupported` (`npm run support-table` prints it as
JSON; the test run also writes `tests/extension-system/test-results/node-support-table.json`). Anything not listed is
`unsupported`. Every unsupported member throws `UnsupportedApiError` (`code: 'UNSUPPORTED_API'`, message
`vscode.<ns>.<member> is not supported by Qaulium Studio: <reason>`) on access and sends an `unsupported` notification once
per extension and member. `in` checks (`'createWebviewPanel' in vscode.window`) return false rather than throwing.

* full: Uri, Position/Range/Selection and the other value types, events and cancellation, `commands`, `workspace`
  (configuration, documents, `fs`, `findFiles`, `applyEdit`), `window` (messages, quick pick, input box, status bar, output and
  log channels, progress, tree views, editors), `languages` (completion, code actions, formatting, hover, definition,
  references, symbols, diagnostics), `extensions`, `env`, `l10n`.
* partial: debug and task provider registrations (recorded as metadata only), events that never fire (file watchers, terminals,
  selection changes), decoration types (forwarded as notifications).
* unsupported: webviews, terminals, debug sessions, task execution, authentication, scm, notebooks, chat, lm, tests,
  comments, secrets, snippets insertion, custom editors, other language-feature providers (no LSP client).
* ESM-only extensions (`"type": "module"`, `.mjs`, or `import`/`export` in a CommonJS-named entry) fail activation with
  `ACTIVATION_FAILED` and a message telling the author to ship a CommonJS bundle.

## Security model and its honest limits

Full text: header of `lib/sandbox.js`. Summary:

1. The boundary is the OS process plus `node --permission`: file reads and writes outside the granted paths fail with
   `ERR_ACCESS_DENIED` from the runtime, child processes are denied unless `--allow-child-process`, and the heap is capped.
   Tests run the real host under these flags and assert the denials. Node 22 has no network switch.
2. In-process guards, defence in depth only: `child_process`/`worker_threads`/`cluster` need the `process` grant,
   `net`/`http(s)`/`http2`/`tls`/`dgram`/`dns` and global `fetch`/`WebSocket` need `network`, otherwise
   `PermissionDeniedError` (`PERMISSION_DENIED`, names the permission). `env.openExternal` needs `network`.
   `process.env` is an allow-listed copy without token/secret/key-like names. `process.exit()` in extension code throws.
3. Attribution: a `require()` is attributed by the calling file's path (exact). `fetch`/`WebSocket`/`process.exit` use
   AsyncLocalStorage, which follows promises and timers started by the extension but not native threads or code another
   extension calls on its behalf. A hostile extension can bypass the in-process guards (`process.binding`, `dlopen`,
   `module.constructor._load`, `require.cache`). Requiring paths outside the extension folder is NOT blocked in process.
   Without `--permission` there is no OS boundary. Treat the in-process layer as protection against honest mistakes.
4. A synchronous infinite loop cannot be interrupted in JavaScript. The watchdog thread notices the stalled loop after
   `hardBlockMs` (default = `timeoutMs`, minimum 1 s), answers the running request with `TIMEOUT`, sends a fatal `slow`
   notification and terminates the process; the supervisor restarts it. Shorter stalls (> 200 ms) produce `slow`
   notifications naming the extension. Heap exhaustion kills the process; the supervisor sees the exit.
5. Extensions are not isolated from each other in memory (one process); a crash or loop in one takes the host down.

## Tests

```text
cd vscode-host
npm test            # unit (test/), compatibility and security suites (spawn the real host)
npm run test:perf   # writes tests/extension-system/test-results/node-performance.json
```

Fixture extensions are generated by `test/fixtures/_generate.js` (`node test/fixtures/_generate.js test/fixtures`).
