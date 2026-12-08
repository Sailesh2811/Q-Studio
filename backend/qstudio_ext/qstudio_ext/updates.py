"""Qaulium Studio's own updates, and updates of installed extensions (docs/UPDATES.md).

``Updater.check()`` reads the signed manifest of the chosen channel and the extension index, and says:
whether a newer Studio exists (and whether the person skipped it), whether this version is below the
release's minimum supported version, which installed extensions have a newer compatible version, and which
would stop being compatible with the new Studio (each with the compatible update to install, if any).

Nothing is installed without the person's decision: ``download()`` fetches and verifies the installer, and
``install()`` hands it to the system (Linux: ``pkexec apt-get install`` of the verified ``.deb``, which shows
the system's password prompt; Windows: the verified installer, which shows its own wizard). When Studio was
installed from an apt repository, the system's updater is used instead and Studio says so.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import STUDIO_VERSION
from .registry import RegistryError, check_address, download, extension_index, resolve, studio_release
from .semver import SemverError, Version, satisfies


def platform_key() -> str:
    if sys.platform == "win32":
        return "windows-x64-nsis"
    if sys.platform == "darwin":
        return "macos"
    return "linux-x64-deb"


def _newer(a: str, b: str) -> bool:
    try:
        return Version(a) > Version(b)
    except SemverError:
        return False


class Updater:
    def __init__(self, folder: Path, settings: Any, store: Any = None, *, studio_version: str = STUDIO_VERSION) -> None:
        """``settings``: a function returning the current app settings values (qstudio_config.app_settings)."""
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.settings = settings
        self.store = store
        self.studio_version = studio_version
        self.lock = threading.Lock()
        self.progress: dict[str, Any] = {}
        self.last: dict[str, Any] = self._load()

    # -- state ------------------------------------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        try:
            return json.loads((self.folder / "state.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    def _save(self) -> None:
        tmp = self.folder / ".state.json.tmp"
        tmp.write_text(json.dumps(self.last, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.folder / "state.json")

    def config(self) -> dict[str, Any]:
        v = self.settings()
        return {
            "url": str(v.get("network.update_url") or ""),
            "checks": bool(v.get("network.update_checks")),
            "registry": bool(v.get("network.registry_browsing")),
            "channel": str(v.get("updates.channel") or "stable"),
            "interval_h": int(v.get("updates.check_interval_hours") or 24),
            "skipped": str(v.get("updates.skipped_version") or ""),
        }

    def status(self) -> dict[str, Any]:
        c = self.config()
        off = None if c["url"] else "no update address is set (Settings → Network)"
        if not off and not c["checks"]:
            off = "update checks are switched off (Settings → Network)"
        return {"current": self.studio_version, "platform": platform_key(), "off": off, "channel": c["channel"], "last": self.last, "progress": self.progress}

    def due(self) -> bool:
        c = self.config()
        last = self.last.get("checked_at") or 0
        return bool(c["url"] and c["checks"]) and time.time() - last >= c["interval_h"] * 3600

    # -- checking ---------------------------------------------------------------------------------------

    def check(self) -> dict[str, Any]:
        c = self.config()
        if not c["url"]:
            raise RegistryError("off", "no update address is set (Settings → Network)")
        if not c["checks"]:
            raise RegistryError("off", "update checks are switched off (Settings → Network)")
        check_address(c["url"])
        out: dict[str, Any] = {"checked_at": time.time(), "channel": c["channel"], "studio": None, "extensions": [], "errors": []}
        try:
            rel = studio_release(c["url"], c["channel"])
            latest = rel["latest"]
            art = next((a for a in latest.get("artifacts", []) if a.get("platform") == platform_key()), None)
            newer = _newer(latest["version"], self.studio_version)
            below_min = bool(latest.get("minimum_supported")) and _newer(latest["minimum_supported"], self.studio_version)
            out["studio"] = {
                "version": latest["version"],
                "newer": newer,
                "skipped": newer and latest["version"] == c["skipped"],
                "below_minimum": below_min,
                "notes": latest.get("notes", ""),
                "released": latest.get("released"),
                "artifact": art,
                "artifact_missing": None if art else f"this release has no installer for {platform_key()}",
                "signed_by": rel["signed_by"],
            }
        except RegistryError as exc:
            out["errors"].append({"what": "studio", "code": exc.code, "message": str(exc)})
        if self.store is not None and c["registry"]:
            try:
                out["extensions"] = self._extension_updates(extension_index(c["url"], c["channel"]), out.get("studio"))
            except RegistryError as exc:
                out["errors"].append({"what": "extensions", "code": exc.code, "message": str(exc)})
        with self.lock:
            self.last = out
            self._save()
        return out

    def _extension_updates(self, index: dict[str, Any], studio: dict[str, Any] | None) -> list[dict[str, Any]]:
        new_studio = studio["version"] if studio and studio.get("newer") else None
        out = []
        by_id = {e["id"]: e for e in index.get("extensions", [])}
        for ext_id, info in self.store.installed().items():
            if info.get("source") == "dev":
                continue
            entry = by_id.get(ext_id)
            try:
                engines = (self.store.manifest(ext_id).raw.get("engines") or {}).get("qaulium-studio", "*")
            except Exception:  # noqa: BLE001
                engines = "*"
            row: dict[str, Any] = {"id": ext_id, "installed": info["version"], "update": None, "incompatible_with_new_studio": False}
            if new_studio and not satisfies(new_studio, engines):
                row["incompatible_with_new_studio"] = True
            if entry:
                for v in sorted(entry.get("versions", []), key=lambda x: Version(x["version"]), reverse=True):
                    target_studio = self.studio_version
                    if not _newer(v["version"], info["version"]):
                        break
                    if satisfies(target_studio, v.get("engines", "*")):
                        row["update"] = v
                        break
                if new_studio and row["incompatible_with_new_studio"]:
                    row["update_for_new_studio"] = next((v for v in sorted(entry.get("versions", []), key=lambda x: Version(x["version"]), reverse=True) if satisfies(new_studio, v.get("engines", "*"))), None)
            if row["update"] or row["incompatible_with_new_studio"]:
                out.append(row)
        return out

    # -- downloading and installing -----------------------------------------------------------------------

    def download_studio(self, *, free_bytes: Any = None) -> Path:
        c = self.config()
        if not c["url"]:
            raise RegistryError("off", "no update address is set (Settings → Network)")
        rel = studio_release(c["url"], c["channel"])  # read again: the person acts on what is signed now
        latest = rel["latest"]
        art = next((a for a in latest.get("artifacts", []) if a.get("platform") == platform_key()), None)
        if not art:
            raise RegistryError("format", f"this release has no installer for {platform_key()}")
        name = Path(art["url"]).name
        dest = self.folder / latest["version"] / name
        self.progress = {"version": latest["version"], "done": 0, "total": int(art["size"]), "state": "downloading"}

        def report(done: int, total: int) -> None:
            self.progress = {**self.progress, "done": done, "total": total}

        try:
            path = download(resolve(c["url"], art["url"]), dest, size=int(art["size"]), sha256=str(art["sha256"]), progress=report, free_bytes=free_bytes)
        except RegistryError as exc:
            self.progress = {**self.progress, "state": "failed", "error": str(exc)}
            raise
        self.progress = {**self.progress, "state": "verified", "path": str(path)}
        self._prune(keep={latest["version"], self.studio_version})
        return path

    def _prune(self, keep: set[str]) -> None:
        """Keep the new installer and the one of the running version (for rolling back); remove older ones."""
        for d in self.folder.iterdir():
            if d.is_dir() and d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)

    def install_command(self, path: Path) -> tuple[list[str] | None, str]:
        """How to install ``path`` here: ``(command, explanation)``; no command when the system's updater must do it."""
        if path.suffix == ".exe":
            return [str(path)], "the installer opens and asks before changing anything"
        if path.suffix != ".deb":
            raise RegistryError("format", f"{path.name}: unknown installer type")
        origin = apt_origin()
        if origin:
            return None, f"Qaulium Studio was installed from an apt repository ({origin}): update it with your system's updater (Software Updater, or `sudo apt upgrade`)"
        if hasattr(os, "geteuid") and os.geteuid() == 0:  # POSIX only
            return ["apt-get", "install", "-y", "--allow-downgrades", str(path)], "installing as root"
        if shutil.which("pkexec"):
            return ["pkexec", "apt-get", "install", "-y", "--allow-downgrades", str(path)], "your system asks for your password, then installs it"
        return None, f"this system has no graphical privilege prompt (pkexec): install it with `sudo apt install {path}`"

    def install(self, path: Path, *, run: Any = subprocess.run) -> dict[str, Any]:
        cmd, why = self.install_command(path)
        if cmd is None:
            return {"installed": False, "reason": why, "path": str(path)}
        if path.suffix == ".exe":
            subprocess.Popen(cmd, close_fds=True)  # noqa: S603 - the verified installer; it shows its own wizard
            return {"installed": None, "reason": why, "path": str(path), "restart": "the installer closes Qaulium Studio when it starts"}
        res = run(cmd, capture_output=True, text=True, timeout=1800)
        if res.returncode != 0:
            return {"installed": False, "reason": f"the install did not complete (exit {res.returncode}): {(res.stderr or res.stdout)[-800:]}", "path": str(path)}
        return {"installed": True, "reason": why, "path": str(path), "restart": "restart Qaulium Studio to use the new version"}

    def rollback_installer(self) -> Path | None:
        """The kept installer of an older version than the one running, if the updater downloaded one."""
        older = [d for d in self.folder.iterdir() if d.is_dir() and d.name != self.studio_version and not _newer(d.name, self.studio_version)]
        for d in sorted(older, key=lambda p: Version(p.name) if _valid(p.name) else Version("0.0.0"), reverse=True):
            files = [f for f in d.iterdir() if f.suffix in (".deb", ".exe")]
            if files:
                return files[0]
        return None


def _valid(v: str) -> bool:
    try:
        Version(v)
        return True
    except SemverError:
        return False


def apt_origin() -> str | None:
    """The apt repository Qaulium Studio came from, or None for a .deb installed by hand (or no apt at all)."""
    if not shutil.which("apt-cache"):
        return None
    try:
        out = subprocess.run(["apt-cache", "policy", "qaulium-studio"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        line = line.strip()
        if line[:1].isdigit() and ("http" in line or "file:" in line) and "/var/lib/dpkg/status" not in line:
            return line.split(None, 1)[1] if " " in line else line
    return None
