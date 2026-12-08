# Extensions: what protects you, and what does not

This page says plainly what the trust model of Qaulium Studio extensions is, **and what it is not**.

## What there is

1. **Signed packages.**
   - A `.qext` lists the sha256 of every file it holds (`CONTENTS.sha256`), and an Ed25519 signature covers
     that list.
   - Studio installs a package only if every file matches its hash, no file is missing or extra, and a key
     this build trusts made the signature (`config/extension-keys.json`).
   - A changed file, an added file or a forged signature is refused, with the reason.
   - The key file ships **empty**: no production key exists yet. Until the publisher adds theirs at release,
     only developer mode installs extensions, and it says so in a banner.
2. **Safe unpacking.** Before anything is written to disk, a package is checked for:
   - size: 64 MB packed, 256 MB unpacked, 5,000 files;
   - every path: no `..`, no absolute path, no drive, no backslash, no duplicate;
   - links: none allowed.

   It is unpacked into a new folder, never over an existing one.
3. **Declared permissions and your consent.**
   - The install dialog lists what the extension may ask Studio to do, with new ones marked on an update.
   - The service host and the view bridge check each request against what you granted. An SDK call without
     its permission fails with `PermissionError`, and a view's call fails with the reason.
4. **Process isolation.**
   - Each extension's Python code runs in a process of its own, never in the server's.
   - A crash, a hang (stopped after its timeout) or an exception is answered with the reason, and the server
     carries on.
   - After three failures in ten minutes the extension is stopped and marked. You can disable it, try
     again, or copy a report.
5. **Sandboxed views.** An extension's view runs in a frame with `sandbox="allow-scripts"`, which gives it an
   opaque origin. In the running app, a check from inside the frame found it could not read:
   - the app's page;
   - local storage;
   - cookies.

   Its content policy also forbids every network connection (`connect-src 'none'`), and it loads scripts
   only from its own package. It reaches Studio only by messages, and only the frame's own messages are
   answered.
6. **Safe Mode and recovery.**
   - Safe Mode starts with every extension off and changes nothing on disk.
   - Installs and updates are journaled. An interrupted one is undone at the next start, so the previous
     version keeps working. This was tested by killing the process in the middle of an update.

## Extensions included with Studio

The packages in `<installation>/extensions-bundled/` are unsigned. The installation vouches for them: each
is installed only when its bytes match the sha256 in the installation's `bundled.json` and its files match
its own contents hash. Only the bundled-install route accepts them; the same package from a file is refused
like any unsigned one. See docs/DECISIONS.md D21.

## What there is not

- **No hard sandbox for an extension's Python code.** The service process is ordinary Python running as
  you, so it can read and write your files and open network connections. Permissions limit what it can ask
  *Studio* to do through the SDK; they do not stop its own code. The `network` permission is a declaration
  you consent to, not a firewall.
- **No review of extensions by anyone.** A signature says who published a package and that it hasn't changed
  since. It does not say the code is safe.
- **No protection from an extension you trust that turns out to be malicious.** Install extensions only from
  publishers you trust, as you would any program.

## Reporting

A crashed extension's details page has **Copy a report** (its id, version, status and the reason). Nothing is
sent anywhere by Studio.
