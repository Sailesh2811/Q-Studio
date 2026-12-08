# Security report: VS Code-compatible extension system

Scope: installing and running third-party VS Code extensions (`backend/qstudio_ext/qstudio_ext/vsx/`,
`backend/qstudio_api/qstudio_api/vsx_api.py`, `vscode-host/`). Threat model: a hostile or buggy extension package, a hostile
registry response, a hostile VSIX file, and a network client reaching the API. The Qaulium `.qext` system has its own report
(`docs/extensions/SECURITY.md`).

Evidence is from automated tests (`tests/extension-system/security/`, 61 Python tests; `vscode-host` security and resource
tests, which run the **real host under the real OS permission model**) and an independent adversarial review of the earlier
extension work. A control is listed as *enforced* only where a test fails without it.

## 1. Controls

| Area | Control | Status | Evidence |
|---|---|---|---|
| **API access** | Every `/v1/vsx` route needs a principal (installing runs code). Found missing during integration (INT-005) and fixed. | enforced | `tests/unit/test_security.py` (247 pass; failed 25 routes before the fix) |
| **Process isolation** | Extensions never run in the API process: a separate Node process per host, started with the Node **permission model** (`--permission`, one `--allow-fs-read/--allow-fs-write` per path), heap limit, crash recovery with a restart budget and backoff | enforced | host security tests assert OS-level denials, heap-limit death, and `test_a_crashing_host_does_not_take_the_api_down_and_recovers` |
| **Filesystem** | Reads limited to the host, the extension's own folder, the workspace and its storage; writes limited to the workspace and storage. A read elsewhere fails with the OS error | enforced | real denials asserted; consequence: ESLint and the .NET tool cannot work inside it (KNOWN_LIMITATIONS B1) and the sandbox was deliberately **not** widened |
| **Child processes / network** | Off unless the person grants `process` / `network`; the host also wraps `child_process`, `net`, `http(s)`, `dns`, `worker_threads` and raises `PERMISSION_DENIED` naming the permission | enforced in-process; network has **no OS-level backstop** (Node 22 has no such flag) | host security tests |
| **Environment** | Extensions see a filtered copy of `process.env` (an allow-list), no secrets or tokens | enforced | host tests |
| **Consent** | Install is refused (403 `permission_required`, naming `missing`) unless the granted set covers what the analysis found; the UI shows each permission in plain language plus an "unsigned third-party package" acknowledgement. Because the true need is only known after the download scan, the UI asks again with the newly found permissions and consent is never carried over (INT-004) | enforced | `test_consent_is_enforced...`, marketplace re-consent test, contract tests |
| **Auto Update** | Updates install with the permissions **already granted**; a version that needs more is not installed | enforced | `test_an_update_that_needs_more_permissions_than_were_granted_is_not_installed` |
| **Registry** | HTTPS only; only allow-listed registry hosts (`open-vsx.org`, `openvsx.eclipsecontent.org`); redirects to a foreign host refused; size caps; timeouts | enforced (BUG-B002 fixed) | `test_only_https_and_registry_hosts`, `test_redirect_to_foreign_host_refused` |
| **Package integrity** | Download SHA-256 compared with the registry's; per-file hashes recorded at install and re-checked at load (tamper-evident) | enforced | tamper tests after install |
| **Archive extraction** | Rejects `..`, absolute paths, drive letters, backslash tricks, NUL, symlinks, Windows reserved device names, alternate data streams, case-colliding duplicates, entries over per-file and total caps, compression ratio > 100x (zip bomb), too many entries. Extracts to a staging folder then moves atomically | enforced | `security/` path-traversal, zip-bomb, symlink and reserved-name tests |
| **Atomicity** | A failed install leaves nothing half-installed (rollback); state file written atomically under a lock; concurrent installs tested | enforced | lifecycle tests |
| **Manifest** | Field-level validation; hostile values (huge arrays, bad semver, path-like ids) rejected with the field named | enforced | manifest tests |
| **Resource limits** | Per-call and activation timeouts, an event-loop-lag monitor (`slow` notifications), a watchdog thread that kills a host stuck in a synchronous loop, memory/CPU sampling in `/host` | enforced | resource tests (infinite loop and allocation-until-heap-limit extensions) |
| **UI** | README rendered as sanitised markdown: no raw HTML, scripts, `on*` attributes, `javascript:`/`data:` URLs or iframes; images https only; theme colours accepted as hex only | enforced | 30-case XSS corpus in the frontend tests |
| **Unsupported APIs** | Throw `UnsupportedApiError` naming the member, never silently succeed, and are reported to the UI | enforced | host tests; real extensions showed the messages |
| **Process lifecycle** | The Node host is stopped when the API stops (it used to outlive it, INT-006) | enforced | manual stop/start, suite |

## 2. Bugs found by security testing (all resolved, see BUG_TRACKER.md)
* BUG-B002 the registry client accepted any https host as its base URL.
* INT-004 the install dialog asked for a permission the backend did not know (availability, not security, but it
  blocked every consent).
* INT-005 the routes were public (critical; caught by the repository's route-security gate).
* INT-006 the host could outlive the API.
* Node 22 needs one `--allow-fs-*` flag per path: a comma list killed the host at start (BUG-N004).

## 3. What is NOT protected (be aware)
1. **Authenticity.** Open VSX signatures are only checked for presence. SHA-256 proves the file matches the registry and
   was not altered on disk, not who published it.
2. **No OS network isolation.** `network` is gated in-process.
3. **One shared host process** for all extensions (one bad extension can degrade the others until restart).
4. **`require()` outside the extension folder** is not blocked in-process; only the OS permission model limits file access.
5. **A package granted `process`** can start any program with Studio's user rights. The consent text says so. Granting it to
   an extension you do not trust is equivalent to running its author's code.
6. **Windows only** was tested; the permission model and path rules differ on other systems.
7. Static analysis of a package's code is best effort (dynamic `vscode[x]` access cannot be scanned; status becomes `unknown`).

## 4. Pre-existing finding (not part of this system)
`project.files.write` in the older `.qext` permission set is declared but not enforced anywhere in the code base.
