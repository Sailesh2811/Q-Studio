# Updates

Qaulium Studio tells you when a newer version is published, and installs it only when you say so.

## What happens

1. **Checking.** With an update address set (Settings → Network) and checks on, Studio reads
   `<address>/<channel>/studio.json`:
   - when it starts (after 20 seconds);
   - every *Check every (hours)* (24 by default);
   - when you press **Settings → Updates → Check now**.

   The request is a plain GET with the fixed User-Agent `QauliumStudio-Updater` and nothing that identifies
   you or this computer. Without an address, nothing is checked and Settings says so.
2. **The prompt.** If a newer version exists and you haven't skipped it, a card in the corner says so, with
   its release notes and size. It blocks nothing. Your choices:
   - **Update now** downloads the installer, resuming if it was interrupted, after checking there is room
     on the disk, and checks its sha256 against the signed manifest. A file that doesn't match is deleted,
     never used.
   - **Later** hides the card until the next start.
   - **Skip this version** stops offering that version (`updates.skipped_version`). A later version is
     offered again.
3. **Installing.** After the download is verified, **Install** hands the installer to the system:
   - **Linux (.deb):** `pkexec apt-get install` of the verified file. Your system asks for your password.
     Projects, settings, installed components and extensions live in your home folder (`~/.qstudio`,
     `~/.config/qaulium-studio`) and are untouched.
   - **Installed from an apt repository** (`apt-cache policy qaulium-studio` names one): Studio doesn't
     install. It tells you to use your system's updater, which already knows the repository.
   - **No graphical password prompt** (no `pkexec`): Studio shows the `sudo apt install <file>` command to
     run, with the verified file's path.
   - **Windows (.exe):** the verified installer opens and asks before changing anything. Not tested on
     Windows yet.
4. **Restart.** Studio offers **Restart now**.
5. **Going back.** The updater keeps the installer of the version you were running, if it downloaded one
   (`~/.qstudio/updates/<version>/`). To go back, install that file the same way.

If the release's `minimum_supported` is newer than your version, the card says this version is no longer
supported. It still asks rather than forcing anything.

### Extensions and a new Studio

The check also reads the extension index. The Extensions view's **Updates** tab lists:
- installed extensions with a newer version that works with *this* Studio;
- extensions the new Studio would no longer work with (their `engines` range doesn't include it), with the
  version that does, if one is published.

By default extension updates only notify. With *Extension updates: install* (in Settings, or per extension),
compatible updates that ask for no new permission are installed by themselves. One that asks for more waits
for you.

## The manifest: `<channel>/studio.json`

```json
{
  "signed": {
    "kind": "qaulium-studio-update/v1",
    "channel": "stable",
    "generated": "2026-11-24T10:00:00Z",
    "latest": {
      "version": "0.9.0-beta.2",
      "released": "2026-11-24T10:00:00Z",
      "minimum_supported": null,
      "notes": "Release notes (Markdown)",
      "artifacts": [
        {"platform": "linux-x64-deb", "url": "studio/qaulium-studio_0.9.0-beta.2_amd64.deb", "size": 440000000, "sha256": "…", "name": "…"},
        {"platform": "windows-x64-nsis", "url": "studio/qaulium-studio_0.9.0-beta.2_x64.exe", "size": 418000000, "sha256": "…", "name": "…"}
      ]
    }
  },
  "signature": {"alg": "ed25519", "key_id": "…", "signature": "…"}
}
```

**Signing.**
- The signature covers `qaulium-registry-v1\n` followed by the canonical JSON of `signed` (sorted keys, no
  spaces, UTF-8).
- The key must be in `config/extension-keys.json` of the build that reads it.
- A changed document, an unknown key, a document for another channel and a wrong file hash are each refused
  with the reason (tested in `tests/unit/test_updates.py`).

**Channels:** `stable` and `preview` (Settings → Updates → Update channel). Each is a folder with its own
`studio.json` and `index.json`.

## Publishing a new version, end to end

1. Build both installers: `scripts/build_studio.py`, then electron-builder (docs/CHANGES_FROM_QSTUDIO.md).
2. **Once:** make a publisher key. Keep the private half off this repository and off shared drives. Print
   the public half and put it in `config/extension-keys.json`:

   ```text
   uv run python scripts/publish.py --key /secure/publisher.pem --print-public-key
   ```

   Every build from then on trusts that key. **No production key has been made.**
3. Publish into a folder:

   ```text
   uv run python scripts/publish.py --key /secure/publisher.pem --out out/registry --channel stable \
     --version 0.9.0-beta.2 --notes notes.md \
     --installer out/qaulium-studio_0.9.0-beta.2_amd64.deb --installer out/qaulium-studio_0.9.0-beta.2_x64.exe
   ```

4. Upload `out/registry/` as it is to the update address (any static web server).
5. To try it first, serve it on this computer and set the address to `http://127.0.0.1:8765/`:

   ```text
   uv run python scripts/serve_registry.py out/registry --port 8765
   ```

## Tested

- **Unit tests** (`tests/unit/test_updates.py`):
  - a newer release, skipping, being up to date, below the minimum;
  - off without an address, a disallowed address;
  - a tampered document, a foreign key;
  - an interrupted download resumed with a Range request, a wrong hash (the file is deleted), not enough
    space, a server sending more than listed;
  - no identifying request headers;
  - extension updates and compatibility with the new Studio;
  - the install command, including deferring to apt and having no pkexec.
- **The whole cycle** (`packaging/test/update-cycle.sh`): see docs/DECISIONS.md D17 for what it proves.
