# Bug tracker: VS Code-compatible extension system

Every bug found while building and testing the extension system. Status is `resolved` only when the fix exists AND a test
that fails without it passes. Fields per bug: ID, description, root cause, affected component, severity, resolution,
files modified, tests performed, test result, status. Per-area source logs are in `test-results/bugs-*.md`.

**Totals: 33 recorded bugs, 33 resolved** (the rest are open limitations listed in KNOWN_LIMITATIONS.md).

## Index

### Integration (lead) (14 bugs)
- INT-001 markdownlint could not activate: `vscode.CustomExecution` missing
- INT-002 ESLint could not activate: ~40 VS Code types/members the language client needs
- INT-003 .NET Install Tool could not activate: `vscode.env.createTelemetryLogger`
- INT-004 Every install from the UI was refused: the dialog asked for a permission the backend does not have
- INT-005 The VSX routes were public (no principal required)
- INT-006 The Node host could outlive the API
- INT-007 Gate false positives for new first-party code
- INT-008 Support-table drift was a manual step
- INT-009 Auto Update was a stored flag that nothing ever ran
- INT-010 Every category chip was a no-op (and looked pressed)
- INT-011 All category counts were 0
- INT-012 The Productivity category (and Recommended) showed obscure extensions
- INT-013 "Unsupported" was shown for extensions whose newest release needs a newer VS Code, although an older release installs
- INT-014 Installed VS Code extensions were only visible under the Marketplace tab

### Backend (5 bugs)
- BUG-B001 Supervisor restart hangs (init times out after a crash or on lazy start)
- BUG-B002 Open VSX client accepted any https registry host
- BUG-B003 Compat status could not be `unknown`
- BUG-B004 Support table differed from the Node host's table
- BUG-B005 Search `offset` taken from the registry's echo

### Node host (5 bugs)
- BUG-N001 `Uri.file` / `fsPath` Windows separators: module failed to load
- BUG-N002 `Position.translate()` and `Position.with()` without arguments threw TypeError
- BUG-N003 `**/` glob did not match absolute-path targets (document selector `{pattern}` never matched)
- BUG-N004 Host died at start-up under `--permission` when paths were passed as one comma separated list
- BUG-N005 Test expectations that did not match real behaviour (4 cases)

### Frontend (0 bugs)

### Native extensions (9 bugs)
- BUG-N001 GCC 10 JSON diagnostics mangle Windows paths
- BUG-N002 Qualified constructors and destructors outside the class were not indexed
- BUG-N003 `operator[]` (and other operators ending in a bracket) were not indexed
- BUG-N004 Hover found no documentation for a templated class
- BUG-N005 Generated `build/` folders were indexed
- BUG-N006 The linter answered "no problems" for a payload without text
- BUG-N007 The pack called a fresh, empty store "unknown"
- BUG-N008 The pack's range checker rejected short comparators (`>=1.2 <2`)
- BUG-N009 plan-install through the host rejected its own `platform` option


---

# Source: bugs-integration.md

# Integration bugs (found by running the real UI, backend, host and real Open VSX packages together)

These were found by the lead during integration, not by any single component's tests. Each was fixed and re-verified
by a test that fails without the fix.

## INT-001 markdownlint could not activate: `vscode.CustomExecution` missing
- Description: the real DavidAnson.vscode-markdownlint (Open VSX 0.63.1) failed at activation: "vscode.CustomExecution is not supported".
- Root cause: the host shim had `Task`, `ShellExecution`, `ProcessExecution` but not `CustomExecution` or `TaskGroup`, which extensions construct while only *describing* tasks.
- Component: `vscode-host/lib/vscode/types.js`, `support.js`
- Severity: high (the flagship reference extension did not run)
- Resolution: added both as metadata types. Running a task stays unsupported (`tasks.executeTask` throws `UnsupportedApiError`).
- Files modified: `vscode-host/lib/vscode/types.js`, `vscode-host/lib/vscode/support.js`, `backend/qstudio_ext/qstudio_ext/vsx/support_table.py` (regenerated)
- Tests performed: `test_markdownlint_runs_in_the_sandboxed_host_and_reports_real_rule_violations` (real package, 9 real diagnostics), host `types-extra.test.js`
- Test result: pass
- Status: resolved

## INT-002 ESLint could not activate: ~40 VS Code types/members the language client needs
- Description: the real dbaeumer.vscode-eslint failed in turn on `CodeLens`, `CallHierarchyItem`, `LogLevel`, `LanguageStatusSeverity`, `window.tabGroups`, workspace file/notebook events, `languages.createLanguageStatusItem`.
- Root cause: vscode-languageclient subclasses and registers against a wide slice of the API; the shim had 114 fewer members.
- Component: `vscode-host/lib/vscode/*`
- Severity: high
- Resolution: implemented the data types faithfully (incl. a real `SemanticTokensBuilder`, `CancellationError`), and the event/model members as honest *partial* (accepted but never fired / always empty) with the reason recorded in the support table. Nothing was marked `full` unless it behaves fully.
- Files modified: `vscode-host/lib/vscode/types.js`, `ns-workspace.js`, `ns-window.js`, `ns-languages.js`, `support.js`, `support_table.py`
- Tests performed: `test_eslint_real_language_server_reports_real_lint_errors` (real extension + real language server + real eslint: 6 real diagnostics), `types-extra.test.js` (6 tests), table-vs-implementation test
- Test result: pass
- Status: resolved (but see KNOWN_LIMITATIONS: ESLint cannot lint under the OS sandbox)

## INT-003 .NET Install Tool could not activate: `vscode.env.createTelemetryLogger`
- Description: activation failed on the telemetry API.
- Root cause: marked unsupported although a faithful no-op is possible: Studio collects no telemetry.
- Component: `vscode-host/lib/vscode/ns-misc.js`
- Severity: medium
- Resolution: returns a logger that records and sends nothing and reports usage/errors disabled; the extension's sender is never called. Table: `partial`.
- Files modified: `ns-misc.js`, `support.js`, `support_table.py`
- Tests performed: `test_dotnet_install_tool_activates_unsandboxed_and_is_refused_by_the_sandbox`
- Test result: pass
- Status: resolved

## INT-004 Every install from the UI was refused: the dialog asked for a permission the backend does not have
- Description: the install dialog listed "workspace.read"; the backend answered 422 "unknown permission(s) ['workspace.read']". Found only by driving the real UI against the real backend.
- Root cause: contract gap (frontend CG-1): the backend's details response did not list the permissions a package needs, so the UI fell back to "all permissions", and its fallback list contained one the backend does not define.
- Component: `frontend/.../vsx/model.ts`, `install-dialog.tsx`, `frontend/src/lib/api/vsx.ts`, `backend/qstudio_api/qstudio_api/vsx_api.py`
- Severity: critical (the headline feature failed for every real user)
- Resolution: (1) fallback list now equals the backend vocabulary; (2) the backend details response lists `permissions` (+ `permissionsFinal`); (3) because the true need is known only after the download scan, a `permission_required` answer now returns the person to the consent step listing the newly found permissions and asks again (consent is never carried over); (4) a contract test fails if the two vocabularies diverge.
- Files modified: `model.ts`, `install-dialog.tsx`, `vsx.ts`, `vsx_api.py`, tests
- Tests performed: `marketplace.test.tsx` (re-consent flow), `test_frontend_backend_contract.py` (4), `test_details_list_the_permissions...`, and the live UI flow (search, details, consent, re-consent, install, disable, enable, uninstall)
- Test result: pass
- Status: resolved

## INT-005 The VSX routes were public (no principal required)
- Description: mounted without the principal dependency, anyone able to reach the API could install and run extensions. `test_security.py` failed 25 routes.
- Root cause: `make_router` has no auth of its own; the mount omitted `dependencies=[Depends(current)]`.
- Component: `backend/qstudio_api/qstudio_api/main.py`
- Severity: critical (remote code execution surface)
- Resolution: mounted with `dependencies=[Depends(current)]`; the router also declares its full `/v1/vsx` prefix like every other router (the security test reads route paths); the cross-org probe body gained `version` and `enabled` so the new routes reach their ownership check instead of a 422.
- Files modified: `main.py`, `vsx_api.py`, `tests/unit/test_security.py`
- Tests performed: `tests/unit/test_security.py` (246 pass)
- Test result: pass
- Status: resolved

## INT-006 The Node host could outlive the API
- Description: no shutdown hook; stopping the API left the `node` child running.
- Root cause: the router owned the host but nothing stopped it.
- Component: `vsx_api.py`
- Severity: medium
- Resolution: `shutdown` handler stops the host.
- Tests performed: `test_security`/`test_vsx` suites; manual stop/start of the real API
- Test result: pass
- Status: resolved

## INT-007 Gate false positives for new first-party code
- Description: `check_mocks` flagged the category keyword list ("ai", "gpt", "claude") as an AI-feature stub; `check_naming` read camelCase setting keys (`qaulium.cpp-tools.cStandard`) as domains.
- Root cause: gate patterns written before these names existed.
- Component: `scripts/mock_allowlist.txt`, `scripts/check_naming.py`
- Severity: low
- Resolution: reviewed allow-list entry with a reason; naming allow-list accepts mixed-case segments after a known extension id.
- Tests performed: `test_mock_markers.py`, `test_check_naming.py`, both gate scripts
- Test result: pass
- Status: resolved

## INT-008 Support-table drift was a manual step
- Description: the Python copy of the VS Code API table had to be hand-pasted after each host change; one hand edit glued two names together and broke a host test.
- Root cause: no tooling.
- Component: `scripts/regen_vsx_support_table.py` (new), `support_table.py`
- Severity: low
- Resolution: `scripts/regen_vsx_support_table.py` regenerates from the host and has a `--check` mode; the existing cross-check test remains.
- Tests performed: host suite (129), compat test comparing both tables
- Test result: pass
- Status: resolved

## INT-009 Auto Update was a stored flag that nothing ever ran
- Description: the UI and API let a person turn Auto Update on, and the flag was saved, but no code ever performed an update.
- Root cause: the store implemented `update` and the flag, but no runner or scheduler called them (a button that did nothing, which the brief forbids).
- Component: `backend/qstudio_api/qstudio_api/vsx_api.py`
- Severity: medium
- Resolution: `auto_update_all()` (manual `POST /v1/vsx/auto-update/run` plus a background pass every 6 hours, started on API startup and stopped on shutdown). Pinned extensions are skipped; an update is installed with the permissions already granted, so a version needing more is refused with `permission_required` and reported, never silently widened; failures are logged with a traceback, not swallowed.
- Files modified: `vsx_api.py`, `contracts/openapi-control.json`, `docs/reference/api.md`
- Tests performed: `functional/test_vsx_auto_update.py` (flagged updates and unflagged does not; pinned skipped; no newer version; permission-widening refused then allowed after explicit grant; the background loop updates on its own and stops cleanly)
- Test result: pass (5/5)
- Status: resolved

## INT-010 Every category chip was a no-op (and looked pressed)
- Description: clicking a category in the marketplace (Productivity, Linters...) did not filter anything in Browse or Recommended, and the chip looked selected.
- Root cause: contract mismatch hidden by a test mock. The UI keyed chips on `id`, but the real `/categories` reply has `name` and no `id`; `undefined === undefined` made every chip "pressed" and the click set the category to `undefined`.
- Component: `frontend/.../vsx/marketplace.tsx`, `model.ts`, `backend/qstudio_api/qstudio_api/vsx_api.py`
- Severity: high (the category browsing the brief asks for did not work)
- Resolution: the backend now sends `id` as well as `name`; the UI uses one `categoryKey()` that accepts either; the unit-test mock now has the REAL reply shape.
- Files modified: `marketplace.tsx`, `model.ts`, `vsx_api.py`, `marketplace.test.tsx`, `test_vsx_recommended.py`
- Tests performed: new test (chip click sends the category, aria-pressed reflects the selection, second click clears it); backend asserts `id == name` for all 20; live UI check (request `/v1/vsx/recommended?category=Productivity` observed, 12 items shown)
- Test result: pass
- Status: resolved

## INT-011 All category counts were 0
- Description: the category chips showed "(0)" for every category although Open VSX has thousands of extensions (847 for Productivity).
- Root cause: `/categories` counted only INSTALLED extensions.
- Component: `backend/qstudio_api/qstudio_api/vsx_api.py`
- Severity: medium (the marketplace looked empty)
- Resolution: live totals from the registry, fetched in parallel and cached for 15 minutes. A category that maps to an Open VSX category uses it; the rest are a keyword search and are labelled `countKind: "keyword"` (approximate). If the registry cannot be reached the count falls back to installed and says `countKind: "unavailable"`; a number is never invented.
- Files modified: `vsx_api.py`
- Tests performed: `test_category_counts_come_from_the_registry_not_from_what_is_installed`, `test_when_the_registry_is_unreachable_counts_fall_back...`, live check (Productivity 847, Quantum Computing 68)
- Test result: pass
- Status: resolved

## INT-012 The Productivity category (and Recommended) showed obscure extensions
- Description: browsing Productivity listed obscure, mostly AI-tool extensions first; the Recommended tab was only a rating-sorted search.
- Root cause: Open VSX has no "Productivity" category, so the search was free text sorted by relevance; Recommended had no curation.
- Component: `vsx_api.py`, `config/vsx_recommended.yaml` (new), `qstudio_ext/vsx/recommended.py` (new), `use-vsx-data.ts`
- Severity: medium
- Resolution: (1) a category with nothing typed asks the registry for most-downloaded first; (2) a curated list (ids and one-line reasons only, validated, 11 categories, 12 for Productivity) whose details are always fetched live; an id that is not on Open VSX is reported as unavailable, never shown with invented details; (3) the Recommended tab shows it, follows the category chip, and falls back to a search when text is typed; (4) the card shows the curator's reason.
- Files modified: as listed, plus `marketplace.test.tsx`, `test_vsx_recommended.py`
- Tests performed: 23 backend tests (loader validation incl. bad YAML, unknown category, bad ids, duplicates, size limits; live-details shape; missing id reported; installed flag; merged list; sort requested), 5 frontend tests, live UI check
- Test result: pass
- Status: resolved

## INT-013 "Unsupported" was shown for extensions whose newest release needs a newer VS Code, although an older release installs
- Description: Error Lens, Code Spell Checker and Prettier were labelled unsupported on their cards.
- Root cause: the label described only the newest release; install already walks back through the ten newest releases to find one that fits this host.
- Component: `vsx_api.py` (`decorate`, details)
- Severity: low (misleading, not blocking)
- Resolution: the card says the newest release needs a newer VS Code and that the newest older release that fits is installed, if any (status `unknown`); details name the exact release that will be installed (`compatibleVersion`).
- Tests performed: existing compatibility tests; live details for the three extensions
- Test result: pass
- Status: resolved

## INT-014 Installed VS Code extensions were only visible under the Marketplace tab
- Description: an extension installed from Open VSX appeared only inside Extensions > Marketplace; the Extensions page's own Installed list (the one people look at) did not list it, so it looked like nothing had been added.
- Root cause: the VS Code system was built as a separate tab and never joined the page's Installed list.
- Component: `frontend/src/components/extensions/extensions-page.tsx`, new `vsx/vscode-installed.tsx`
- Severity: high (the feature was effectively invisible)
- Resolution: the Installed list now has a "VS Code extensions (n)" group beside the Qaulium ones (selecting one opens the same details with enable, disable, update, uninstall, settings, logs); the tab count adds both. A read error for the VS Code list is shown in the list, not hidden, and the Qaulium list keeps working. A "Install all recommended..." prompt on the page installs the curated set in one step.
- Files modified: `extensions-page.tsx`; new `vscode-installed.tsx`, `install-all.ts`, `install-all-dialog.tsx`
- Tests performed: `extensions-page-vscode.test.tsx` (6), `install-all.test.ts` (13), `install-all-dialog.test.tsx` (11); a mutation check (making the review step grant permissions to everyone) failed 5 tests; live UI check on the real backend (6 already-installed extensions listed, prompt shown, dialog lists the 22 not yet installed, Install disabled until acknowledged)
- Test result: pass
- Status: resolved

## Design rule recorded with INT-014: bulk install never grants permissions in bulk
"Install all recommended" installs each extension with NO permissions first. An extension that needs some is refused by the server (`permission_required`, naming exactly what) and is only retried, with exactly those permissions, if the person ticked that extension in a review step where nothing is ticked by default. Skipped ones are listed, not silently dropped.

## Open limitations found (not bugs; see KNOWN_LIMITATIONS.md)
- LIM-1 ESLint and the .NET Install Tool cannot do their work inside the OS permission sandbox (they read directories above the workspace). The sandbox is not weakened to make them work; tests pin the behaviour.
- LIM-2 Microsoft C/C++, C/C++ DevTools, C/C++ Extension Pack are not on Open VSX and are proprietary: not downloaded; Qaulium equivalents built.
- LIM-3 Firefox Debug / Edge DevTools: debug adapters are not run (no DAP client); Edge also requires a newer VS Code API than the host claims.


---

# Source: bugs-backend.md

# Backend bugs (VS Code extension system: `qstudio_ext/vsx`, `qstudio_api/vsx_api.py`)

Test command: `.venv/Scripts/python.exe -m pytest tests/extension-system -q -p no:randomly --no-header --tb=short`
(isolated env: `tests/extension-system/runenv.sh`, plus `conftest.py` which redirects HOME/APPDATA/QSTUDIO_* to a temp dir).

## BUG-B001 Supervisor restart hangs (init times out after a crash or on lazy start)
- Description: after a host crash, or on the first `request()` of a never-started supervisor, `init` timed out (15 s) and the restart failed.
- Root cause: `ensure_running()` holds the supervisor `RLock` while `start()` waits for the `init` reply; the stdout reader thread needed the same lock to deliver the reply, so it blocked until the timeout.
- Component: `qstudio_ext/vsx/supervisor.py`
- Severity: high
- Resolution: a separate `_plock` guards only the pending-request table; the reader never needs the main lock.
- Files modified: `supervisor.py`
- Tests performed: `test_crash_then_restart_with_backoff_and_reload`, `test_restart_budget_exhausted`, `test_request_without_start_starts_lazily_and_explicit_restart`, `test_widening_grants_restarts_with_wider_flags`
- Test result: pass (4 failed before the fix, 11/11 supervisor tests pass after)
- Status: resolved

## BUG-B002 Open VSX client accepted any https registry host
- Description: `OpenVsxClient("https://evil.example.com/api")` was accepted, so the "only open-vsx.org" rule was not enforced for the base URL.
- Root cause: the base URL's host was always added to the allow-list.
- Component: `qstudio_ext/vsx/openvsx.py`
- Severity: high (security)
- Resolution: the base host is added only together with `allow_insecure_loopback=True` (the test mode); otherwise it must be in the allow-list (`open-vsx.org`, `openvsx.eclipsecontent.org`, subdomains). Every redirect hop is re-checked.
- Files modified: `openvsx.py`
- Tests performed: `test_only_https_and_registry_hosts`, `test_redirect_to_foreign_host_refused`
- Test result: pass
- Status: resolved

## BUG-B003 Compat status could not be `unknown`
- Description: an extension using dynamic access (`vscode[x]`) or analysed without its files was reported `partial`, never `unknown`.
- Root cause: the informational reasons ("dynamic access", "content not available") were appended to `reasons` before the status decision, and any reason forced `partial`.
- Component: `qstudio_ext/vsx/compat.py`
- Severity: medium
- Resolution: informational notes are kept apart and added after the verdict; truncated scans also give `unknown`.
- Files modified: `compat.py`
- Tests performed: `test_dynamic_access_makes_status_unknown`, `test_no_package_dir_gives_unknown`
- Test result: pass
- Status: resolved

## BUG-B004 Support table differed from the Node host's table
- Description: `SUPPORTED_API` in Python was written independently of `vscode-host/lib/vscode/support.js`; contract E requires them to be identical.
- Root cause: two hand-written copies.
- Component: `qstudio_ext/vsx/compat.py`
- Severity: medium
- Resolution: the Python table is now `vsx/support_table.py`, generated from `node vscode-host/test/print-support.js`; a test fails if they drift.
- Files modified: `compat.py`, `support_table.py` (new)
- Tests performed: `test_table_identical_to_node_host`
- Test result: pass
- Status: resolved (regenerate `support_table.py` whenever `support.js` changes)

## BUG-B005 Search `offset` taken from the registry's echo
- Description: against the live Open VSX, `offset=5` returned `offset: 0` in the body, so paging UIs would loop.
- Root cause: the client trusted the registry's echoed `offset`.
- Component: `qstudio_ext/vsx/openvsx.py`
- Severity: low
- Resolution: the client returns the offset that was requested.
- Files modified: `openvsx.py`
- Tests performed: `test_search_markdownlint` (network)
- Test result: pass
- Status: resolved

## Known limitations (not bugs; documented in code)
- Registry signatures (`.sigzip`) are checked for presence only (`unsigned` policy), not cryptographically verified.
- `/install-vsix` parses multipart in memory (no `python-multipart` in the venv); cap 100 MB.
- Compat scan is static (see the `compat.py` docstring): dynamic `vscode[...]` access is reported as `unknown`.
- Node's permission model has no network switch; `network` is enforced by the host's module layer, not by flags.


---

# Source: bugs-node-host.md

# Node extension host bugs (`vscode-host/`)

Test command: `cd vscode-host && npm test` (that is `node --test --test-concurrency=1` over `vscode-host/test/*.test.js`,
`tests/extension-system/compatibility/node/*.test.js` and `tests/extension-system/security/node/*.test.js`);
performance: `npm run test:perf`. Node v22.18.0, Windows 11.

## BUG-N001 `Uri.file` / `fsPath` Windows separators: module failed to load
- Description: `require('vscode-host/lib/vscode/uri.js')` died with `SyntaxError: missing ) after argument list`; no extension could load.
- Root cause: the backslash regexes (`/\\/g` and the `'\\'` replacement) were saved with one backslash fewer while the file was generated, producing invalid JavaScript.
- Component: `lib/vscode/uri.js`
- Severity: critical (host unusable)
- Resolution: restored the escaped backslashes (`/\\/g`, `'\\'`).
- Files modified: `vscode-host/lib/vscode/uri.js`
- Tests performed: `Uri.file on Windows: drive letters and backslashes`, `Uri.file on POSIX`, whole host protocol suite
- Test result: pass
- Status: resolved

## BUG-N002 `Position.translate()` and `Position.with()` without arguments threw TypeError
- Description: `new Position(1,1).translate()` and `.with()` threw "Cannot read properties of undefined"; VS Code returns the same position.
- Root cause: missing default parameter values (`lineDelta = 0`, `line = this.line`).
- Component: `lib/vscode/types.js`
- Severity: medium
- Resolution: defaults added, matching `extHostTypes.ts`.
- Files modified: `vscode-host/lib/vscode/types.js`
- Tests performed: `Position: translate and with`
- Test result: pass
- Status: resolved

## BUG-N003 `**/` glob did not match absolute-path targets (document selector `{pattern}` never matched)
- Description: `languages.match({pattern:'**/*.py'}, doc)` returned 0 for `/w/a.py`.
- Root cause: `**/` compiled to `(?:[^/]+/)*`, which cannot consume the empty segment produced by the leading `/` of an absolute path.
- Component: `lib/vscode/documents.js` (`globToRegExp`)
- Severity: medium (pattern selectors, `findFiles` unaffected)
- Resolution: `**/` now compiles to `(?:[^/]*/)*`.
- Files modified: `vscode-host/lib/vscode/documents.js`
- Tests performed: `document selector scoring`, `glob matching`, `findFiles` in `workspace API against the real file system`
- Test result: pass
- Status: resolved

## BUG-N004 Host died at start-up under `--permission` when paths were passed as one comma separated list
- Description: `node --permission --allow-fs-read=<a>,<b>,<c> host.js` exits 1 with `ERR_ACCESS_DENIED` while loading `lib/sandbox.js`.
- Root cause: Node 22.18 accepts one path per `--allow-fs-read` / `--allow-fs-write` flag (comma lists are not split), so only the first "path" (a nonexistent concatenation) was granted. Contract B wrote the flags as `--allow-fs-read=<ext dirs,workspace,host dir>`, which is ambiguous.
- Component: launch contract / test client (`test/helpers/client.js` `permissionArgs`); the backend supervisor already repeats the flag.
- Severity: high (host would not start)
- Resolution: the client and README use one flag per path; the README states it explicitly.
- Files modified: `vscode-host/test/helpers/client.js`, `vscode-host/README.md`
- Tests performed: all of `OS-level isolation under the real Node permission model` (9 tests), `the same watchdog behaviour holds under --permission`
- Test result: pass
- Status: resolved

## BUG-N005 Test expectations that did not match real behaviour (4 cases)
- Description: (a) a status-bar assertion timed out; (b) `{choice: undefined, ...}` compared unequal to `{}`; (c) the extension error counter was expected to be 3 but is 2; (d) the performance test called `hello.echo` before the extension was active.
- Root cause: (a) an earlier test called `client.clear()` and removed the notification; (b) JSON drops `undefined`; (c) errors thrown back to the caller are responses, not counted as "uncaught"; (d) `hello` only declares `onCommand:hello.say`, so `hello.echo` is not an activation event.
- Component: tests only
- Severity: low
- Resolution: corrected the tests; no host change.
- Files modified: `tests/extension-system/compatibility/node/host-protocol.test.js`, `tests/extension-system/performance/node/perf.test.js`
- Tests performed: the affected tests
- Test result: pass
- Status: resolved

## Open limitations (not bugs, documented in `vscode-host/README.md`)
- A synchronous infinite loop cannot be interrupted; the watchdog answers `TIMEOUT` and terminates the host (needs `--allow-worker`; without it only the lag monitor and async timeouts work).
- Network access control is in-process only (the Node permission model has no network switch); it can be bypassed by an extension that reaches native bindings.
- `require()` of paths outside the extension folder is not blocked in process; only `--permission` limits it.


---

# Source: bugs-frontend.md

# Frontend bug log: VS Code extension marketplace

Gate used: `cd frontend && npx tsc --noEmit && npx biome lint src dev ../packages/q-orbs/src ../packages/q-flamebot/src ../packages/q-sim-render/src && npx vitest run` (646 tests pass; baseline 523 + 123 new) and `npx playwright test e2e/vsx-marketplace.spec.ts --project=chromium` (2 pass; `e2e/view-switch.spec.ts` re-run: 7 pass).

| ID | Description | Root cause | Component | Severity | Resolution | Files modified | Tests performed | Test result | Status |
|---|---|---|---|---|---|---|---|---|---|
| BF-1 | A VS Code snippet with a nested placeholder `${1:foo ${2:bar}}` was converted to `${1:foo ${2:bar}}`, a CodeMirror template with a field inside a field, which CodeMirror reads wrongly. | The converter parsed default text recursively but kept emitting field syntax at every depth. | `lib/vsx-bridge.ts` `convertSnippet` | Medium | A depth counter: inside a default only text is kept (`${1:foo bar}`); inner numbered fields and variables flatten to their default text. | `src/lib/vsx-bridge.ts` | `vsx-bridge.test.ts` "flattens nested placeholders" | Fails before, passes after | Fixed |
| BF-2 | The dependency plan listed an extension twice when it was in both `extensionDependencies` and `extensionPack` with different letter case (`a.dep`, `A.DEP`). | De-duplication used exact strings; ids are case-insensitive (contract C). | `vsx/model.ts` `dependencyPlan` | Low | De-duplicate by lower-cased id. | `components/extensions/vsx/model.ts` | `model.test.ts` "plans dependencies" | Fails before, passes after | Fixed |
| BF-3 | The XSS test first asserted that no output text mentions `javascript:`; markdown that is shown as text (a refused link, or HTML shown as source) legitimately contains it. | Test expectation too strict, not a product bug: the sanitizer never emits it in an attribute. | `__tests__/safe-markdown.test.ts` | Info | Assert on attribute values (no `javascript:`, `vbscript:`, `data:` scheme, `on*`, `style`, `srcdoc`, non-https `src`) instead of text. | `safe-markdown.test.ts` | 30-case XSS corpus x 2 paths | Pass | Closed (test fix) |
| BF-4 | e2e: after uninstalling the last extension the Installed tab said "No installed extension matches these filters", not "No extensions are installed yet". | Correct behaviour: the search box also filters Installed; the test left "lint" in it. | `e2e/vsx-marketplace.spec.ts` | Info | Test asserts the filter message, then clears the box and asserts the empty-state message. | `e2e/vsx-marketplace.spec.ts` | e2e | Pass | Closed (test fix) |

## Contract gaps found (no deviation made; the client accepts the documented shape and these additive alternatives)

| ID | Gap | How the frontend handles it | Who should confirm |
|---|---|---|---|
| CG-1 | Contract C does not say where the permissions a package needs come from. | Uses `ExtDetails.permissions: string[]` when present; when absent shows every permission (`workspace.read`, `workspace.write`, `network`, `process`) and says the server did not list them. Names expected: `network`, `process`, `workspace.read`, `workspace.write`. | Backend |
| CG-2 | The `force` option for enable/disable/uninstall is not specified (body or query). | Sent as JSON body `{"force": true}` (empty `{}` otherwise). | Backend |
| CG-3 | Theme and snippet contributions in `/contributions` are `{label, uiTheme, path}` / `{language, path}` in VS Code; the file content is needed to map them. | Reads inlined content from `content` (parsed object or JSONC text; `theme` also accepted for themes). A theme with no inlined content is counted as skipped, a snippet item with none yields nothing. Flat `{prefix, body}` snippet items are accepted too. | Backend |
| CG-4 | Shapes of `settings` GET/PUT, `logs`, `categories`, `contributes`, `dependencies` are not specified. | settings: `{values, schema?: {properties}}` (schema falls back to `/contributions` `configuration` items for that extension), PUT body `{values}`, field errors as `detail.errors: [{key, message}]`; logs: `{lines: string[]}` or `string[]`; categories: `{categories:[{id,count,name?}]}` or an array; `contributes`: list of kinds or kind -> count/items; `dependencies`/`extensionPack`: ids or `{id}`. | Backend |
| CG-5 | `/install-vsix` multipart fields besides `file` + `granted`. | Sends `granted` as a JSON array string and `allowUnsigned` as `"true"`/`"false"`. | Backend |
| CG-6 | No revision on `/contributions`. | The bridge polls every 10 s (60 s after a failure) and immediately after any marketplace change (`qaulium:vsx-changed`). | Backend |

## Not displayable in this Studio version (surfaced, never dropped)

Kinds Studio acts on: commands (palette), keybindings, status bar items, themes (mapped to allow-listed tokens, contrast checked), snippets (python, qasm, markdown), configuration (details Settings tab), plus language diagnostics, completions and formatting for python, qasm and markdown through `/language/*`.
Everything else (menus, languages, grammars, icon themes, views, view containers, debuggers, task definitions, problem matchers, custom editors, webviews, walkthroughs) is counted and listed on the details Compatibility tab under "Contributed but not displayed by this Studio version: N items" with per-kind counts (live from `/contributions` for installed extensions, from the details `contributes` otherwise). Two-step key chords have no Studio equivalent and are skipped.


---

# Source: bugs-native.md

# Native tooling bugs (qaulium.cpp-tools, qaulium.cpp-pack, qaulium.sdk-manager)

Test command: `.venv/Scripts/python.exe -m pytest tests/extension-system/functional/native -q`
(542 passed, 1 skipped; run twice in random order. Isolation: `conftest.py` in that folder points HOME,
USERPROFILE, APPDATA, LOCALAPPDATA, QSTUDIO_HOME and QSTUDIO_DB into a scratch folder under the system temp dir.)

Found while building and testing; each was fixed before the final run.

## BUG-N001 GCC 10 JSON diagnostics mangle Windows paths
- Description: with `-fdiagnostics-format=json` on Windows every `\` in a file name arrives as a newline, so no diagnostic matched the source file and a plain "missing header" error became an "in included files" info message.
- Root cause: a GCC 10.3 (TDM) bug in its JSON writer (the backslash is written as the escape for a newline). Not in our code, but our parser trusted the file name.
- Component: `cpp_tools/diag.py`
- Severity: high (every error would have been hidden on Windows)
- Resolution: `_fix_file` restores the backslashes when the path contains line feeds (a real path never does) before comparing file names; verified against the real gcc and by `test_gcc_json_with_the_windows_path_bug`.
- Files modified: `extensions/qaulium-cpp-tools/python/cpp_tools/diag.py`
- Tests performed: all `test_cpp_tools.py` lint tests on real broken files
- Test result: pass
- Status: resolved

## BUG-N002 Qualified constructors and destructors outside the class were not indexed
- Description: `template<...> Vec<T,N>::~Vec() {}` produced no symbol.
- Root cause: a function name with a `Class::` qualifier and no return type was treated as "untyped" (a macro call).
- Component: `cpp_tools/decls.py`
- Severity: medium
- Resolution: a qualified name counts as typed.
- Files modified: `decls.py`
- Tests performed: `test_out_of_class_definitions_and_initialisers`, `test_symbol_kinds_on_the_fixture_header`
- Test result: pass
- Status: resolved

## BUG-N003 `operator[]` (and other operators ending in a bracket) were not indexed
- Description: `T& operator[](int i) {...}` was skipped.
- Root cause: the name finder excluded a `]` before `(` to avoid `arr[3](...)`.
- Component: `cpp_tools/decls.py`
- Severity: low
- Resolution: any operator token before `(` is looked back over for the `operator` keyword.
- Files modified: `decls.py`
- Tests performed: `test_symbol_kinds_on_the_fixture_header`
- Test result: pass
- Status: resolved

## BUG-N004 Hover found no documentation for a templated class
- Description: the comment above `template <...>` was not shown for the class below it.
- Root cause: the comment is looked for on the line directly above the class keyword, which is the template header.
- Component: `cpp_tools/nav.py`
- Severity: low
- Resolution: skip upward over `template` and `[[...]]` lines before looking for the comment.
- Files modified: `nav.py`
- Tests performed: `test_hover_has_declaration_and_comment`
- Test result: pass
- Status: resolved

## BUG-N005 Generated `build/` folders were indexed
- Description: symbols from `build/` appeared in navigation results.
- Root cause: the skip list had only CMake-specific names.
- Component: `cpp_tools/index.py`
- Severity: low
- Resolution: `build`, `out` and `dist` are skipped (documented).
- Files modified: `index.py`
- Tests performed: `test_index_command_skips_build_dirs_and_reports`
- Test result: pass
- Status: resolved

## BUG-N006 The linter answered "no problems" for a payload without text
- Description: `{"text": 5}` returned an empty diagnostics list, which an editor shows as a clean file.
- Root cause: a non-string text was silently replaced with an empty string.
- Component: `cpp_tools/main.py`
- Severity: medium (a false "clean")
- Resolution: a structured error, "the linter payload needs 'text': a string".
- Files modified: `main.py`
- Tests performed: `test_lint_errors_for_bad_payloads_are_structured`
- Test result: pass
- Status: resolved

## BUG-N007 The pack called a fresh, empty store "unknown"
- Description: a store with nothing installed has no `state.json`, which the pack reported as "status unknown" instead of "all four missing" with the install steps.
- Root cause: absent file treated like an unrecognised layout.
- Component: `cpp_pack/main.py`
- Severity: medium
- Resolution: if `<store>/packages` and `<store>/data` exist, an absent `state.json` means nothing installed (as `Store.state()` itself does).
- Files modified: `cpp_pack/main.py`
- Tests performed: `test_missing_components_in_a_real_empty_store`, `test_a_missing_store_file_is_reported_not_guessed`
- Test result: pass
- Status: resolved

## BUG-N008 The pack's range checker rejected short comparators (`>=1.2 <2`)
- Description: `satisfies("1.5.0", ">=1.2 <2")` was false.
- Root cause: versions were parsed as exactly three numbers.
- Component: `cpp_pack/main.py`
- Severity: low
- Resolution: missing minor/patch default to 0.
- Files modified: `cpp_pack/main.py`
- Tests performed: `test_range_checker` (16 cases)
- Test result: pass
- Status: resolved

## BUG-N009 plan-install through the host rejected its own `platform` option
- Description: `{"platform": "posix"}` raised "unknown request field(s): platform".
- Root cause: the option was forwarded into the planner's strict field check.
- Component: `sdk_manager/main.py`
- Severity: low
- Resolution: `platform` is removed from the request before planning.
- Files modified: `main.py`
- Tests performed: `test_planner_through_the_host_uses_the_extension_data_dir`
- Test result: pass
- Status: resolved

## Recorded limitations (not defects; each is stated in the extension's README)

- LIM-N001 The manifest `snippets` kind accepts only `python`, `qasm`, `markdown` (`qstudio_ext/manifest.py` `SNIPPET_LANGUAGES`), so the 38 C/C++ snippets are served by the `snippets` command. Needs a shared-file change to appear in the editor.
- LIM-N002 clangd/LSP mode not built (clangd is not installed here, so it could not be tested; no stub was shipped).
- LIM-N003 clang and cl.exe were absent: their output parsers are tested on sample text only.
- LIM-N004 `dotnet-install` has no published checksum: the downloaded script's sha256 is logged and recorded, not pinned. A real install was never run (no network in tests).
- LIM-N005 A service extension has no API to list or install siblings; the pack reads the store's `state.json` read only and relies on `dependencies.extensions` for enforcement.
- LIM-N006 `-fdiagnostics-format=json` of GCC 10 on Windows: see BUG-N001.
