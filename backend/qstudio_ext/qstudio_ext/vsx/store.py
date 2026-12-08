"""Storage and lifecycle of VS Code extensions under ``<config>/vsx`` (contract D).

Layout::

    <config>/vsx/state.json                  the registry of installed extensions (atomic writes, under a lock)
    <config>/vsx/state.lock                  cross-process lock file
    <config>/vsx/extensions/<id>/<version>/  extracted ``extension/`` folder (package.json at its root)
    <config>/vsx/packages/<id>-<version>.vsix  the package as installed (its sha256 is recorded in state)
    <config>/vsx/integrity/<id>-<version>.json per-file sha256 manifest written at install
    <config>/vsx/settings/<id>.json          per-extension settings (validated against contributes.configuration)
    <config>/vsx/logs/<id>.log               host/extension log lines
    <config>/vsx/storage/<id>/               globalStorage for the extension
    <config>/vsx/staging/                    scratch (extraction, downloads); safe to delete when idle

Installs are transactional: every package is downloaded and validated, then extracted into staging, then all are
moved into place and the state is written once.  Any failure removes what was moved; state is untouched.
Integrity: ``state.sha256`` is the VSIX hash, ``state.filesDigest`` the digest of the per-file manifest; ``verify``
re-hashes the stored package and every file, and reports modified, missing and extra files.  (State itself is not
authenticated; an attacker who can rewrite state.json and the files consistently is out of scope.)
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from qstudio_ext.semver import SemverError, Version

from . import compat as compat_mod
from . import deps as deps_mod
from .manifest import DEFAULT_HOST_VERSION, ManifestError, VsxManifest, engine_satisfied, load_manifest_file
from .openvsx import NotFound, OpenVsxClient
from .vsix import (DEFAULT_LIMITS, Limits, VsixError, VsixInfo, atomic_move_dir, export_vsix, extract_to_staging,
                   files_digest, hash_tree, inspect_vsix, sha256_file)

log = logging.getLogger("qstudio_ext.vsx")

PERMISSIONS = ("network", "process", "workspace.write")


class VsxError(Exception):
    """Typed store error: ``code`` is stable, ``status`` the HTTP status the API uses."""

    code = "vsx_error"
    status = 400

    def __init__(self, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.message = message
        self.extra = extra


class NotInstalled(VsxError):
    code, status = "not_installed", 404


class AlreadyInstalled(VsxError):
    code, status = "already_installed", 409


class PermissionRequired(VsxError):
    code, status = "permission_required", 403


class IncompatibleEngine(VsxError):
    code, status = "engine_incompatible", 422


class UnsignedPackage(VsxError):
    code, status = "unsigned", 403


class IntegrityFailure(VsxError):
    code, status = "integrity_failed", 409


class StateCorrupt(VsxError):
    code, status = "state_corrupt", 500


class SettingsInvalid(VsxError):
    code, status = "settings_invalid", 422


class Pinned(VsxError):
    code, status = "pinned", 409


# ---------------------------------------------------------------- lock + atomic IO

class FileLock:
    """Re-entrant (per thread) lock that is also exclusive across processes."""

    def __init__(self, path: Path, timeout: float = 30.0) -> None:
        self.path, self.timeout = path, timeout
        self._tl = threading.RLock()
        self._depth = 0
        self._fh: Any = None

    def __enter__(self) -> FileLock:
        self._tl.acquire()
        try:
            if self._depth == 0:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fh = open(self.path, "a+b")
                try:
                    if fh.tell() == 0 and self.path.stat().st_size == 0:
                        fh.write(b"0")
                        fh.flush()
                    deadline = time.monotonic() + self.timeout
                    while True:
                        try:
                            _lock_fd(fh)
                            break
                        except OSError:
                            if time.monotonic() > deadline:
                                raise VsxError(f"timed out waiting for {self.path}", ) from None
                            time.sleep(0.02)
                except BaseException:
                    fh.close()
                    raise
                self._fh = fh
            self._depth += 1
        except BaseException:
            self._tl.release()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        self._depth -= 1
        if self._depth == 0 and self._fh is not None:
            try:
                _unlock_fd(self._fh)
            finally:
                self._fh.close()
                self._fh = None
        self._tl.release()


if sys.platform == "win32":
    import msvcrt

    def _lock_fd(fh: Any) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock_fd(fh: Any) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
else:  # pragma: no cover
    import fcntl

    def _lock_fd(fh: Any) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_fd(fh: Any) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        last: Exception | None = None
        for _ in range(10):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as exc:  # Windows: a reader holds the target for a moment
                last = exc
                time.sleep(0.02)
        raise VsxError(f"cannot replace {path}: {last}")
    finally:
        tmp.unlink(missing_ok=True)


def _rmtree(path: Path) -> None:
    def onerr(func: Any, p: str, _exc: Any) -> None:
        os.chmod(p, stat.S_IWRITE)
        func(p)

    for i in range(5):
        try:
            if path.exists():
                shutil.rmtree(path, onerror=onerr)
            return
        except OSError:
            if i == 4:
                raise
            time.sleep(0.05)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class InstallResult:
    installed: list[dict[str, str]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    requested: dict[str, list[str]] = field(default_factory=dict)
    enabled_dependencies: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"installed": self.installed, "steps": self.steps, "requested": self.requested,
                "enabledDependencies": self.enabled_dependencies}


@dataclass
class _Pkg:
    vsix: Path
    info: VsixInfo
    source: str
    signed: bool
    staged: Path | None = None
    files: dict[str, str] = field(default_factory=dict)
    compat: dict[str, Any] = field(default_factory=dict)
    cleanup_vsix: bool = False


class VsxStore:
    def __init__(self, config_dir: Path, *, host_version: str = DEFAULT_HOST_VERSION, limits: Limits = DEFAULT_LIMITS,
                 client: OpenVsxClient | None = None, lock_timeout: float = 30.0) -> None:
        self.root = Path(config_dir) / "vsx"
        self.host_version = host_version
        self.limits = limits
        self.client = client
        self.lock = FileLock(self.root / "state.lock", lock_timeout)
        self.state_path = self.root / "state.json"
        for d in ("extensions", "packages", "integrity", "settings", "logs", "storage", "staging"):
            (self.root / d).mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ paths
    def ext_dir(self, ext_id: str, version: str) -> Path:
        return self.root / "extensions" / ext_id / version

    def package_path(self, ext_id: str, version: str) -> Path:
        return self.root / "packages" / f"{ext_id}-{version}.vsix"

    def meta_path(self, ext_id: str, version: str) -> Path:
        return self.root / "integrity" / f"{ext_id}-{version}.json"

    def settings_path(self, ext_id: str) -> Path:
        return self.root / "settings" / f"{ext_id}.json"

    def log_path(self, ext_id: str) -> Path:
        return self.root / "logs" / f"{ext_id}.log"

    def storage_path(self, ext_id: str) -> Path:
        p = self.root / "storage" / ext_id
        p.mkdir(parents=True, exist_ok=True)
        return p

    # ------------------------------------------------------------ state
    def _load(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {"version": 1, "extensions": {}}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StateCorrupt(f"{self.state_path} is unreadable: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("extensions"), dict):
            raise StateCorrupt(f"{self.state_path} has an unexpected shape")
        return data

    def _save(self, data: dict[str, Any]) -> None:
        for eid, e in data["extensions"].items():
            e["dependents"] = deps_mod.direct_dependents(eid, data["extensions"])
        atomic_write_json(self.state_path, data)

    def state(self) -> dict[str, dict[str, Any]]:
        return self._load()["extensions"]

    def require(self, ext_id: str) -> dict[str, Any]:
        e = self.state().get(ext_id.lower())
        if e is None:
            raise NotInstalled(f"{ext_id} is not installed", id=ext_id)
        return e

    def is_installed(self, ext_id: str) -> bool:
        return ext_id.lower() in self.state()

    # ------------------------------------------------------------ list
    def list(self, *, verify: bool = False) -> list[dict[str, Any]]:
        out = []
        for eid, e in sorted(self.state().items()):
            row = {"id": eid, "installedVersion": e["version"], "version": e["version"], "enabled": e.get("enabled", True),
                   "installedAt": e.get("installedAt"), "source": e.get("source"), "granted": e.get("granted", []),
                   "autoUpdate": e.get("autoUpdate", False), "pinned": e.get("pinned", False),
                   "dependents": e.get("dependents", []), "displayName": e.get("displayName"),
                   "description": e.get("description"), "categories": e.get("categories", []),
                   "studioCategories": e.get("studioCategories", []), "publisher": e.get("publisher"),
                   "builtin": False, "installed": True, "problems": [],
                   "compat": e.get("compat") or {"status": "unknown", "reasons": [], "unsupportedApis": []}}
            if not self.ext_dir(eid, e["version"]).is_dir():
                row["state"], row["problems"] = "broken", ["extension folder is missing"]
            elif verify:
                v = self.verify(eid)
                row["state"], row["problems"] = ("ok" if v["ok"] else "tampered"), v["problems"]
            else:
                row["state"] = "ok"
            out.append(row)
        return out

    # ------------------------------------------------------------ install
    def install_file(self, vsix: Path, *, granted: list[str] | None = None, source: str = "vsix",
                     auto_update: bool = False, replace: bool = False, pinned: bool = False) -> InstallResult:
        """Install one local VSIX (dependencies must already be installed)."""
        res = InstallResult()
        info = self._validate(Path(vsix), res.steps)
        pkg = _Pkg(Path(vsix), info, source, signed=False)
        self._commit([pkg], granted or [], res, auto_update=auto_update, replace=replace, pinned=pinned)
        return res

    def _validate(self, vsix: Path, steps: list[dict[str, Any]]) -> VsixInfo:
        try:
            info = inspect_vsix(vsix, self.limits, self.host_version)
        except (VsixError, ManifestError) as exc:
            steps.append({"step": "validate", "ok": False, "detail": str(exc)})
            raise
        if not info.manifest.engine_compatible:
            steps.append({"step": "validate", "ok": False, "detail": f"needs VS Code {info.manifest.engines_vscode}"})
            raise IncompatibleEngine(f"{info.manifest.id} needs VS Code {info.manifest.engines_vscode}; "
                                     f"this host is {self.host_version}", id=info.manifest.id)
        steps.append({"step": "validate", "ok": True, "detail": f"{info.manifest.id}@{info.manifest.version} sha256={info.sha256[:12]}"})
        return info

    def _stage(self, pkg: _Pkg, res: InstallResult) -> None:
        ex = extract_to_staging(pkg.vsix, self.root / "staging", self.limits)
        pkg.staged, pkg.files = ex.root, ex.files
        pkg.compat = compat_mod.analyze(pkg.info.manifest, ex.root, self.host_version)
        res.steps.append({"step": "extract", "ok": True, "detail": f"{pkg.info.manifest.id}: {len(ex.files)} files"})

    def _commit(self, pkgs: list[_Pkg], granted: list[str], res: InstallResult, *, auto_update: bool = False,
                replace: bool = False, pinned: bool = False, root_id: str | None = None) -> None:
        """Stage, check consent and dependencies, then move all into place and write state once."""
        moved: list[Path] = []
        try:
            for p in pkgs:
                self._stage(p, res)
            for p in pkgs:
                need = set(p.compat.get("permissions", []))
                res.requested[p.info.manifest.id] = sorted(need)
                missing = sorted(need - set(granted))
                if missing:
                    res.steps.append({"step": "consent", "ok": False, "detail": f"{p.info.manifest.id} needs {missing}"})
                    raise PermissionRequired(f"{p.info.manifest.id} needs permission: {', '.join(missing)}",
                                             missing=missing, requested=res.requested, id=p.info.manifest.id)
            old_dirs: list[tuple[str, str]] = []
            enabled_deps: list[str] = []
            with self.lock:
                data = self._load()
                st = data["extensions"]
                batch = {p.info.manifest.id: p for p in pkgs}
                for p in pkgs:
                    m = p.info.manifest
                    cur = st.get(m.id)
                    if cur is not None and not replace:
                        raise AlreadyInstalled(f"{m.id} {cur['version']} is already installed", id=m.id)
                    if cur is not None and cur["version"] == m.version and not replace:
                        raise AlreadyInstalled(f"{m.id}@{m.version} is already installed", id=m.id)
                    for d in m.extension_dependencies:
                        if d not in st and d not in batch:
                            raise deps_mod.DependencyMissing(f"{m.id} requires {d}, which is not installed", id=d,
                                                             required_by=m.id)
                res.steps.append({"step": "resolve", "ok": True, "detail": ", ".join(batch)})
                for p in pkgs:
                    m = p.info.manifest
                    final = self.ext_dir(m.id, m.version)
                    if final.exists():  # orphan from a crashed earlier run (not in state)
                        _rmtree(final)
                    atomic_move_dir(p.staged, final)  # type: ignore[arg-type]
                    moved.append(final)
                    p.staged = None
                    pk = self.package_path(m.id, m.version)
                    tmp = pk.with_name(pk.name + f".{uuid.uuid4().hex}.tmp")
                    shutil.copyfile(p.vsix, tmp)
                    os.replace(tmp, pk)
                    moved.append(pk)
                    digest = files_digest(p.files)
                    atomic_write_json(self.meta_path(m.id, m.version),
                                      {"id": m.id, "version": m.version, "vsixSha256": p.info.sha256,
                                       "filesDigest": digest, "files": p.files})
                    moved.append(self.meta_path(m.id, m.version))
                    prev = st.get(m.id)
                    if prev is not None and prev["version"] != m.version:
                        old_dirs.append((m.id, prev["version"]))
                    st[m.id] = {
                        "version": m.version, "enabled": True if prev is None else prev.get("enabled", True),
                        "installedAt": _now(), "sha256": p.info.sha256, "source": p.source,
                        "granted": sorted(set(granted)), "autoUpdate": auto_update if prev is None else prev.get("autoUpdate", auto_update),
                        "pinned": pinned, "requires": list(m.extension_dependencies), "pack": list(m.extension_pack),
                        "filesDigest": digest, "signed": p.signed, "publisher": m.publisher,
                        "displayName": m.display_name, "description": m.description, "categories": m.categories,
                        "studioCategories": m.studio_categories,
                        "compat": {k: p.compat.get(k) for k in ("status", "reasons", "unsupportedApis")},
                    }
                for p in pkgs:  # a dependency that was installed but disabled gets enabled with its dependent
                    for d in p.info.manifest.extension_dependencies:
                        if d in st and not st[d].get("enabled", True):
                            st[d]["enabled"] = True
                            enabled_deps.append(d)
                self._save(data)
            res.steps.append({"step": "register", "ok": True, "detail": f"{len(pkgs)} extension(s)"})
            res.installed = [{"id": p.info.manifest.id, "version": p.info.manifest.version} for p in pkgs]
            res.enabled_dependencies = enabled_deps
            for eid, ver in old_dirs:
                self._remove_version(eid, ver)
        except BaseException:
            for path in reversed(moved):
                try:
                    _rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
                except OSError as exc:
                    log.error("rollback could not remove %s: %s", path, exc)
            raise
        finally:
            for p in pkgs:
                if p.staged is not None:
                    _rmtree(p.staged)

    def _remove_version(self, ext_id: str, version: str) -> None:
        try:
            _rmtree(self.ext_dir(ext_id, version))
            self.package_path(ext_id, version).unlink(missing_ok=True)
            self.meta_path(ext_id, version).unlink(missing_ok=True)
            parent = self.root / "extensions" / ext_id
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError as exc:  # state already points elsewhere; leftovers are orphans for gc()
            log.error("could not remove old files of %s@%s: %s", ext_id, version, exc)

    # ---- remote
    def _fetch_candidate(self, ext_id: str, version: str | None, cache: dict[str, dict[str, Any]]) -> deps_mod.Candidate:
        assert self.client is not None
        d = self.client.get_extension(ext_id, version)
        cache[f"{ext_id}@{d.get('version')}"] = d
        engines = (d.get("engines") or {}).get("vscode", "*")
        alts: list[tuple[str, str]] = []
        if not version and not engine_satisfied(engines, self.host_version):
            for v in [x["version"] for x in self.client.versions(ext_id, 30)][:10]:
                if v == d.get("version"):
                    continue
                try:
                    dv = self.client.get_extension(ext_id, v)
                except NotFound:
                    continue
                cache[f"{ext_id}@{v}"] = dv
                alts.append((v, (dv.get("engines") or {}).get("vscode", "*")))
        deps = [f"{x['namespace']}.{x['name']}".lower() for x in d.get("dependencies") or []]
        pack = [f"{x['namespace']}.{x['name']}".lower() for x in d.get("bundledExtensions") or []]
        return deps_mod.Candidate(ext_id.lower(), d["version"], engines, deps, pack, alts)

    def plan(self, ext_id: str, version: str | None = None, cache: dict[str, dict[str, Any]] | None = None) -> deps_mod.Plan:
        if self.client is None:
            raise VsxError("no registry client configured", )
        cache = cache if cache is not None else {}
        return deps_mod.resolve_plan([(ext_id, version)], self.state(),
                                     lambda i, v=None: self._fetch_candidate(i, v, cache), self.host_version)

    def install(self, ext_id: str, version: str | None = None, *, granted: list[str] | None = None,
                allow_unsigned: bool = False, replace: bool = False, pinned: bool = False,
                auto_update: bool = False) -> InstallResult:
        """Download -> validate -> resolve dependencies -> extract -> register (atomic)."""
        if self.client is None:
            raise VsxError("no registry client configured")
        res = InstallResult()
        ext_id = ext_id.lower()
        cache: dict[str, dict[str, Any]] = {}
        state = self.state()
        if ext_id in state and not replace:
            raise AlreadyInstalled(f"{ext_id} {state[ext_id]['version']} is already installed", id=ext_id)
        try:
            if replace:  # update/downgrade: the root is re-fetched, its dependencies resolved against state
                st = {k: v for k, v in state.items() if k != ext_id}
                plan = deps_mod.resolve_plan([(ext_id, version)], st, lambda i, v=None: self._fetch_candidate(i, v, cache),
                                             self.host_version)
            else:
                plan = self.plan(ext_id, version, cache)
        except (deps_mod.DependencyError, NotFound) as exc:
            res.steps.append({"step": "resolve", "ok": False, "detail": str(exc)})
            raise
        res.steps.append({"step": "resolve", "ok": True, "detail": " -> ".join(f"{i.id}@{i.version}" for i in plan.items)})
        dl = self.root / "staging" / f"dl-{uuid.uuid4().hex}"
        dl.mkdir(parents=True)
        pkgs: list[_Pkg] = []
        try:
            for item in plan.items:
                if item.action != "install":
                    continue
                det = cache.get(f"{item.id}@{item.version}") or self.client.get_extension(item.id, item.version)
                signed = bool((det.get("files") or {}).get("signature"))
                if not signed and not allow_unsigned:
                    res.steps.append({"step": "download", "ok": False, "detail": f"{item.id} has no signature"})
                    raise UnsignedPackage(f"{item.id}@{item.version} carries no registry signature; "
                                          "pass allowUnsigned to install it anyway", id=item.id)
                dest = dl / f"{item.id}-{item.version}.vsix"
                d = self.client.download(det, dest)
                res.steps.append({"step": "download", "ok": True,
                                  "detail": f"{item.id}@{item.version} {d.size} bytes sha256={d.sha256[:12]}"
                                            f"{' (matches registry)' if d.hash_verified else ' (registry gave no hash)'}"})
                info = self._validate(dest, res.steps)
                m = info.manifest
                if m.id != item.id or m.version != item.version:
                    raise VsxError(f"registry served {m.id}@{m.version} for {item.id}@{item.version}", id=item.id)
                pkgs.append(_Pkg(dest, info, "openvsx", signed))
            if not pkgs:
                for item in plan.items:
                    if item.action == "enable":
                        self.enable(item.id)
                return res
            self._commit(pkgs, granted or [], res, auto_update=auto_update, replace=replace, pinned=pinned)
            for item in plan.items:
                if item.action == "enable" and item.id not in res.enabled_dependencies:
                    self.enable(item.id)
                    res.enabled_dependencies.append(item.id)
        finally:
            _rmtree(dl)
        return res

    def install_version(self, ext_id: str, version: str, *, granted: list[str] | None = None,
                        allow_unsigned: bool = False) -> InstallResult:
        """Install a specific version (downgrade/upgrade) and pin it against auto-update."""
        cur = self.require(ext_id)
        if cur["version"] == version:
            raise AlreadyInstalled(f"{ext_id}@{version} is already installed", id=ext_id)
        return self.install(ext_id, version, granted=granted if granted is not None else cur.get("granted", []),
                            allow_unsigned=allow_unsigned, replace=True, pinned=True)

    def latest_version(self, ext_id: str) -> str:
        assert self.client is not None
        return self.client.get_extension(ext_id)["version"]

    def update(self, ext_id: str, *, granted: list[str] | None = None, force: bool = False,
               allow_unsigned: bool = False) -> dict[str, Any]:
        cur = self.require(ext_id)
        if self.client is None:
            raise VsxError("no registry client configured")
        if cur.get("pinned") and not force:
            raise Pinned(f"{ext_id} is pinned to {cur['version']}", id=ext_id)
        latest = self.latest_version(ext_id)
        try:
            newer = Version(latest) > Version(cur["version"])
        except SemverError as exc:
            raise VsxError(f"cannot compare versions: {exc}") from exc
        if not newer:
            return {"updated": False, "from": cur["version"], "to": cur["version"], "installed": [], "steps": []}
        res = self.install(ext_id, latest, granted=granted if granted is not None else cur.get("granted", []),
                           allow_unsigned=allow_unsigned, replace=True, pinned=False)
        return {"updated": True, "from": cur["version"], "to": latest, **res.as_dict()}

    def set_auto_update(self, ext_id: str, enabled: bool) -> None:
        with self.lock:
            data = self._load()
            e = data["extensions"].get(ext_id.lower())
            if e is None:
                raise NotInstalled(f"{ext_id} is not installed", id=ext_id)
            e["autoUpdate"] = bool(enabled)
            self._save(data)

    # ------------------------------------------------------------ enable / disable / uninstall
    def enable(self, ext_id: str, *, verify: bool = True) -> list[str]:
        """Enable an extension and its disabled dependencies; refuses a tampered package."""
        ext_id = ext_id.lower()
        with self.lock:
            data = self._load()
            st = data["extensions"]
            if ext_id not in st:
                raise NotInstalled(f"{ext_id} is not installed", id=ext_id)
            todo = deps_mod.enable_closure(ext_id, st)
            if verify:
                for eid in {*todo, ext_id}:
                    v = self.verify(eid)
                    if not v["ok"]:
                        raise IntegrityFailure(f"{eid} failed the integrity check: {'; '.join(v['problems'][:3])}",
                                               id=eid, problems=v["problems"])
            for eid in todo:
                st[eid]["enabled"] = True
            self._save(data)
        return todo

    def disable(self, ext_id: str, *, force: bool = False) -> list[str]:
        ext_id = ext_id.lower()
        with self.lock:
            data = self._load()
            st = data["extensions"]
            if ext_id not in st:
                raise NotInstalled(f"{ext_id} is not installed", id=ext_id)
            cascade = deps_mod.disable_cascade(ext_id, st, force)
            for eid in [ext_id, *cascade]:
                st[eid]["enabled"] = False
            self._save(data)
        return cascade

    def uninstall(self, ext_id: str, *, force: bool = False, purge: bool = False) -> dict[str, Any]:
        ext_id = ext_id.lower()
        with self.lock:
            data = self._load()
            st = data["extensions"]
            if ext_id not in st:
                raise NotInstalled(f"{ext_id} is not installed", id=ext_id)
            dependents = deps_mod.uninstall_check(ext_id, st, force)
            version = st[ext_id]["version"]
            for d in dependents:  # forced: dependents lose a requirement, so they are disabled
                st[d]["enabled"] = False
            del st[ext_id]
            self._save(data)
        self._remove_version(ext_id, version)
        if purge:
            self.settings_path(ext_id).unlink(missing_ok=True)
            self.log_path(ext_id).unlink(missing_ok=True)
            _rmtree(self.root / "storage" / ext_id)
        return {"id": ext_id, "removed": version, "disabledDependents": dependents, "purged": purge}

    def gc(self) -> list[str]:
        """Remove folders/packages not referenced by state (leftovers of a crash) and old staging."""
        removed: list[str] = []
        with self.lock:
            st = self.state()
            for d in (self.root / "extensions").iterdir():
                for v in d.iterdir() if d.is_dir() else []:
                    if d.name not in st or st[d.name]["version"] != v.name:
                        _rmtree(v)
                        removed.append(f"{d.name}@{v.name}")
                if d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
            for s in (self.root / "staging").iterdir():
                if time.time() - s.stat().st_mtime > 3600:
                    _rmtree(s) if s.is_dir() else s.unlink(missing_ok=True)
                    removed.append(f"staging/{s.name}")
        return removed

    # ------------------------------------------------------------ integrity
    def verify(self, ext_id: str) -> dict[str, Any]:
        e = self.require(ext_id)
        eid, ver = ext_id.lower(), e["version"]
        problems: list[str] = []
        folder = self.ext_dir(eid, ver)
        pkg = self.package_path(eid, ver)
        if not pkg.is_file():
            problems.append("stored package is missing")
        elif sha256_file(pkg) != e.get("sha256"):
            problems.append("stored package does not match the recorded sha256")
        mp = self.meta_path(eid, ver)
        meta: dict[str, Any] | None = None
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            problems.append("per-file integrity manifest is missing or unreadable")
        if meta is not None:
            if files_digest(meta.get("files", {})) != e.get("filesDigest") or meta.get("filesDigest") != e.get("filesDigest"):
                problems.append("integrity manifest does not match the recorded digest")
            if not folder.is_dir():
                problems.append("extension folder is missing")
            else:
                actual = hash_tree(folder)
                exp = meta.get("files", {})
                problems += [f"modified: {k}" for k in sorted(exp) if k in actual and actual[k] != exp[k]]
                problems += [f"missing: {k}" for k in sorted(exp) if k not in actual]
                problems += [f"unexpected file: {k}" for k in sorted(actual) if k not in exp]
        return {"id": eid, "version": ver, "ok": not problems, "problems": problems}

    def export(self, ext_id: str, out_path: Path) -> str:
        v = self.verify(ext_id)
        if not v["ok"]:
            raise IntegrityFailure(f"{ext_id} failed the integrity check; not exporting", problems=v["problems"])
        e = self.require(ext_id)
        folder = self.ext_dir(ext_id.lower(), e["version"])
        return export_vsix(folder, out_path, load_manifest_file(folder / "package.json", self.host_version))

    # ------------------------------------------------------------ manifest / compat of installed
    def manifest(self, ext_id: str) -> VsxManifest:
        e = self.require(ext_id)
        return load_manifest_file(self.ext_dir(ext_id.lower(), e["version"]) / "package.json", self.host_version)

    def analyze(self, ext_id: str) -> dict[str, Any]:
        e = self.require(ext_id)
        return compat_mod.analyze(self.manifest(ext_id), self.ext_dir(ext_id.lower(), e["version"]), self.host_version)

    def contributions(self) -> dict[str, list[Any]]:
        """Contributions merged from the enabled extensions (each item tagged with ``extension``)."""
        keys = ["commands", "menus", "keybindings", "languages", "grammars", "themes", "iconThemes", "snippets",
                "configuration", "views", "viewsContainers", "statusBarItems", "debuggers", "taskDefinitions",
                "problemMatchers"]
        out: dict[str, list[Any]] = {k: [] for k in keys}
        out["viewContainers"] = out["viewsContainers"]
        for eid, e in sorted(self.state().items()):
            if not e.get("enabled", True):
                continue
            try:
                c = self.manifest(eid).contributes
            except (ManifestError, NotInstalled, OSError) as exc:
                log.error("cannot read contributions of %s: %s", eid, exc)
                continue
            for k in keys:
                v = c.get(k)
                if v is None:
                    continue
                if isinstance(v, dict):
                    out[k].append({"extension": eid, "value": v})
                else:
                    out[k] += [({**i, "extension": eid} if isinstance(i, dict) else {"value": i, "extension": eid}) for i in (v if isinstance(v, list) else [v])]
        out["statusBar"] = out.pop("statusBarItems")
        return out

    # ------------------------------------------------------------ settings
    def settings_schema(self, ext_id: str) -> dict[str, dict[str, Any]]:
        cfg = self.manifest(ext_id).contributes.get("configuration")
        blocks = cfg if isinstance(cfg, list) else ([cfg] if isinstance(cfg, dict) else [])
        props: dict[str, dict[str, Any]] = {}
        for b in blocks:
            props.update(b.get("properties", {}))
        return props

    def get_settings(self, ext_id: str) -> dict[str, Any]:
        schema = self.settings_schema(ext_id)
        user: dict[str, Any] = {}
        p = self.settings_path(ext_id.lower())
        if p.exists():
            try:
                user = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise StateCorrupt(f"settings file {p} is unreadable: {exc}") from exc
        values = {k: s.get("default") for k, s in schema.items()}
        values.update(user)
        return {"values": values, "user": user, "schema": schema}

    def set_settings(self, ext_id: str, values: dict[str, Any], *, replace: bool = False) -> dict[str, Any]:
        schema = self.settings_schema(ext_id)
        errors = validate_settings(schema, values)
        if errors:
            raise SettingsInvalid("invalid settings: " + "; ".join(f"{k}: {m}" for k, m in errors.items()), errors=errors)
        cur = {} if replace else self.get_settings(ext_id)["user"]
        cur.update(values)
        with self.lock:
            atomic_write_json(self.settings_path(ext_id.lower()), cur)
        return self.get_settings(ext_id)

    # ------------------------------------------------------------ logs
    def append_log(self, ext_id: str, level: str, text: str, max_bytes: int = 1_000_000) -> None:
        p = self.log_path(ext_id.lower())
        with self.lock:
            if p.exists() and p.stat().st_size > max_bytes:
                os.replace(p, p.with_suffix(".log.1"))
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(f"{_now()} [{level}] {text}\n")

    def read_logs(self, ext_id: str, tail: int = 200) -> list[str]:
        p = self.log_path(ext_id.lower())
        if not p.exists():
            return []
        return p.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, tail):]


# ---------------------------------------------------------------- settings validation

_TYPES = {
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def validate_value(spec: dict[str, Any], value: Any) -> str | None:
    t = spec.get("type")
    types = [t] if isinstance(t, str) else (t or [])
    if types:
        if not any(_TYPES.get(x, lambda _v: True)(value) for x in types):
            return f"expected {'|'.join(types)}, got {type(value).__name__}"
    if "enum" in spec and value not in spec["enum"]:
        return f"must be one of {spec['enum']}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in spec and value < spec["minimum"]:
            return f"must be >= {spec['minimum']}"
        if "maximum" in spec and value > spec["maximum"]:
            return f"must be <= {spec['maximum']}"
    if isinstance(value, str):
        if "minLength" in spec and len(value) < spec["minLength"]:
            return f"must be at least {spec['minLength']} characters"
        if "maxLength" in spec and len(value) > spec["maxLength"]:
            return f"must be at most {spec['maxLength']} characters"
        if "pattern" in spec:
            import re
            try:
                if not re.search(spec["pattern"], value):
                    return f"must match {spec['pattern']}"
            except re.error:
                pass
    if isinstance(value, list) and isinstance(spec.get("items"), dict):
        for i, item in enumerate(value):
            err = validate_value(spec["items"], item)
            if err:
                return f"item {i}: {err}"
    return None


def validate_settings(schema: dict[str, dict[str, Any]], values: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    if not isinstance(values, dict):
        return {"": "settings must be an object"}
    for k, v in values.items():
        if k not in schema:
            errors[k] = "unknown setting (not in contributes.configuration)"
            continue
        err = validate_value(schema[k], v)
        if err:
            errors[k] = err
    return errors
