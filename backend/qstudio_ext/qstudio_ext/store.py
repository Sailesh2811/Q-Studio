"""Installed extensions: install, update, roll back, enable, disable and remove them, safely.

On disk, under ``<data folder>/extensions``::

    state.json            what is installed (replaced atomically: write, fsync, rename)
    .lock                 held (an OS file lock) by the one operation running; released if the process dies
    journal.json          the operation in progress; ``recover()`` finishes or undoes it at the next start
    staging/<op>/         a package being unpacked
    packages/<id>/<ver>/  unpacked versions: the current one and the previous one (kept for rollback)
    data/<id>/            the extension's own storage; kept across updates and removal unless asked
    incoming/<sha>.qext   packages received and checked, waiting for the person's consent

The steps of an install or update are ordered so that a crash at any point leaves the previous state
working: unpack into staging, move into ``packages/<id>/<ver>`` (a new folder), check that it activates,
then switch ``state.json`` in one rename. Until that rename the old version is what runs; after it the new.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import qstudio_config

from .manifest import Manifest, parse
from .package import Package, PackageError, read
from .semver import Version, satisfies

#: Waiting longer than this for another operation's lock is reported, not endured.
LOCK_TIMEOUT_S = 120.0


class StoreError(RuntimeError):
    """An operation the store refuses; ``code`` names why, the message says it in words."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def default_root() -> Path:
    db = qstudio_config.environ.get("QSTUDIO_DB")
    base = Path(db).expanduser().parent if db else Path.home() / ".qstudio"
    return base / "extensions"


@dataclass
class Activation:
    """What the caller checks before a version becomes current (the service host activates it)."""

    check: Callable[[str, Path, Manifest], None] | None = None
    migrate: Callable[[str, Path, Manifest, str], None] | None = None


class Store:
    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or default_root()).resolve()
        self._thread_lock = threading.RLock()
        self._depth = threading.local()
        self.root.mkdir(parents=True, exist_ok=True)
        for d in ("staging", "packages", "data", "incoming"):
            (self.root / d).mkdir(exist_ok=True)

    # -- locking and the state file ------------------------------------------------------------------------

    @contextlib.contextmanager
    def locked(self, timeout_s: float = LOCK_TIMEOUT_S) -> Iterator[None]:
        """One operation at a time: across threads (RLock) and processes (an OS lock on ``.lock``)."""
        with self._thread_lock:
            if getattr(self._depth, "n", 0):  # this thread already holds it: nested use is a no-op
                self._depth.n += 1
                try:
                    yield
                finally:
                    self._depth.n -= 1
                return
            fd = os.open(self.root / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
            try:
                deadline = time.monotonic() + timeout_s
                while True:
                    try:
                        _lock_fd(fd)
                        break
                    except OSError:
                        if time.monotonic() > deadline:
                            raise StoreError("busy", "another extension operation is still running; try again when it finishes") from None
                        time.sleep(0.05)
                self._depth.n = 1
                try:
                    yield
                finally:
                    self._depth.n = 0
                    _unlock_fd(fd)
            finally:
                os.close(fd)

    def state(self) -> dict[str, Any]:
        try:
            data = json.loads((self.root / "state.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"version": 1, "extensions": {}}
        data.setdefault("extensions", {})
        return data

    def _write_state(self, state: dict[str, Any]) -> None:
        _atomic_json(self.root / "state.json", state)

    def _journal(self, entry: dict[str, Any] | None) -> None:
        path = self.root / "journal.json"
        if entry is None:
            path.unlink(missing_ok=True)
        else:
            _atomic_json(path, entry)

    def recover(self) -> list[str]:
        """Finish or undo an interrupted operation and clear leftovers; returns what was done (for the log)."""
        done: list[str] = []
        with self.locked():
            path = self.root / "journal.json"
            if path.exists():
                try:
                    j = json.loads(path.read_text(encoding="utf-8"))
                except ValueError:
                    j = {}
                state = self.state()
                ext = state["extensions"].get(j.get("id", ""), {})
                version_dir = self.root / "packages" / str(j.get("id")) / str(j.get("version"))
                if j.get("op") in ("install", "update") and ext.get("version") != j.get("version") and ext.get("previous") != j.get("version"):
                    # The switch never happened: the previous state stands; the half-made version goes.
                    if version_dir.exists():
                        shutil.rmtree(version_dir, ignore_errors=True)
                    done.append(f"undid an interrupted {j.get('op')} of {j.get('id')} {j.get('version')} (the previous state is intact)")
                elif j.get("op") == "uninstall" and j.get("id") not in state["extensions"]:
                    shutil.rmtree(self.root / "packages" / str(j.get("id")), ignore_errors=True)
                    done.append(f"finished removing {j.get('id')}")
                else:
                    done.append(f"{j.get('op')} of {j.get('id')} had completed")
                self._journal(None)
            for leftover in (self.root / "staging").iterdir():
                shutil.rmtree(leftover, ignore_errors=True)
                done.append(f"removed unfinished unpacking {leftover.name}")
            # Version folders state.json does not reference (current or previous) are leftovers.
            state = self.state()
            for ext_dir in (self.root / "packages").iterdir():
                keep = {state["extensions"].get(ext_dir.name, {}).get(k) for k in ("version", "previous")} - {None}
                for vdir in ext_dir.iterdir():
                    if vdir.name not in keep:
                        shutil.rmtree(vdir, ignore_errors=True)
                        done.append(f"removed unused {ext_dir.name} {vdir.name}")
                if not any(ext_dir.iterdir()):
                    ext_dir.rmdir()
        return done

    # -- reading ------------------------------------------------------------------------------------------

    def folder(self, ext_id: str, version: str | None = None) -> Path:
        info = self.state()["extensions"].get(ext_id)
        if info is None:
            raise StoreError("not_installed", f"{ext_id} is not installed")
        if info.get("source") == "dev":
            return Path(info["dev_path"])
        return self.root / "packages" / ext_id / (version or info["version"])

    def manifest(self, ext_id: str, version: str | None = None) -> Manifest:
        folder = self.folder(ext_id, version)
        files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
        return parse(json.loads((folder / "extension.json").read_text(encoding="utf-8")), files=files)

    def data_folder(self, ext_id: str) -> Path:
        d = self.root / "data" / ext_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def installed(self) -> dict[str, dict[str, Any]]:
        return dict(self.state()["extensions"])

    # -- receiving a package (before consent) --------------------------------------------------------------

    def receive(self, data: bytes) -> tuple[str, Package]:
        """Check a package and keep it until the person decides; returns its handle (sha256) and the package."""
        pkg = read(data)
        path = self.root / "incoming" / f"{pkg.sha256}.qext"
        if not path.exists():
            tmp = path.with_suffix(".part")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        return pkg.sha256, pkg

    def incoming(self, handle: str) -> Package:
        if not all(c in "0123456789abcdef" for c in handle) or len(handle) != 64:
            raise StoreError("no_package", "no such package")
        path = self.root / "incoming" / f"{handle}.qext"
        if not path.is_file():
            raise StoreError("no_package", "that package is no longer waiting; add it again")
        return read(path.read_bytes())

    def plan(self, pkg: Package, *, developer_mode: bool = False, bundled: bool = False) -> dict[str, Any]:
        """What installing ``pkg`` would do, and what stands in the way (shown before consent).

        ``bundled``: the package came with this installation and its bytes matched the installation's own
        list (qstudio_ext.bundled.read); the installation vouches for it instead of a signature.
        """
        m = pkg.manifest
        state = self.state()["extensions"]
        current = state.get(m.id)
        blockers: list[str] = []
        if pkg.signed_by is None and not developer_mode and not bundled:
            blockers.append(f"not installed: {pkg.signature_problem}; only signed extensions are installed outside developer mode")
        for dep, rng in ((m.raw.get("dependencies") or {}).get("extensions") or {}).items():
            have = state.get(dep)
            if have is None:
                blockers.append(f"needs {dep} {rng}: install it first")
            elif not satisfies(have["version"], rng):
                blockers.append(f"needs {dep} {rng}; {have['version']} is installed")
            elif not have.get("enabled", True):
                blockers.append(f"needs {dep}, which is disabled")
        action = "install"
        if current:
            old, new = Version(current["version"]), Version(m.version)
            action = "reinstall" if old == new else "update" if new > old else "downgrade"
        new_permissions = [p for p in m.permissions if p not in (current or {}).get("granted", [])]
        return {"action": action, "from": (current or {}).get("version"), "blockers": blockers, "new_permissions": new_permissions, "permissions": m.permissions}

    # -- install / update / downgrade ----------------------------------------------------------------------

    def install(self, pkg: Package, *, granted: list[str], source: str = "file", developer_mode: bool = False, allow_downgrade: bool = False, activation: Activation | None = None) -> dict[str, Any]:
        m = pkg.manifest
        with self.locked():
            plan = self.plan(pkg, developer_mode=developer_mode, bundled=source == "bundled")
            if plan["blockers"]:
                raise StoreError("blocked", "; ".join(plan["blockers"]))
            missing = [p for p in m.permissions if p not in granted]
            if missing:
                raise StoreError("consent", f"these permissions were not granted: {', '.join(missing)}")
            if plan["action"] == "reinstall":
                raise StoreError("same_version", f"{m.id} {m.version} is already installed")
            if plan["action"] == "downgrade" and not allow_downgrade:
                raise StoreError("downgrade", f"{m.version} is older than the installed {plan['from']}; confirm the downgrade")
            state = self.state()
            current = state["extensions"].get(m.id)
            op = uuid.uuid4().hex[:12]
            self._journal({"op": "update" if current else "install", "id": m.id, "version": m.version, "from": plan["from"], "started": time.time()})
            staging = self.root / "staging" / op
            final = self.root / "packages" / m.id / m.version
            try:
                pkg.extract(staging)
                if final.exists():  # a leftover of an earlier failed attempt: never a version in use
                    shutil.rmtree(final)
                final.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staging, final)
                act = activation or Activation()
                if act.check is not None:
                    try:
                        act.check(m.id, final, m)
                    except Exception as exc:
                        shutil.rmtree(final, ignore_errors=True)
                        raise StoreError("activation", f"{m.id} {m.version} did not activate: {exc}" + (f"; {current['version']} stays installed" if current else "")) from exc
                if current and act.migrate is not None:
                    act.migrate(m.id, final, m, current["version"])
                entry = {
                    **(current or {}),
                    "version": m.version,
                    "previous": current["version"] if current and current.get("source") != "dev" else None,
                    "enabled": (current or {}).get("enabled", True),
                    "disabled_in": (current or {}).get("disabled_in", []),
                    "granted": sorted(set(granted) & set(m.permissions)),
                    "installed_at": (current or {}).get("installed_at", time.time()),
                    "updated_at": time.time(),
                    "source": source,
                    "sha256": pkg.sha256,
                    "signed_by": pkg.signed_by.key_id if pkg.signed_by else None,
                    "status": "ok",
                    "problem": None,
                }
                entry.pop("dev_path", None)
                state["extensions"][m.id] = entry
                self._write_state(state)  # the switch: from here the new version is current
            finally:
                shutil.rmtree(staging, ignore_errors=True)
                self._journal(None)
            self._prune(m.id)
            return entry

    def _prune(self, ext_id: str) -> None:
        info = self.state()["extensions"].get(ext_id, {})
        keep = {info.get("version"), info.get("previous")} - {None}
        d = self.root / "packages" / ext_id
        if d.is_dir():
            for v in d.iterdir():
                if v.name not in keep:
                    shutil.rmtree(v, ignore_errors=True)

    def rollback(self, ext_id: str) -> dict[str, Any]:
        """Make the previous version current again (it is still on disk)."""
        with self.locked():
            state = self.state()
            info = state["extensions"].get(ext_id)
            if info is None:
                raise StoreError("not_installed", f"{ext_id} is not installed")
            prev = info.get("previous")
            if not prev or not (self.root / "packages" / ext_id / prev).is_dir():
                raise StoreError("no_previous", f"{ext_id} has no previous version to go back to")
            info["version"], info["previous"] = prev, info["version"]
            info["status"], info["problem"], info["updated_at"] = "ok", None, time.time()
            self._write_state(state)
            return info

    # -- enable / disable / remove ----------------------------------------------------------------------

    def set_enabled(self, ext_id: str, enabled: bool, *, project: str | None = None) -> dict[str, Any]:
        with self.locked():
            state = self.state()
            info = state["extensions"].get(ext_id)
            if info is None:
                raise StoreError("not_installed", f"{ext_id} is not installed")
            if not enabled:
                users = [i for i, e in state["extensions"].items() if e.get("enabled", True) and ext_id in self._deps(i)]
                if users and project is None:
                    raise StoreError("needed", f"{', '.join(users)} need(s) {ext_id}; disable those first")
            if project is None:
                info["enabled"] = enabled
            else:
                off = set(info.get("disabled_in", []))
                (off.discard if enabled else off.add)(project)
                info["disabled_in"] = sorted(off)
            self._write_state(state)
            return info

    def set_status(self, ext_id: str, status: str, problem: str | None) -> None:
        with self.locked():
            state = self.state()
            if ext_id in state["extensions"]:
                state["extensions"][ext_id].update(status=status, problem=problem)
                self._write_state(state)

    def set_auto_update(self, ext_id: str, mode: str | None) -> None:
        with self.locked():
            state = self.state()
            if ext_id not in state["extensions"]:
                raise StoreError("not_installed", f"{ext_id} is not installed")
            state["extensions"][ext_id]["auto_update"] = mode
            self._write_state(state)

    def _deps(self, ext_id: str) -> dict[str, str]:
        try:
            return dict((self.manifest(ext_id).raw.get("dependencies") or {}).get("extensions") or {})
        except Exception:  # noqa: BLE001 - a broken install depends on nothing we can read
            return {}

    def uninstall(self, ext_id: str, *, remove_data: bool = False) -> None:
        with self.locked():
            state = self.state()
            info = state["extensions"].get(ext_id)
            if info is None:
                raise StoreError("not_installed", f"{ext_id} is not installed")
            users = [i for i in state["extensions"] if i != ext_id and ext_id in self._deps(i)]
            if users:
                raise StoreError("needed", f"{', '.join(users)} need(s) {ext_id}; remove those first")
            self._journal({"op": "uninstall", "id": ext_id, "started": time.time()})
            del state["extensions"][ext_id]
            self._write_state(state)
            if info.get("source") != "dev":
                shutil.rmtree(self.root / "packages" / ext_id, ignore_errors=True)
            if remove_data:
                shutil.rmtree(self.root / "data" / ext_id, ignore_errors=True)
            self._journal(None)

    # -- developer mode --------------------------------------------------------------------------------

    def load_unpacked(self, folder: Path, *, granted: list[str]) -> dict[str, Any]:
        """Developer mode: use an extension straight from a folder (unsigned; shown under a banner)."""
        folder = folder.expanduser().resolve()
        files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
        try:
            m = parse(json.loads((folder / "extension.json").read_text(encoding="utf-8")), files=files)
        except FileNotFoundError as exc:
            raise StoreError("no_manifest", f"{folder} has no extension.json") from exc
        except ValueError as exc:
            raise StoreError("manifest", str(exc)) from exc
        missing = [p for p in m.permissions if p not in granted]
        if missing:
            raise StoreError("consent", f"these permissions were not granted: {', '.join(missing)}")
        with self.locked():
            state = self.state()
            if m.id in state["extensions"] and state["extensions"][m.id].get("source") != "dev":
                raise StoreError("installed", f"{m.id} is installed from a package; remove it before loading it unpacked")
            state["extensions"][m.id] = {"version": m.version, "previous": None, "enabled": True, "disabled_in": [], "granted": sorted(set(granted) & set(m.permissions)), "installed_at": time.time(), "updated_at": time.time(), "source": "dev", "dev_path": str(folder), "signed_by": None, "status": "ok", "problem": None}
            self._write_state(state)
            return state["extensions"][m.id]


# -- helpers -----------------------------------------------------------------------------------------------


def _atomic_json(path: Path, data: Any) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _lock_fd(fd: int) -> None:
    if os.name == "nt":  # pragma: no cover - Windows
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_fd(fd: int) -> None:
    if os.name == "nt":  # pragma: no cover - Windows
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


__all__ = ["Activation", "PackageError", "Store", "StoreError", "default_root"]
